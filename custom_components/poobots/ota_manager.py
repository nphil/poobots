"""Anti-brick Option B Wireless ESPHome OTA & 8 MiB Backup Engine for Poobots.

Enforces six sequential hardware safety guards before allowing wireless
migration of a stock Litter-Robot 4 (``LR4S``, ``ESP 1.4.4``) to custom
ESPHome firmware:

1. Local MQTT connectivity + hardware/firmware allowlist (``LR4S`` + ``1.4.4``).
2. Live robot safety interlock preflight (idle ``Ready``, no cat, bonnet seated, no faults).
3. Stage 1 ESP32 firmware image validation (magic ``0xE9``, slot size margin, SHA-256).
4. Temporary local HTTPS server (public-CA ``SSLContext``, random path, paced 2 KB chunks).
5. Post-Stage-1 partition audit with **automatic ``/boot-stock`` rollback** on any mismatch,
   followed by a double-read bit-for-bit 8 MiB flash backup with partition table check.
6. Hard Stage 2 backup gate verifying the on-disk 8 MiB backup SHA-256 before generating
   or flashing full Wi-Fi-hardened ``esphome-litter-robot`` Stage 2 YAML.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import inspect
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import tempfile
from typing import Any
from urllib.parse import quote

from .const import (
    DEFAULT_OTA_HTTPS_PORT,
    DEFAULT_STAGE1_HTTP_PORT,
    ESP32_IMAGE_MAGIC,
    ESP32_PART_ENTRY_MAGIC,
    ESP32_PART_TABLE_OFFSET,
    ESPHOME_UPSTREAM_REF,
    ESPHOME_UPSTREAM_REPO,
    OTA_ALLOWED_ESP_VERSIONS,
    OTA_ALLOWED_SERIAL_PREFIXES,
    OTA_MAX_IMAGE_SIZE_BYTES,
    OTA_MIN_SLOT_SIZE_BYTES,
    OTA_REQUIRED_FLASH_SIZE_BYTES,
    STORAGE_STATE_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

# Fault values considered benign / inactive during preflight.
_BENIGN_FAULT_VALUES: frozenset[str] = frozenset({"none", "ok", "0", "off"})

# Proven safe HTTPS OTA pacing for stock ESP 1.4.4 (avoids 20 s task WDT reset).
DEFAULT_OTA_CHUNK_BYTES = 2048
DEFAULT_OTA_CHUNK_DELAY_S = 0.015
_FLASH_READ_CHUNK_BYTES = 65536

_SERIAL_FILENAME_RE = re.compile(r"^[A-Z0-9_-]{4,32}$")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9-]+")

ProgressCallback = Callable[[str, int, int], None | Awaitable[None]]


class OtaSafetyAbortError(Exception):
    """Raised whenever an anti-brick safety guard blocks or aborts OTA."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        reverted_to_stock: bool = False,
    ) -> None:
        self.code = code
        self.message = message
        self.reverted_to_stock = reverted_to_stock
        super().__init__(message)


# =============================================================================
# Resumable Per-Serial Checkpoint Persistence
# =============================================================================


@dataclass(slots=True)
class RobotCheckpoint:
    """Resumable onboarding and Option B OTA migration state for one robot."""

    serial: str
    hub_ready: bool = False
    ble_paired: bool = False
    mqtt_connected: bool = False
    stage1_flashed: bool = False
    backup_verified: bool = False
    stage2_complete: bool = False
    backup_path: str | None = None
    backup_sha256: str | None = None
    stage1_ip: str | None = None
    stage1_port: int = DEFAULT_STAGE1_HTTP_PORT
    stage1_token: str | None = None
    esp_version: str | None = None
    mainboard_version: str | None = None
    last_error: str | None = None
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize checkpoint state to a JSON-safe dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, serial: str, data: dict[str, Any] | None) -> RobotCheckpoint:
        """Deserialize checkpoint state, ignoring unknown keys safely."""
        raw = data or {}
        raw_port = raw.get("stage1_port")
        try:
            stage1_port = (
                int(raw_port) if raw_port is not None else DEFAULT_STAGE1_HTTP_PORT
            )
        except (TypeError, ValueError):
            stage1_port = DEFAULT_STAGE1_HTTP_PORT
        return cls(
            serial=serial,
            hub_ready=bool(raw.get("hub_ready", False)),
            ble_paired=bool(raw.get("ble_paired", False)),
            mqtt_connected=bool(raw.get("mqtt_connected", False)),
            stage1_flashed=bool(raw.get("stage1_flashed", False)),
            backup_verified=bool(raw.get("backup_verified", False)),
            stage2_complete=bool(raw.get("stage2_complete", False)),
            backup_path=raw.get("backup_path"),
            backup_sha256=raw.get("backup_sha256"),
            stage1_ip=raw.get("stage1_ip"),
            stage1_port=stage1_port,
            stage1_token=raw.get("stage1_token"),
            esp_version=raw.get("esp_version"),
            mainboard_version=raw.get("mainboard_version"),
            last_error=raw.get("last_error"),
            updated_at=raw.get("updated_at"),
        )


class _MemoryStore:
    """In-memory async store used when Home Assistant is absent (tests)."""

    def __init__(self) -> None:
        self._data: dict[str, Any] | None = None

    async def async_load(self) -> dict[str, Any] | None:
        return self._data

    async def async_save(self, data: dict[str, Any]) -> None:
        self._data = data


class CheckpointStore:
    """Resumable per-serial checkpoint store backed by HA ``.storage/``."""

    def __init__(
        self,
        hass: Any = None,
        *,
        store: Any = None,
        storage_key: str = STORAGE_STATE_KEY,
        storage_version: int = STORAGE_VERSION,
    ) -> None:
        if store is not None:
            self._store = store
        elif hass is not None:
            from homeassistant.helpers.storage import Store  # noqa: PLC0415

            self._store = Store(hass, storage_version, storage_key)
        else:
            self._store = _MemoryStore()

        self._lock = asyncio.Lock()
        self._loaded = False
        self._robots: dict[str, RobotCheckpoint] = {}

    @staticmethod
    def _normalize_serial(serial: str) -> str:
        clean = (serial or "").strip().upper()
        if not clean:
            raise ValueError("serial must be a non-empty string")
        return clean

    async def async_load(self) -> dict[str, RobotCheckpoint]:
        """Load persisted checkpoints from storage."""
        async with self._lock:
            raw = await self._store.async_load()
            robots: dict[str, RobotCheckpoint] = {}
            if isinstance(raw, dict):
                entries = raw.get("robots", raw)
                if isinstance(entries, dict):
                    for key, value in entries.items():
                        if isinstance(value, dict):
                            norm = str(key).strip().upper()
                            robots[norm] = RobotCheckpoint.from_dict(norm, value)
            self._robots = robots
            self._loaded = True
            return dict(self._robots)

    async def async_save(self) -> None:
        """Persist all robot checkpoints to storage."""
        async with self._lock:
            payload = {
                "robots": {
                    serial: cp.to_dict() for serial, cp in self._robots.items()
                }
            }
            await self._store.async_save(payload)

    def peek(self, serial: str) -> RobotCheckpoint | None:
        """Return the checkpoint for ``serial`` without creating a default entry."""
        clean = (serial or "").strip().upper()
        if not clean:
            return None
        return self._robots.get(clean)

    def get(self, serial: str) -> RobotCheckpoint:
        """Return the checkpoint for ``serial``, creating a default if unseen."""
        norm = self._normalize_serial(serial)
        if norm not in self._robots:
            self._robots[norm] = RobotCheckpoint(serial=norm)
        return self._robots[norm]

    def all(self) -> dict[str, RobotCheckpoint]:
        """Return a shallow copy of all tracked checkpoints."""
        return dict(self._robots)

    async def async_update(self, serial: str, **updates: Any) -> RobotCheckpoint:
        """Update checkpoint fields for ``serial`` and persist atomically."""
        norm = self._normalize_serial(serial)
        async with self._lock:
            if not self._loaded:
                raw = await self._store.async_load()
                if isinstance(raw, dict):
                    entries = raw.get("robots", raw)
                    if isinstance(entries, dict):
                        for key, value in entries.items():
                            if isinstance(value, dict):
                                key_norm = str(key).strip().upper()
                                self._robots.setdefault(
                                    key_norm,
                                    RobotCheckpoint.from_dict(key_norm, value),
                                )
                self._loaded = True

            cp = self._robots.get(norm)
            if cp is None:
                cp = RobotCheckpoint(serial=norm)
                self._robots[norm] = cp

            valid_fields = set(cp.to_dict().keys()) - {"serial"}
            for field_name, field_value in updates.items():
                if field_name not in valid_fields:
                    raise ValueError(f"Unknown checkpoint field: {field_name!r}")
                setattr(cp, field_name, field_value)

            cp.updated_at = datetime.now(timezone.utc).isoformat()
            payload = {
                "robots": {s: item.to_dict() for s, item in self._robots.items()}
            }
            await self._store.async_save(payload)
            return cp

    async def async_reset(self, serial: str) -> None:
        """Remove the checkpoint entry for ``serial`` and persist."""
        norm = self._normalize_serial(serial)
        async with self._lock:
            self._robots.pop(norm, None)
            payload = {
                "robots": {s: item.to_dict() for s, item in self._robots.items()}
            }
            await self._store.async_save(payload)


# =============================================================================
# Guards 1 & 2 — Hardware Allowlist & Live Safety Interlock Preflight
# =============================================================================


@dataclass(frozen=True, slots=True)
class OtaPreflightResult:
    """Result of Guards 1 & 2 preflight evaluation."""

    allowed: bool
    blockers: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def evaluate_ota_preflight(
    serial: str | None,
    esp_version: str | None,
    mainboard_version: str | None,
    status: str | None,
    cat_detected: bool,
    bonnet_removed: bool,
    fault: str | bool | None,
    connected: bool,
) -> OtaPreflightResult:
    """Evaluate Guards 1 & 2 before permitting Option B wireless Stage 1 OTA."""
    blockers: list[dict[str, str]] = []
    warnings: list[str] = []

    if not connected:
        blockers.append(
            {
                "code": "not_connected",
                "title": "Robot not connected over local MQTT",
                "detail": (
                    "The Litter-Robot 4 must be actively connected to the local "
                    "Poobots MQTT hub before starting wireless OTA."
                ),
            }
        )

    clean_serial = (serial or "").strip().upper()
    if not clean_serial or not clean_serial.startswith(OTA_ALLOWED_SERIAL_PREFIXES):
        allowed_prefixes = ", ".join(OTA_ALLOWED_SERIAL_PREFIXES)
        blockers.append(
            {
                "code": "unsupported_hardware",
                "title": "Hardware revision blocked for anti-brick safety",
                "detail": (
                    f"Serial {clean_serial or '(unknown)'!r} does not start with an "
                    f"allowlisted revision prefix ({allowed_prefixes}). LR4C and other "
                    "unverified hardware revisions are blocked until their 8 MiB flash "
                    "and dual-OTA partition layout are verified on real hardware."
                ),
            }
        )

    clean_esp = (esp_version or "").strip()
    if clean_esp not in OTA_ALLOWED_ESP_VERSIONS:
        allowed_esp = ", ".join(sorted(OTA_ALLOWED_ESP_VERSIONS))
        blockers.append(
            {
                "code": "unsupported_esp_version",
                "title": "Unsupported stock ESP32 firmware version",
                "detail": (
                    f"Detected ESP version {clean_esp or '(unknown)'!r}; wireless "
                    f"Stage 1 OTA is only verified on stock ESP version(s): {allowed_esp}."
                ),
            }
        )

    clean_status = (status or "").strip()
    if clean_status.lower() != "ready":
        blockers.append(
            {
                "code": "robot_not_ready",
                "title": "Robot is not in Ready state",
                "detail": (
                    f"Current status is {clean_status or '(unknown)'!r}. Wait until "
                    "the robot finishes cycling or pausing and returns to 'Ready'."
                ),
            }
        )

    if cat_detected:
        blockers.append(
            {
                "code": "cat_detected",
                "title": "Cat detected near or inside the globe",
                "detail": (
                    "Wireless OTA is blocked while a cat is detected. Wait until "
                    "the globe is empty and clear."
                ),
            }
        )

    if bonnet_removed:
        blockers.append(
            {
                "code": "bonnet_removed",
                "title": "Bonnet is removed",
                "detail": (
                    "Re-seat the Litter-Robot 4 bonnet and confirm the robot "
                    "returns to Ready before starting OTA."
                ),
            }
        )

    if isinstance(fault, bool):
        clean_fault = "motor_fault" if fault else ""
    else:
        clean_fault = (fault or "").strip() if fault is not None else ""
    if clean_fault and clean_fault.lower() not in _BENIGN_FAULT_VALUES:
        blockers.append(
            {
                "code": "active_fault",
                "title": "Active robot fault detected",
                "detail": (
                    f"Robot reports active fault {clean_fault!r}. Resolve and clear "
                    "all faults before flashing firmware."
                ),
            }
        )

    clean_mb = (mainboard_version or "").strip()
    if not clean_mb or clean_mb.lower() in {"unknown", "none"}:
        warnings.append(
            "Mainboard firmware version has not been reported yet. Verify mainboard "
            "updates are current before leaving stock ESP firmware."
        )

    return OtaPreflightResult(
        allowed=len(blockers) == 0,
        blockers=blockers,
        warnings=warnings,
    )


# =============================================================================
# Guard 3 — ESP32 Firmware Binary Validation
# =============================================================================


def validate_firmware_image(
    data: bytes,
    expected_sha256: str | None = None,
) -> str:
    """Validate an ESP32 OTA binary image before serving it to the robot.

    Verifies non-empty payload, maximum size within the 2 MiB OTA slot margin
    (``OTA_MAX_IMAGE_SIZE_BYTES``), ESP32 image magic byte ``0xE9``, and
    optional constant-time lowercase hex SHA-256 verification.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise OtaSafetyAbortError(
            "invalid_image_type",
            "Firmware image must be raw bytes.",
        )

    buf = bytes(data)
    if not buf:
        raise OtaSafetyAbortError(
            "empty_image",
            "Firmware image is empty (0 bytes); refusing to serve.",
        )

    if len(buf) > OTA_MAX_IMAGE_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "image_too_large",
            (
                f"Firmware image is {len(buf):,} bytes, exceeding the safe slot "
                f"limit of {OTA_MAX_IMAGE_SIZE_BYTES:,} bytes."
            ),
        )

    if buf[0] != ESP32_IMAGE_MAGIC:
        raise OtaSafetyAbortError(
            "invalid_esp32_magic",
            (
                f"Firmware image starts with 0x{buf[0]:02X} instead of the "
                f"ESP32 image magic byte 0x{ESP32_IMAGE_MAGIC:02X}."
            ),
        )

    actual_sha256 = hashlib.sha256(buf).hexdigest()
    if expected_sha256 is not None:
        expected_norm = expected_sha256.strip().lower()
        if not hmac.compare_digest(actual_sha256, expected_norm):
            raise OtaSafetyAbortError(
                "sha256_mismatch",
                (
                    "Firmware image SHA-256 checksum mismatch "
                    f"(expected {expected_norm}, got {actual_sha256})."
                ),
            )

    return actual_sha256


# =============================================================================
# Guard 4 — Temporary Local Paced HTTPS OTA Server
# =============================================================================


async def _emit_progress(
    progress_cb: ProgressCallback | None,
    stage: str,
    completed: int,
    total: int,
) -> None:
    if progress_cb is None:
        return
    outcome = progress_cb(stage, completed, total)
    if inspect.isawaitable(outcome):
        await outcome


class LocalOtaHttpsServer:
    """Single-image temporary HTTPS server for stock ``esp_https_ota`` downloads.

    Serves one validated firmware buffer at ``/ota/<random-32-hex>/firmware.bin``
    with explicit ``Content-Length``, ``TCP_NODELAY``, and 2 KB paced writes
    (15 ms default delay) proven to prevent the stock ``ESP 1.4.4`` 20 s task
    watchdog reset during OTA streaming.
    """

    def __init__(
        self,
        firmware_bytes: bytes,
        ssl_context: ssl.SSLContext,
        *,
        expected_sha256: str | None = None,
        host: str = "0.0.0.0",
        port: int = DEFAULT_OTA_HTTPS_PORT,
        chunk_size: int = DEFAULT_OTA_CHUNK_BYTES,
        chunk_delay_s: float = DEFAULT_OTA_CHUNK_DELAY_S,
        progress_cb: ProgressCallback | None = None,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError(f"chunk_size must be positive, got {chunk_size}")
        if chunk_delay_s < 0:
            raise ValueError(f"chunk_delay_s must be non-negative, got {chunk_delay_s}")

        self.sha256 = validate_firmware_image(firmware_bytes, expected_sha256)
        self._firmware = bytes(firmware_bytes)
        self._ssl_context = ssl_context
        self._host = host
        self._port = port
        self._chunk_size = chunk_size
        self._chunk_delay_s = chunk_delay_s
        self._progress_cb = progress_cb

        self.token = secrets.token_hex(16)
        self.path = f"/ota/{self.token}/firmware.bin"
        self.total_bytes = len(self._firmware)
        self.bytes_sent = 0
        self.downloads_started = 0
        self.downloads_completed = 0
        self.client_ip: str | None = None
        self.download_complete_event = asyncio.Event()

        self._runner: Any = None
        self._site: Any = None
        self._started = False

    @property
    def port(self) -> int:
        """Actual bound TCP port (resolves ephemeral ``port=0`` after start)."""
        return self._port

    @property
    def download_complete(self) -> asyncio.Event:
        """Alias for ``download_complete_event`` signalled after full image transfer."""
        return self.download_complete_event

    def url_for(self, hostname: str) -> str:
        """Build the full HTTPS OTA URL for the robot's AWS IoT Job document."""
        clean_host = hostname.strip()
        return f"https://{clean_host}:{self._port}{self.path}"

    async def _handle_firmware(self, request: Any) -> Any:
        from aiohttp import web  # noqa: PLC0415

        self.downloads_started += 1
        self.bytes_sent = 0
        self.client_ip = request.remote

        # Disable Nagle's algorithm to keep TLS record pacing steady for ESP32.
        transport = getattr(request, "transport", None)
        if transport is not None:
            sock = transport.get_extra_info("socket")
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass

        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(self.total_bytes),
                "Cache-Control": "no-store",
            },
        )
        await response.prepare(request)

        view = memoryview(self._firmware)
        offset = 0
        while offset < self.total_bytes:
            end = min(offset + self._chunk_size, self.total_bytes)
            await response.write(view[offset:end])
            offset = end
            self.bytes_sent = offset
            await _emit_progress(
                self._progress_cb,
                "ota_upload",
                self.bytes_sent,
                self.total_bytes,
            )
            if self._chunk_delay_s > 0 and offset < self.total_bytes:
                await asyncio.sleep(self._chunk_delay_s)

        await response.write_eof()
        self.downloads_completed += 1
        self.download_complete_event.set()
        return response

    async def async_start(self) -> None:
        """Start listening on the configured TLS port."""
        if self._started:
            return
        from aiohttp import web  # noqa: PLC0415

        app = web.Application()
        app.router.add_get(self.path, self._handle_firmware)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(
            runner,
            host=self._host,
            port=self._port,
            ssl_context=self._ssl_context,
        )
        try:
            await site.start()
        except Exception:
            await runner.cleanup()
            raise

        # Capture ephemeral bound port when port=0 was requested.
        server = getattr(site, "_server", None)
        sockets = getattr(server, "sockets", None) if server is not None else None
        if sockets:
            self._port = int(sockets[0].getsockname()[1])

        self._runner = runner
        self._site = site
        self._started = True
        _LOGGER.info(
            "Local OTA HTTPS server listening on %s:%d (image %d B, sha256=%s)",
            self._host,
            self._port,
            self.total_bytes,
            self.sha256[:12],
        )

    async def async_stop(self) -> None:
        """Stop the temporary HTTPS server and release its socket cleanly."""
        if not self._started:
            return
        self._started = False
        runner = self._runner
        self._runner = None
        self._site = None
        if runner is not None:
            await runner.cleanup()

    async def __aenter__(self) -> LocalOtaHttpsServer:
        await self.async_start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.async_stop()


# =============================================================================
# Guard 5 — Stage 1 Partition Audit, Auto-Revert & Double-Read 8 MiB Backup
# =============================================================================


@dataclass(frozen=True, slots=True)
class Stage1AuditResult:
    """Validated partition and flash metadata reported by Stage 1 ``/info``."""

    flash_size: int
    running_label: str
    running_address: int
    running_size: int
    next_ota_label: str
    next_ota_address: int
    next_ota_size: int
    app_version: str = ""
    flash_id: str = ""


@dataclass(frozen=True, slots=True)
class BackupResult:
    """Verified 8 MiB stock flash backup saved to disk."""

    path: str
    sha256: str
    size: int
    verified_double_read: bool = True


def _sanitize_serial_for_filename(serial: str) -> str:
    clean = (serial or "").strip().upper()
    if not _SERIAL_FILENAME_RE.match(clean):
        raise OtaSafetyAbortError(
            "invalid_serial",
            f"Refusing unsafe serial for backup filename: {serial!r}.",
        )
    return clean


def audit_stage1_info(info: dict[str, Any]) -> Stage1AuditResult:
    """Verify Stage 1 ``/info`` flash size and dual-slot OTA partition geometry.

    Raises :class:`OtaSafetyAbortError` on any mismatch so the caller can
    immediately trigger ``/boot-stock`` rollback before touching Stage 2.
    """
    if not isinstance(info, dict):
        raise OtaSafetyAbortError(
            "invalid_stage1_info",
            "Stage 1 /info did not return a JSON object.",
        )

    try:
        flash_size = int(info.get("flash_size", 0))
    except (TypeError, ValueError) as exc:
        raise OtaSafetyAbortError(
            "invalid_flash_size",
            f"Stage 1 reported a non-numeric flash_size: {info.get('flash_size')!r}.",
        ) from exc

    if flash_size != OTA_REQUIRED_FLASH_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "unexpected_flash_size",
            (
                f"Stage 1 reported {flash_size:,} bytes of flash; expected exactly "
                f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
            ),
        )

    phys_raw = info.get("flash_physical_size")
    if phys_raw is not None:
        try:
            phys_size = int(phys_raw)
        except (TypeError, ValueError) as exc:
            raise OtaSafetyAbortError(
                "invalid_flash_size",
                f"Stage 1 reported invalid flash_physical_size: {phys_raw!r}.",
            ) from exc
        if phys_size != 0 and phys_size != OTA_REQUIRED_FLASH_SIZE_BYTES:
            raise OtaSafetyAbortError(
                "unexpected_flash_size",
                (
                    f"Stage 1 physical flash size is {phys_size:,} bytes; expected "
                    f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
                ),
            )

    running = info.get("running")
    next_ota = info.get("next_ota")
    if not isinstance(running, dict) or not isinstance(next_ota, dict):
        raise OtaSafetyAbortError(
            "missing_ota_partitions",
            "Stage 1 /info is missing 'running' or 'next_ota' partition metadata.",
        )

    try:
        running_addr = int(running["address"])
        running_size = int(running["size"])
        next_addr = int(next_ota["address"])
        next_size = int(next_ota["size"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OtaSafetyAbortError(
            "invalid_ota_partitions",
            "Stage 1 /info contains malformed OTA partition address or size fields.",
        ) from exc

    if running_addr < 0 or next_addr < 0:
        raise OtaSafetyAbortError(
            "invalid_ota_partitions",
            (
                f"OTA partition addresses must be non-negative "
                f"(running=0x{running_addr:X}, next_ota=0x{next_addr:X})."
            ),
        )

    if running_size < OTA_MIN_SLOT_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "running_slot_too_small",
            (
                f"Running OTA slot is {running_size:,} bytes, below the minimum "
                f"safe slot size of {OTA_MIN_SLOT_SIZE_BYTES:,} bytes."
            ),
        )

    if next_size < OTA_MIN_SLOT_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "next_slot_too_small",
            (
                f"Inactive OTA slot is {next_size:,} bytes, below the minimum "
                f"safe slot size of {OTA_MIN_SLOT_SIZE_BYTES:,} bytes."
            ),
        )

    if running_addr + running_size > flash_size or next_addr + next_size > flash_size:
        raise OtaSafetyAbortError(
            "ota_slot_out_of_bounds",
            (
                f"OTA partition extends beyond flash size ({flash_size:,} bytes): "
                f"running=[0x{running_addr:X}, 0x{running_addr + running_size:X}), "
                f"next_ota=[0x{next_addr:X}, 0x{next_addr + next_size:X})."
            ),
        )

    if running_addr == next_addr:
        raise OtaSafetyAbortError(
            "identical_ota_slots",
            (
                f"Running and next OTA slots share address 0x{running_addr:X}; "
                "refusing to proceed without two distinct OTA partitions."
            ),
        )

    if running_addr < next_addr + next_size and next_addr < running_addr + running_size:
        raise OtaSafetyAbortError(
            "overlapping_ota_slots",
            (
                f"Running OTA slot [0x{running_addr:X}, 0x{running_addr + running_size:X}) "
                f"overlaps next OTA slot [0x{next_addr:X}, 0x{next_addr + next_size:X})."
            ),
        )

    return Stage1AuditResult(
        flash_size=flash_size,
        running_label=str(running.get("label", "")),
        running_address=running_addr,
        running_size=running_size,
        next_ota_label=str(next_ota.get("label", "")),
        next_ota_address=next_addr,
        next_ota_size=next_size,
        app_version=str(info.get("app_version", "")),
        flash_id=str(info.get("flash_id", "")),
    )


async def async_trigger_boot_stock(
    session: Any,
    host: str,
    port: int = DEFAULT_STAGE1_HTTP_PORT,
    token: str = "",
) -> dict[str, Any]:
    """Send ``POST /boot-stock?token=...`` to Stage 1 to revert to stock ESP 1.4.4."""
    url = f"http://{host}:{port}/boot-stock?token={quote(token, safe='')}"
    try:
        async with session.post(url) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise OtaSafetyAbortError(
                    "boot_stock_failed",
                    f"Stage 1 /boot-stock returned HTTP {resp.status}: {body.strip()}",
                )
            try:
                data = await resp.json(content_type=None)
            except Exception:  # noqa: BLE001
                data = {"status": "ok"}
            return data if isinstance(data, dict) else {"result": data}
    except OtaSafetyAbortError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OtaSafetyAbortError(
            "boot_stock_failed",
            f"Failed to contact Stage 1 /boot-stock at {host}:{port}: {exc}",
        ) from exc


async def _async_stream_flash_read(
    session: Any,
    url: str,
    stage_label: str,
    progress_cb: ProgressCallback | None,
    dest_file: Any | None = None,
) -> tuple[str, int, bytes]:
    """Stream one full 8 MiB ``/flash.bin`` read, returning ``(sha256, size, pt_magic)``."""
    hasher = hashlib.sha256()
    total_read = 0
    magic_window = bytearray()

    async with session.get(url) as resp:
        if resp.status != 200:
            body = await resp.text()
            raise OtaSafetyAbortError(
                "flash_read_failed",
                f"Stage 1 /flash.bin ({stage_label}) returned HTTP {resp.status}: {body.strip()}",
            )

        async def _consume(chunk: bytes) -> None:
            nonlocal total_read
            if not chunk:
                return
            start = total_read
            end = start + len(chunk)
            if total_read + len(chunk) > OTA_REQUIRED_FLASH_SIZE_BYTES:
                raise OtaSafetyAbortError(
                    "backup_size_invalid",
                    (
                        f"Stage 1 /flash.bin ({stage_label}) exceeded expected "
                        f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes."
                    ),
                )

            # Capture the 2-byte partition entry magic at offset 0x8000.
            magic_end = ESP32_PART_TABLE_OFFSET + len(ESP32_PART_ENTRY_MAGIC)
            if end > ESP32_PART_TABLE_OFFSET and start < magic_end:
                slice_start = max(0, ESP32_PART_TABLE_OFFSET - start)
                slice_end = min(len(chunk), magic_end - start)
                magic_window.extend(chunk[slice_start:slice_end])

            hasher.update(chunk)
            if dest_file is not None:
                dest_file.write(chunk)
            total_read = end
            await _emit_progress(
                progress_cb,
                stage_label,
                total_read,
                OTA_REQUIRED_FLASH_SIZE_BYTES,
            )

        content = getattr(resp, "content", None)
        if content is not None and hasattr(content, "iter_chunked"):
            async for chunk in content.iter_chunked(_FLASH_READ_CHUNK_BYTES):
                await _consume(bytes(chunk))
        else:
            raw = await resp.read()
            await _consume(bytes(raw))

    return hasher.hexdigest(), total_read, bytes(magic_window)


async def async_backup_and_verify_stage1(
    session: Any,
    host: str,
    port: int,
    token: str,
    backup_dir: str | Path,
    serial: str,
    progress_cb: ProgressCallback | None = None,
) -> BackupResult:
    """Audit Stage 1 partition layout and capture a double-verified 8 MiB flash backup.

    If ``audit_stage1_info`` fails for any reason, this function **automatically
    sends ``POST /boot-stock?token=...``** to revert the robot back to stock
    ``ESP 1.4.4`` before raising :class:`OtaSafetyAbortError`.
    """
    safe_serial = _sanitize_serial_for_filename(serial)
    encoded_token = quote(token, safe="")
    info_url = f"http://{host}:{port}/info?token={encoded_token}"
    flash_url = f"http://{host}:{port}/flash.bin?token={encoded_token}"

    # 1. Fetch and audit Stage 1 /info.
    try:
        async with session.get(info_url) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise OtaSafetyAbortError(
                    "stage1_info_failed",
                    f"Stage 1 /info returned HTTP {resp.status}: {body.strip()}",
                )
            info = await resp.json(content_type=None)
    except OtaSafetyAbortError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OtaSafetyAbortError(
            "stage1_info_failed",
            f"Could not read Stage 1 /info at {host}:{port}: {exc}",
        ) from exc

    try:
        audit_stage1_info(info)
    except OtaSafetyAbortError as audit_err:
        _LOGGER.error(
            "Stage 1 partition audit failed (%s); auto-reverting to stock ESP 1.4.4: %s",
            audit_err.code,
            audit_err.message,
        )
        reverted = False
        revert_note = ""
        try:
            await async_trigger_boot_stock(session, host, port, token)
            reverted = True
            revert_note = " Automatically triggered /boot-stock to revert to stock ESP 1.4.4."
        except Exception as revert_exc:  # noqa: BLE001
            revert_note = f" Automatic /boot-stock revert also failed: {revert_exc}"
        raise OtaSafetyAbortError(
            audit_err.code,
            f"{audit_err.message}{revert_note}",
            reverted_to_stock=reverted,
        ) from audit_err

    # 2. Stream /flash.bin TWICE and verify exact 8 MiB size, magic, and SHA-256 match.
    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / f"{safe_serial}_esp144_8mb.bin"

    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(target_dir),
        prefix=f".{safe_serial}_backup_",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(tmp_fd, "wb") as tmp_file:
            sha1, size1, magic1 = await _async_stream_flash_read(
                session,
                flash_url,
                "backup_read_1",
                progress_cb,
                dest_file=tmp_file,
            )
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        if size1 != OTA_REQUIRED_FLASH_SIZE_BYTES:
            raise OtaSafetyAbortError(
                "backup_size_invalid",
                (
                    f"Backup read 1 returned {size1:,} bytes; expected exactly "
                    f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
                ),
            )

        sha2, size2, magic2 = await _async_stream_flash_read(
            session,
            flash_url,
            "backup_read_2",
            progress_cb,
            dest_file=None,
        )

        if size2 != OTA_REQUIRED_FLASH_SIZE_BYTES:
            raise OtaSafetyAbortError(
                "backup_size_invalid",
                (
                    f"Backup read 2 returned {size2:,} bytes; expected exactly "
                    f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
                ),
            )

        if not hmac.compare_digest(sha1, sha2):
            raise OtaSafetyAbortError(
                "backup_hash_mismatch",
                (
                    "Double-read 8 MiB flash backups did not match bit-for-bit "
                    f"(read 1={sha1[:12]}..., read 2={sha2[:12]}...). Wait at least "
                    "65 seconds after Stage 1 boots so rollback confirmation settles, "
                    "then retry the backup."
                ),
            )

        if magic1 != ESP32_PART_ENTRY_MAGIC or magic2 != ESP32_PART_ENTRY_MAGIC:
            base_msg = (
                f"Backup did not contain the ESP32 partition table magic "
                f"(0xAA50) at offset 0x{ESP32_PART_TABLE_OFFSET:X}; refusing to trust dump."
            )
            _LOGGER.error(
                "Stage 1 backup partition table invalid; auto-reverting to stock ESP 1.4.4: %s",
                base_msg,
            )
            reverted = False
            revert_note = ""
            try:
                await async_trigger_boot_stock(session, host, port, token)
                reverted = True
                revert_note = (
                    " Automatically triggered /boot-stock to revert to stock ESP 1.4.4."
                )
            except Exception as revert_exc:  # noqa: BLE001
                revert_note = f" Automatic /boot-stock revert also failed: {revert_exc}"
            raise OtaSafetyAbortError(
                "invalid_partition_table",
                f"{base_msg}{revert_note}",
                reverted_to_stock=reverted,
            )

        # Atomic move into place with strict 0600 permissions (contains factory NVS/keys).
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, final_path)
        os.chmod(final_path, 0o600)

        return BackupResult(
            path=str(final_path),
            sha256=sha1,
            size=OTA_REQUIRED_FLASH_SIZE_BYTES,
            verified_double_read=True,
        )
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


# =============================================================================
# Guard 6 — Hard Stage 2 Backup Gate & ESPHome Stage 2 YAML Generator
# =============================================================================


def _compute_file_sha256_and_magic(file_path: Path) -> tuple[str, bytes]:
    hasher = hashlib.sha256()
    magic = b""
    offset = 0
    magic_end = ESP32_PART_TABLE_OFFSET + len(ESP32_PART_ENTRY_MAGIC)
    magic_buf = bytearray()

    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(_FLASH_READ_CHUNK_BYTES)
            if not chunk:
                break
            start = offset
            end = start + len(chunk)
            if end > ESP32_PART_TABLE_OFFSET and start < magic_end:
                s0 = max(0, ESP32_PART_TABLE_OFFSET - start)
                s1 = min(len(chunk), magic_end - start)
                magic_buf.extend(chunk[s0:s1])
            hasher.update(chunk)
            offset = end
    magic = bytes(magic_buf)
    return hasher.hexdigest(), magic


def verify_backup_gate(
    checkpoint: RobotCheckpoint | dict[str, Any],
    backup_dir: str | Path,
) -> Path:
    """Hard-block Stage 2 unless a verified 8 MiB backup exists on disk with matching SHA-256."""
    if isinstance(checkpoint, RobotCheckpoint):
        backup_verified = checkpoint.backup_verified
        backup_path_raw = checkpoint.backup_path
        expected_sha = checkpoint.backup_sha256
    elif isinstance(checkpoint, dict):
        backup_verified = bool(checkpoint.get("backup_verified", False))
        backup_path_raw = checkpoint.get("backup_path")
        expected_sha = checkpoint.get("backup_sha256")
    else:
        raise OtaSafetyAbortError(
            "invalid_checkpoint",
            "Checkpoint must be a RobotCheckpoint or mapping.",
        )

    if not backup_verified:
        raise OtaSafetyAbortError(
            "backup_not_verified",
            (
                "Stage 2 is blocked until a double-read 8 MiB stock flash backup "
                "has been completed and verified."
            ),
        )

    if not backup_path_raw or not expected_sha:
        raise OtaSafetyAbortError(
            "backup_metadata_missing",
            "Stage 2 is blocked because checkpoint backup path or SHA-256 is missing.",
        )

    base_dir = Path(backup_dir).resolve()
    candidate = Path(str(backup_path_raw)).resolve()
    try:
        candidate.relative_to(base_dir)
    except ValueError as exc:
        raise OtaSafetyAbortError(
            "backup_path_outside_dir",
            f"Backup path {candidate} is outside the configured backup directory {base_dir}.",
        ) from exc

    if not candidate.is_file():
        raise OtaSafetyAbortError(
            "backup_file_missing",
            f"Verified 8 MiB backup file was not found on disk at {candidate}.",
        )

    size = candidate.stat().st_size
    if size != OTA_REQUIRED_FLASH_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "backup_size_invalid",
            (
                f"Backup file on disk is {size:,} bytes; expected exactly "
                f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
            ),
        )

    actual_sha, magic = _compute_file_sha256_and_magic(candidate)
    if magic != ESP32_PART_ENTRY_MAGIC:
        raise OtaSafetyAbortError(
            "invalid_partition_table",
            (
                f"Backup file at {candidate} is missing ESP32 partition table "
                f"magic (0xAA50) at offset 0x{ESP32_PART_TABLE_OFFSET:X}."
            ),
        )

    expected_norm = str(expected_sha).strip().lower()
    if not hmac.compare_digest(actual_sha, expected_norm):
        raise OtaSafetyAbortError(
            "backup_sha256_mismatch",
            (
                "On-disk 8 MiB backup SHA-256 does not match the verified checkpoint "
                f"(expected {expected_norm[:12]}..., got {actual_sha[:12]}...)."
            ),
        )

    return candidate


def _sanitize_esphome_name(name: str) -> str:
    slug = _SLUG_INVALID_RE.sub("-", (name or "").strip().lower()).strip("-")
    slug = slug[:31].strip("-")
    return slug or "poobot"


def _yaml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )
    return f'"{escaped}"'


def generate_stage2_yaml(
    name: str,
    friendly_name: str,
    enable_ble_proxy: bool = False,
    enable_stm32_controls: bool = True,
) -> str:
    """Generate copy-pasteable ESPHome Device Builder YAML for Stage 2.

    References upstream ``esphome-litter-robot`` (``LR4/2026.11.0``), omits the
    upstream default-password package, hardens Wi-Fi (``power_save_mode: none``,
    802.11k/v ``enable_rrm``/``enable_btm``), optionally enables STM32H563 live
    cycle/current telemetry & controls (``0x4E``, ``0x4F``, ``0x53``–``0x55``,
    ``0x38``, ``0x03``, ``0x0C``), and optionally enables an active 3-slot
    Bluetooth proxy with 25 s API-loss self-heal and ``logger: level: INFO``.
    """
    slug = _sanitize_esphome_name(name)
    display_name = (friendly_name or "").strip() or "Poobot"
    fallback_ssid = f"{slug}-fallback"[:32]

    lines: list[str] = [
        "# Poobots Stage 2 ESPHome Configuration (Litter-Robot 4)",
        "# Requires unique values in secrets.yaml: wifi_ssid, wifi_password,",
        "# api_key, ota_password, and ap_password.",
        "substitutions:",
        f"  name: {slug}",
        f"  friendly_name: {_yaml_quote(display_name)}",
        "",
        "packages:",
        "  lr4_upstream:",
        f"    url: {ESPHOME_UPSTREAM_REPO}",
        f"    ref: {ESPHOME_UPSTREAM_REF}",
        "    files:",
        "      - packages/litter-robot4/default.yaml",
        "      - packages/cat-tracker/weight-detection.yaml",
        "    refresh: 7d",
        "",
        "esphome:",
        "  name: ${name}",
        "  friendly_name: ${friendly_name}",
        "  name_add_mac_suffix: false",
    ]

    if enable_stm32_controls:
        lines.extend(
            [
                "  on_boot:",
                "    priority: -100",
                "    then:",
                "      - lambda: |-",
                "          using Reg = esphome::litter_robot4::Register;",
                "          id(my_litter_robot4)->add_on_register_update_callback([](Reg reg, uint16_t val) {",
                "            switch (static_cast<uint8_t>(reg)) {",
                "              case 0x38: id(usb_port_power).publish_state(val != 0); break;",
                "              case 0x4E:",
                "                if (!id(cycle_phase).has_state() || id(cycle_phase).state != val)",
                "                  id(cycle_phase).publish_state(val);",
                "                break;",
                "              case 0x4F:",
                "                if (!id(cycle_sub_status).has_state() || id(cycle_sub_status).state != val)",
                "                  id(cycle_sub_status).publish_state(val);",
                "                break;",
                "              case 0x53: id(hall_sensor_raw).publish_state(val); break;",
                "              case 0x54: id(globe_motor_amps_raw).publish_state(val); break;",
                "              case 0x55: id(hopper_motor_amps_raw).publish_state(val); break;",
                "              default: break;",
                "            }",
                "          });",
            ]
        )

    lines.extend(
        [
            "",
            "# INFO log level saves DRAM/CPU headroom (essential when BLE proxy is active)",
            "# Omit web_server and captive_portal to keep >100 KB free heap.",
            "logger:",
            "  level: INFO",
            "",
            "api:",
            "  encryption:",
            "    key: !secret api_key",
            "  reboot_timeout: 15min",
        ]
    )

    if enable_ble_proxy:
        lines.extend(
            [
                "  on_client_disconnected:",
                "    - script.execute: release_ble_after_api_loss",
            ]
        )

    lines.extend(
        [
            "",
            "ota:",
            "  - platform: esphome",
            "    password: !secret ota_password",
            "",
            "wifi:",
            "  ssid: !secret wifi_ssid",
            "  password: !secret wifi_password",
            "  power_save_mode: none",
            "  fast_connect: false",
            "  enable_rrm: true",
            "  enable_btm: true",
            "  reboot_timeout: 15min",
            "  ap:",
            f"    ssid: {_yaml_quote(fallback_ssid)}",
            "    password: !secret ap_password",
        ]
    )

    if enable_ble_proxy:
        lines.extend(
            [
                "",
                "# Active 3-slot Bluetooth Proxy with 25s API-loss link release guard",
                "esp32_ble_tracker:",
                "  scan_parameters:",
                "    active: true",
                "",
                "bluetooth_proxy:",
                "  active: true",
                "",
                "script:",
                "  - id: release_ble_after_api_loss",
                "    mode: restart",
                "    then:",
                "      - delay: 25s",
                "      - if:",
                "          condition:",
                "            not:",
                "              api.connected:",
                "          then:",
                "            - lambda: |-",
                '                ESP_LOGW("ble_proxy", "No API client for 25s: cycling BLE to release stale active links");',
                "            - ble.disable:",
                "            - delay: 2s",
                "            - ble.enable:",
            ]
        )

    if enable_stm32_controls:
        lines.extend(
            [
                "",
                "interval:",
                "  - interval: 30s",
                "    then:",
                "      - lambda: |-",
                "          using Reg = esphome::litter_robot4::Register;",
                "          static const uint8_t REGS[] = { 0x38, 0x4E, 0x4F, 0x53, 0x54, 0x55 };",
                "          for (uint8_t r : REGS) {",
                "            id(my_litter_robot4)->queue_register_read(static_cast<Reg>(r));",
                "          }",
                "  - interval: 1s",
                "    then:",
                "      - lambda: |-",
                "          using Reg = esphome::litter_robot4::Register;",
                "          bool active_cycle = (id(cycle_phase).has_state() && id(cycle_phase).state > 1) ||",
                "                              (id(cycle_sub_status).has_state() && id(cycle_sub_status).state > 1);",
                '          bool active_hopper = id(hopper_status).has_state() && id(hopper_status).state == "Dispensing";',
                "          if (active_cycle || active_hopper) {",
                "            static const uint8_t FAST_REGS[] = { 0x4E, 0x4F, 0x53, 0x54, 0x55 };",
                "            for (uint8_t r : FAST_REGS) {",
                "              id(my_litter_robot4)->queue_register_read(static_cast<Reg>(r));",
                "            }",
                "          }",
                "",
                "switch:",
                "  - platform: template",
                "    id: usb_port_power",
                '    name: "USB Port Power"',
                '    icon: "mdi:usb-port"',
                "    entity_category: config",
                "    optimistic: false",
                "    turn_on_action:",
                "      - lambda: |-",
                "          id(my_litter_robot4)->queue_register_write(static_cast<esphome::litter_robot4::Register>(0x38), 1);",
                "    turn_off_action:",
                "      - lambda: |-",
                "          id(my_litter_robot4)->queue_register_write(static_cast<esphome::litter_robot4::Register>(0x38), 0);",
                "",
                "sensor:",
                "  - platform: wifi_signal",
                '    name: "Wi-Fi Signal"',
                "    update_interval: 30s",
                "  - platform: uptime",
                '    name: "Uptime"',
                "    update_interval: 60s",
                "  - platform: template",
                "    id: cycle_phase",
                '    name: "Cycle Phase"',
                "    accuracy_decimals: 0",
                '    icon: "mdi:rotate-right"',
                "    entity_category: diagnostic",
                "  - platform: template",
                "    id: cycle_sub_status",
                '    name: "Cycle Sub-Status"',
                "    accuracy_decimals: 0",
                '    icon: "mdi:state-machine"',
                "    entity_category: diagnostic",
                "  - platform: template",
                "    id: hall_sensor_raw",
                '    name: "Hall Sensor"',
                '    unit_of_measurement: "%"',
                "    accuracy_decimals: 0",
                "    state_class: measurement",
                '    icon: "mdi:magnet"',
                "    entity_category: diagnostic",
                "  - platform: template",
                "    id: globe_motor_amps_raw",
                '    name: "Globe Motor Current"',
                '    unit_of_measurement: "mA"',
                "    device_class: current",
                "    accuracy_decimals: 0",
                "    state_class: measurement",
                '    icon: "mdi:current-dc"',
                "    entity_category: diagnostic",
                "  - platform: template",
                "    id: hopper_motor_amps_raw",
                '    name: "Hopper Motor Current"',
                '    unit_of_measurement: "mA"',
                "    device_class: current",
                "    accuracy_decimals: 0",
                "    state_class: measurement",
                '    icon: "mdi:current-dc"',
                "    entity_category: diagnostic",
                "",
                "button:",
                "  - platform: template",
                '    name: "Tare Scale"',
                '    icon: "mdi:scale-balance"',
                "    entity_category: config",
                "    on_press:",
                "      - lambda: |-",
                "          id(my_litter_robot4)->queue_register_write(static_cast<esphome::litter_robot4::Register>(0x03), 1);",
                "  - platform: template",
                '    name: "Dispense Litter (3s)"',
                '    icon: "mdi:tray-plus"',
                "    entity_category: config",
                "    on_press:",
                "      - lambda: |-",
                "          id(my_litter_robot4)->queue_register_write(static_cast<esphome::litter_robot4::Register>(0x0C), 0x0103);",
                "  - platform: restart",
                '    name: "Restart ESP32"',
                "  - platform: safe_mode",
                '    name: "Restart (Safe Mode)"',
            ]
        )
    else:
        lines.extend(
            [
                "",
                "sensor:",
                "  - platform: wifi_signal",
                '    name: "Wi-Fi Signal"',
                "    update_interval: 30s",
                "  - platform: uptime",
                '    name: "Uptime"',
                "    update_interval: 60s",
                "",
                "button:",
                "  - platform: restart",
                '    name: "Restart ESP32"',
                "  - platform: safe_mode",
                '    name: "Restart (Safe Mode)"',
            ]
        )

    return "\n".join(lines) + "\n"
