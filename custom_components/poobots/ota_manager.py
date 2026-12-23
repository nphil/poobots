"""Wireless stock-to-ESPHome migration: every guard between a working robot and a brick.

The stock ESP 1.4.4 firmware is told to download a small "Stage 1" ESPHome image into its
spare app slot. Stage 1 stays unconfirmed (any reboot returns the robot to stock) and
refuses OTA until this integration has stored a verified 8 MiB backup of the whole flash.

1. Hardware/firmware allowlist (``LR4S`` + ESP ``1.4.4``).
2. Live preflight on fresh telemetry (idle ``Ready``, no cat, bonnet on, no fault), repeated
   right before the job is published and while the image is downloading.
3. Stage 1 image validation (ESP32 structure, checksum, appended hash, size, pinned SHA-256).
4. One temporary HTTPS server: one image, random path, paced 2 KB chunks.
5. Stage 1 partition audit and a double-read 8 MiB backup whose bootloader, partition table
   and stock app are checked; a bad layout sends the robot back to stock (``/boot-stock``).
6. No Stage 2 configuration without that backup on disk and matching its checkpoint hash.

Nothing here can send macro commands or touch the STM32.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager, suppress
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
import hashlib
import hmac
import inspect
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import struct
import tempfile
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

import aiohttp
from aiohttp import web

from .const import (
    DEFAULT_OTA_HTTPS_PORT,
    DEFAULT_STAGE1_HTTP_PORT,
    ESP32_IMAGE_MAGIC,
    ESP32_PART_ENTRY_MAGIC,
    ESP32_PART_TABLE_OFFSET,
    MACRO_REQUEST_STATE,
    OTA_ALLOWED_ESP_VERSIONS,
    OTA_ALLOWED_SERIAL_PREFIXES,
    OTA_MAX_IMAGE_SIZE_BYTES,
    OTA_MIN_SLOT_SIZE_BYTES,
    OTA_REQUIRED_FLASH_SIZE_BYTES,
    REPO_URL,
    STORAGE_STATE_KEY,
    STORAGE_VERSION,
    VERSION,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .mqtt_server import PoobotsDevice

_LOGGER = logging.getLogger(__name__)

# Fault values considered benign / inactive during preflight.
_BENIGN_FAULT_VALUES: frozenset[str] = frozenset({"none", "ok", "0", "off"})

# Proven safe HTTPS OTA pacing for stock ESP 1.4.4 (avoids 20 s task WDT reset).
DEFAULT_OTA_CHUNK_BYTES = 2048
DEFAULT_OTA_CHUNK_DELAY_S = 0.015
_SERVER_SHUTDOWN_S = 2.0

# AWS IoT Jobs statuses after which the robot will not install the image.
_FAILED_JOB_STATUSES: frozenset[str] = frozenset(
    {"FAILED", "REJECTED", "CANCELED", "CANCELLED", "TIMED_OUT", "REMOVED"}
)
_POLL_S = 0.25

# ESP32 image and flash layout.
_BOOTLOADER_OFFSET = 0x1000
_PARTITION_TABLE_BYTES = 0xC00
_PARTITION_MD5_MAGIC = b"\xeb\xeb"
_APP_DESC_MAGIC = b"\x32\x54\xcd\xab"
_ESP32_CHIP_ID = 0
_FLASH_SIZE_CODE_8MB = 3
_APP_SUBTYPES = (0x10, 0x11)  # ota_0, ota_1

_STAGE1_TIMEOUT = aiohttp.ClientTimeout(total=20, sock_connect=10)
_FLASH_TIMEOUT = aiohttp.ClientTimeout(total=900, sock_connect=10, sock_read=30)
_FLASH_READ_CHUNK_BYTES = 65536
_MAX_JSON_BYTES = 65536

_SERIAL_FILENAME_RE = re.compile(r"[A-Z0-9_-]{4,32}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_TOKEN_RE = re.compile(r"[A-Za-z0-9._~-]{1,128}")
_HOSTNAME_RE = re.compile(r"[A-Za-z0-9._-]{1,253}")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9-]+")

ProgressCallback = Callable[[str, int, int], Awaitable[None] | None]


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


@contextmanager
def _exclusive(active: set[str], key: str, message: str) -> Iterator[None]:
    """Allow one operation per robot at a time."""
    if key in active:
        raise OtaSafetyAbortError("ota_in_progress", message)
    active.add(key)
    try:
        yield
    finally:
        active.discard(key)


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
            stage1_port = int(raw_port) if raw_port is not None else DEFAULT_STAGE1_HTTP_PORT
        except TypeError, ValueError:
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


_CHECKPOINT_FIELDS: frozenset[str] = frozenset(
    item.name for item in fields(RobotCheckpoint) if item.name != "serial"
)


class CheckpointBackend(Protocol):
    """The part of Home Assistant's ``Store`` that checkpoints need."""

    async def async_load(self) -> dict[str, Any] | None: ...

    async def async_save(self, data: dict[str, Any]) -> None: ...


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
        hass: HomeAssistant | None = None,
        *,
        store: CheckpointBackend | None = None,
        storage_key: str = STORAGE_STATE_KEY,
        storage_version: int = STORAGE_VERSION,
    ) -> None:
        self._store: CheckpointBackend
        if store is not None:
            self._store = store
        elif hass is not None:
            from homeassistant.helpers.storage import Store

            # The checkpoint holds the Stage 1 token.
            self._store = Store[dict[str, Any]](hass, storage_version, storage_key, private=True)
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

    async def _async_load_locked(self) -> None:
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

    async def _async_save_locked(self) -> None:
        await self._store.async_save(
            {"robots": {serial: cp.to_dict() for serial, cp in self._robots.items()}}
        )

    async def async_load(self) -> dict[str, RobotCheckpoint]:
        """Load persisted checkpoints from storage."""
        async with self._lock:
            await self._async_load_locked()
            return dict(self._robots)

    async def async_save(self) -> None:
        """Persist all robot checkpoints to storage."""
        async with self._lock:
            # Saving before loading would overwrite every other robot with nothing.
            if not self._loaded:
                await self._async_load_locked()
            await self._async_save_locked()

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
        if unknown := set(updates) - _CHECKPOINT_FIELDS:
            raise ValueError(f"Unknown checkpoint field: {sorted(unknown)!r}")
        async with self._lock:
            if not self._loaded:
                await self._async_load_locked()
            cp = self._robots.get(norm)
            if cp is None:
                cp = self._robots[norm] = RobotCheckpoint(serial=norm)
            for field_name, field_value in updates.items():
                setattr(cp, field_name, field_value)
            cp.updated_at = datetime.now(UTC).isoformat()
            await self._async_save_locked()
            return cp

    async def async_reset(self, serial: str) -> None:
        """Remove the checkpoint entry for ``serial`` and persist."""
        norm = self._normalize_serial(serial)
        async with self._lock:
            if not self._loaded:
                await self._async_load_locked()
            self._robots.pop(norm, None)
            await self._async_save_locked()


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
    cat_detected: bool | None,
    bonnet_removed: bool | None,
    fault: str | bool | None,
    connected: bool,
) -> OtaPreflightResult:
    """Evaluate Guards 1 & 2 before permitting Option B wireless Stage 1 OTA.

    ``None`` for the cat or bonnet sensor means "never reported" and blocks.
    ``fault=None`` means "no fault"; callers that hold a live device use
    :func:`evaluate_device_preflight`, which also blocks an unknown motor state.
    """
    unknown = [
        name
        for name, value in (("cat sensor", cat_detected), ("bonnet sensor", bonnet_removed))
        if value is None
    ]
    return _evaluate_preflight(
        serial,
        esp_version,
        mainboard_version,
        status,
        cat_detected,
        bonnet_removed,
        fault,
        connected,
        unknown,
    )


def evaluate_device_preflight(serial: str, device: PoobotsDevice | None) -> OtaPreflightResult:
    """Evaluate Guards 1 & 2 on a live robot; anything unreported blocks."""
    if device is None:
        return evaluate_ota_preflight(serial, None, None, None, None, None, None, False)
    state = device.state
    motor_fault = state.motor_fault
    unknown = [
        name
        for name, value in (
            ("cat sensor", state.cat_detected),
            ("bonnet sensor", state.bonnet_removed),
            ("globe motor", motor_fault),
        )
        if value is None
    ]
    return _evaluate_preflight(
        serial,
        state.esp_version,
        state.mainboard_version,
        state.status,
        state.cat_detected,
        state.bonnet_removed,
        motor_fault,
        device.connected,
        unknown,
    )


def _evaluate_preflight(
    serial: str | None,
    esp_version: str | None,
    mainboard_version: str | None,
    status: str | None,
    cat_detected: bool | None,
    bonnet_removed: bool | None,
    fault: str | bool | None,
    connected: bool,
    unknown: list[str],
) -> OtaPreflightResult:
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
                    f"This robot's serial does not start with an allowlisted revision "
                    f"prefix ({allowed_prefixes}). LR4C and other unverified hardware "
                    "revisions are blocked until their 8 MiB flash and dual-OTA partition "
                    "layout are verified on real hardware."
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

    if unknown:
        blockers.append(
            {
                "code": "telemetry_unknown",
                "title": "The robot has not reported every safety sensor",
                "detail": (
                    f"No reading yet from: {', '.join(unknown)}. Wait for the robot to "
                    "report, or run one clean cycle and try again."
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
        clean_fault = (fault or "").strip()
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


@dataclass(frozen=True, slots=True)
class EspAppInfo:
    """What an ESP32 application image says about itself."""

    project_name: str
    version: str
    flash_size_code: int


def validate_firmware_image(
    data: bytes,
    expected_sha256: str | None = None,
) -> str:
    """Cheap first checks on an OTA binary; returns its SHA-256.

    Verifies non-empty payload, maximum size within the 2 MiB OTA slot margin
    (``OTA_MAX_IMAGE_SIZE_BYTES``), ESP32 image magic byte ``0xE9``, and
    optional constant-time lowercase hex SHA-256 verification.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise OtaSafetyAbortError(
            "invalid_image_type",
            "Firmware image must be raw bytes.",
        )

    if not len(data):
        raise OtaSafetyAbortError(
            "empty_image",
            "Firmware image is empty (0 bytes); refusing to serve.",
        )

    if len(data) > OTA_MAX_IMAGE_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "image_too_large",
            (
                f"Firmware image is {len(data):,} bytes, exceeding the safe slot "
                f"limit of {OTA_MAX_IMAGE_SIZE_BYTES:,} bytes."
            ),
        )

    if data[0] != ESP32_IMAGE_MAGIC:
        raise OtaSafetyAbortError(
            "invalid_esp32_magic",
            (
                f"Firmware image starts with 0x{data[0]:02X} instead of the "
                f"ESP32 image magic byte 0x{ESP32_IMAGE_MAGIC:02X}."
            ),
        )

    actual_sha256 = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None:
        expected_norm = expected_sha256.strip().lower()
        if not hmac.compare_digest(actual_sha256.encode(), expected_norm.encode()):
            raise OtaSafetyAbortError(
                "sha256_mismatch",
                (
                    "Firmware image SHA-256 checksum mismatch "
                    f"(expected {expected_norm}, got {actual_sha256})."
                ),
            )

    return actual_sha256


def _xor_bytes(data: memoryview) -> int:
    """XOR of all bytes, folded on big integers instead of a Python loop."""
    value = int.from_bytes(data, "little")
    size = len(data)
    while size > 1:
        half = (size + 1) // 2
        value = (value & ((1 << (half * 8)) - 1)) ^ (value >> (half * 8))
        size = half
    return value


def validate_esp32_app_image(data: bytes | bytearray | memoryview) -> EspAppInfo:
    """Verify a complete ESP32 (classic) application image, as the bootloader would.

    ``data`` may be a whole flash slot: bytes after the image are ignored. Checks
    the chip id, every segment, the XOR checksum, the appended SHA-256 and the
    application descriptor, so a truncated or altered image is refused.
    """
    view = memoryview(data)
    total = len(view)

    def bad(reason: str) -> NoReturn:
        raise OtaSafetyAbortError("invalid_app_image", f"ESP32 application image {reason}.")

    if total < 112 or view[0] != ESP32_IMAGE_MAGIC:
        bad("has no ESP32 image header")
    if int.from_bytes(view[12:14], "little") != _ESP32_CHIP_ID:
        bad("was built for a different chip")
    segments = view[1]
    if not 1 <= segments <= 16:
        bad("has an invalid segment count")

    offset = 24
    checksum = 0xEF
    for _ in range(segments):
        if offset + 8 > total:
            bad("is truncated")
        (length,) = struct.unpack_from("<I", view, offset + 4)
        offset += 8
        if length > total - offset:
            bad("is truncated")
        checksum ^= _xor_bytes(view[offset : offset + length])
        offset += length

    end = (offset | 15) + 1
    if end > total:
        bad("is truncated")
    if view[end - 1] != checksum:
        bad("fails its checksum")
    if view[23] == 1:
        if end + 32 > total:
            bad("is truncated")
        if hashlib.sha256(view[:end]).digest() != view[end : end + 32]:
            bad("fails its SHA-256")

    if view[32:36] != _APP_DESC_MAGIC:
        bad("has no application descriptor")

    def text(start: int) -> str:
        return bytes(view[start : start + 32]).split(b"\0", 1)[0].decode("utf-8", "replace")

    return EspAppInfo(project_name=text(80), version=text(48), flash_size_code=view[3] >> 4)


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


def _url_host(host: str) -> str:
    """A validated host or IP literal, safe to place in a URL."""
    clean = host.strip()
    if _HOSTNAME_RE.fullmatch(clean):
        return clean
    try:
        address = ipaddress.ip_address(clean.strip("[]"))
    except ValueError:
        raise OtaSafetyAbortError(
            "invalid_host", "That is not a host name or IP address."
        ) from None
    return f"[{address}]" if address.version == 6 else str(address)


class LocalOtaHttpsServer:
    """Single-image temporary HTTPS server for stock ``esp_https_ota`` downloads.

    Serves one validated firmware buffer at ``/ota/<random-32-hex>/firmware.bin``
    with explicit ``Content-Length`` and 2 KB paced writes (15 ms default delay)
    proven to prevent the stock ``ESP 1.4.4`` 20 s task watchdog reset during OTA
    streaming. ``gate`` is asked before the download and before every chunk; a
    reason stops the transfer for good, which the robot discards as incomplete.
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
        if validate_esp32_app_image(firmware_bytes).flash_size_code != _FLASH_SIZE_CODE_8MB:
            raise OtaSafetyAbortError(
                "invalid_app_image", "Stage 1 must be built for the robot's 8 MiB flash."
            )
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
        #: Set once the download completed, was blocked, or the server stopped.
        self.finished = asyncio.Event()
        self.gate: Callable[[], str | None] | None = None
        self.blocked_reason: str | None = None

        self._runner: web.AppRunner | None = None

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
        port = "" if self._port == 443 else f":{self._port}"
        return f"https://{_url_host(hostname)}{port}{self.path}"

    def _blocked(self) -> str | None:
        if (
            self.blocked_reason is None
            and self.gate is not None
            and (reason := self.gate()) is not None
        ):
            _LOGGER.warning("Stopped the Stage 1 download: %s", reason)
            self.blocked_reason = reason
            self.finished.set()
        return self.blocked_reason

    async def _handle_firmware(self, request: web.Request) -> web.StreamResponse:
        if self._blocked() is not None:
            return web.Response(status=503, text="The robot is not safe to flash right now")
        self.downloads_started += 1
        self.bytes_sent = 0
        self.client_ip = request.remote

        response = web.StreamResponse(
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(self.total_bytes),
                "Cache-Control": "no-store",
            }
        )
        await response.prepare(request)
        await _emit_progress(self._progress_cb, "ota_upload", 0, self.total_bytes)

        view = memoryview(self._firmware)
        for offset in range(0, self.total_bytes, self._chunk_size):
            if self._blocked() is not None:
                if request.transport is not None:
                    request.transport.abort()
                return response
            chunk = view[offset : offset + self._chunk_size]
            await response.write(chunk)
            self.bytes_sent += len(chunk)
            await _emit_progress(self._progress_cb, "ota_upload", self.bytes_sent, self.total_bytes)
            if self._chunk_delay_s > 0 and self.bytes_sent < self.total_bytes:
                await asyncio.sleep(self._chunk_delay_s)

        await response.write_eof()
        self.downloads_completed += 1
        self.download_complete_event.set()
        self.finished.set()
        return response

    async def async_start(self) -> None:
        """Start listening on the configured TLS port."""
        if self._runner is not None:
            return
        app = web.Application()
        app.router.add_get(self.path, self._handle_firmware, allow_head=False)
        # No access log: the path is the download's only secret.
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=_SERVER_SHUTDOWN_S)
        try:
            await runner.setup()
            await web.TCPSite(
                runner, host=self._host, port=self._port, ssl_context=self._ssl_context
            ).start()
        except BaseException:
            await runner.cleanup()
            raise
        if self._port == 0:
            self._port = int(runner.addresses[0][1])
        self.finished.clear()
        self._runner = runner

    async def async_stop(self) -> None:
        """Close the listener and every connection; safe to call twice."""
        runner, self._runner = self._runner, None
        if runner is None:
            return
        try:
            await runner.cleanup()
        finally:
            self.finished.set()

    async def __aenter__(self) -> LocalOtaHttpsServer:
        await self.async_start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.async_stop()


# =============================================================================
# Guard 5 — Stage 1 client, partition audit, verified backup
# =============================================================================


def _check_token(token: str) -> str:
    clean = (token or "").strip()
    if not _TOKEN_RE.fullmatch(clean):
        raise OtaSafetyAbortError(
            "invalid_token", "The backup token is empty or has characters Stage 1 never uses."
        )
    return clean


def _stage1_url(host: str, port: int, path: str) -> str:
    if not 0 < port < 65536:
        raise OtaSafetyAbortError("invalid_host", "The Stage 1 port must be between 1 and 65535.")
    return f"http://{_url_host(host)}:{port}{path}"


async def _stage1_call(
    session: aiohttp.ClientSession,
    method: str,
    host: str,
    port: int,
    path: str,
    token: str,
    code: str,
) -> tuple[int, bytes]:
    """One small Stage 1 request with a deadline, no redirects and a bounded reply."""
    url = _stage1_url(host, port, path)
    params = {"token": _check_token(token)}
    body = bytearray()
    try:
        async with session.request(
            method, url, params=params, timeout=_STAGE1_TIMEOUT, allow_redirects=False
        ) as resp:
            async for chunk in resp.content.iter_chunked(4096):
                body += chunk
                if len(body) > _MAX_JSON_BYTES:
                    raise OtaSafetyAbortError(code, f"Stage 1 {path} sent an oversized reply.")
            return resp.status, bytes(body)
    except (aiohttp.ClientError, TimeoutError, OSError, ValueError) as err:
        # The error text can contain the URL with the token; keep only its type.
        raise OtaSafetyAbortError(
            code, f"Could not talk to Stage 1 {path}: {type(err).__name__}."
        ) from None


def _json_reply(status: int, body: bytes, path: str, code: str) -> dict[str, Any]:
    if status != 200:
        raise OtaSafetyAbortError(code, f"Stage 1 {path} answered HTTP {status}.")
    try:
        data = json.loads(body)
    except ValueError, RecursionError:
        data = None
    if not isinstance(data, dict):
        raise OtaSafetyAbortError(code, f"Stage 1 {path} did not return a JSON object.")
    return data


async def async_trigger_boot_stock(
    session: aiohttp.ClientSession,
    host: str,
    port: int = DEFAULT_STAGE1_HTTP_PORT,
    token: str = "",
) -> dict[str, Any]:
    """Send ``POST /boot-stock`` to Stage 1 to revert to stock ESP 1.4.4."""
    status, body = await _stage1_call(
        session, "POST", host, port, "/boot-stock", token, "boot_stock_failed"
    )
    data = _json_reply(status, body, "/boot-stock", "boot_stock_failed")
    if not isinstance(data.get("rebooting_to"), str):
        raise OtaSafetyAbortError(
            "boot_stock_failed", "Stage 1 did not confirm that it is rebooting into stock."
        )
    return data


async def _async_unlock_stage1_ota(
    session: aiohttp.ClientSession, host: str, port: int, token: str
) -> None:
    """Tell Stage 1 the backup is safe, so it may accept the Stage 2 upload."""
    status, body = await _stage1_call(
        session, "POST", host, port, "/unlock-ota", token, "unlock_failed"
    )
    if status == 404:  # a Stage 1 without the OTA lock
        return
    if _json_reply(status, body, "/unlock-ota", "unlock_failed").get("ota_unlocked") is not True:
        raise OtaSafetyAbortError("unlock_failed", "Stage 1 did not unlock OTA.")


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
    if not _SERIAL_FILENAME_RE.fullmatch(clean):
        raise OtaSafetyAbortError(
            "invalid_serial",
            "Refusing an unsafe serial for the backup filename.",
        )
    return clean


def _info_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("not a non-negative integer")
    return value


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
        flash_size = _info_int(info.get("flash_size"))
        physical_size = _info_int(info.get("flash_physical_size"))
    except ValueError:
        raise OtaSafetyAbortError(
            "invalid_flash_size", "Stage 1 did not report a numeric flash size."
        ) from None
    if (
        flash_size != OTA_REQUIRED_FLASH_SIZE_BYTES
        or physical_size != OTA_REQUIRED_FLASH_SIZE_BYTES
    ):
        raise OtaSafetyAbortError(
            "unexpected_flash_size",
            (
                f"Stage 1 reported {flash_size:,} bytes of flash ({physical_size:,} physical); "
                f"expected exactly {OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
            ),
        )

    running = info.get("running")
    next_ota = info.get("next_ota")
    if not isinstance(running, dict) or not isinstance(next_ota, dict):
        raise OtaSafetyAbortError(
            "missing_ota_partitions",
            "Stage 1 /info is missing 'running' or 'next_ota' partition metadata.",
        )

    slots: dict[str, tuple[int, int]] = {}
    for key, slot in (("running", running), ("next_ota", next_ota)):
        try:
            if slot["type"] != 0 or slot["subtype"] not in _APP_SUBTYPES:
                raise ValueError("not an OTA app slot")
            slots[key] = (_info_int(slot["address"]), _info_int(slot["size"]))
        except KeyError, ValueError:
            raise OtaSafetyAbortError(
                "invalid_ota_partitions",
                f"Stage 1 /info does not describe '{key}' as an OTA application slot.",
            ) from None
    (running_addr, running_size), (next_addr, next_size) = slots["running"], slots["next_ota"]

    for label, size, code in (
        ("Running", running_size, "running_slot_too_small"),
        ("Inactive", next_size, "next_slot_too_small"),
    ):
        if size < OTA_MIN_SLOT_SIZE_BYTES:
            raise OtaSafetyAbortError(
                code,
                (
                    f"{label} OTA slot is {size:,} bytes, below the minimum safe slot "
                    f"size of {OTA_MIN_SLOT_SIZE_BYTES:,} bytes."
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


def _parse_partition_table(dump: memoryview) -> dict[int, tuple[int, int, int]]:
    """Parse the partition table in a flash dump into ``address: (type, subtype, size)``."""

    def bad(reason: str) -> NoReturn:
        raise OtaSafetyAbortError(
            "invalid_partition_table", f"The partition table in the flash dump {reason}."
        )

    table = bytes(dump[ESP32_PART_TABLE_OFFSET : ESP32_PART_TABLE_OFFSET + _PARTITION_TABLE_BYTES])
    partitions: dict[int, tuple[int, int, int]] = {}
    digest = hashlib.md5(usedforsecurity=False)
    for start in range(0, len(table), 32):
        entry = table[start : start + 32]
        if entry[:2] == ESP32_PART_ENTRY_MAGIC:
            kind, subtype, address, size = struct.unpack_from("<BBII", entry, 2)
            if address in partitions:
                bad("lists one address twice")
            partitions[address] = (kind, subtype, size)
            digest.update(entry)
        elif entry[:2] == _PARTITION_MD5_MAGIC:
            if entry[16:] != digest.digest():
                bad("fails its MD5")
        elif entry == b"\xff" * 32:
            break
        else:
            bad("has a damaged entry")
    if not partitions:
        bad("is missing (no 0xAA50 entry)")

    previous_end = ESP32_PART_TABLE_OFFSET + 0x1000
    for address, (_, _, size) in sorted(partitions.items()):
        if address < previous_end or size == 0 or address + size > len(dump):
            bad("has overlapping or out-of-range partitions")
        previous_end = address + size
    return partitions


def _verify_flash_dump(dump: memoryview, audit: Stage1AuditResult) -> None:
    """Prove the backup can restore the robot and that stock is still in the other slot."""
    if dump[_BOOTLOADER_OFFSET] != ESP32_IMAGE_MAGIC:
        raise OtaSafetyAbortError(
            "invalid_bootloader", "The flash dump has no bootloader at 0x1000."
        )
    partitions = _parse_partition_table(dump)
    data_subtypes = {sub for kind, sub, _ in partitions.values() if kind == 1}
    if not {0x00, 0x02} <= data_subtypes:  # otadata, nvs
        raise OtaSafetyAbortError(
            "invalid_partition_table", "The flash dump lacks the otadata or nvs partition."
        )
    for address, size in (
        (audit.running_address, audit.running_size),
        (audit.next_ota_address, audit.next_ota_size),
    ):
        entry = partitions.get(address)
        if entry is None or entry[0] != 0 or entry[1] not in _APP_SUBTYPES or entry[2] != size:
            raise OtaSafetyAbortError(
                "invalid_partition_table",
                "Stage 1 /info and the partition table in the flash dump disagree.",
            )

    try:
        stock = validate_esp32_app_image(
            dump[audit.next_ota_address : audit.next_ota_address + audit.next_ota_size]
        )
        running = validate_esp32_app_image(
            dump[audit.running_address : audit.running_address + audit.running_size]
        )
    except OtaSafetyAbortError as err:
        raise OtaSafetyAbortError(
            "stock_app_missing",
            f"An app slot does not hold a bootable image ({err.message}) Stock may be gone; "
            "do not flash anything until this is understood.",
        ) from err
    if stock.project_name == running.project_name or stock.project_name.startswith("poobot"):
        raise OtaSafetyAbortError(
            "stock_app_missing",
            "The other app slot holds ESPHome, not the stock firmware, so there is nothing to "
            "back up as stock and nothing to roll back to.",
        )


def _write_backup(dump: bytearray, sha256: str, backup_dir: Path, serial: str) -> Path:
    """Store the dump atomically, mode 0600, never replacing a different backup."""
    final = backup_dir / f"{serial}_esp144_8mb.bin"
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_dir.chmod(0o700)
        for stale in backup_dir.glob(f".{serial}_backup_*.tmp"):
            stale.unlink(missing_ok=True)
        descriptor, name = tempfile.mkstemp(
            dir=backup_dir, prefix=f".{serial}_backup_", suffix=".tmp"
        )
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(dump)
                handle.flush()
                os.fsync(handle.fileno())
            if final.exists():
                with final.open("rb") as handle:
                    old = hashlib.file_digest(handle, "sha256").hexdigest()
                if old != sha256:
                    os.replace(final, backup_dir / f"{serial}_esp144_8mb.{old[:12]}.bin")
            os.replace(temporary, final)
        finally:
            temporary.unlink(missing_ok=True)
        directory = os.open(backup_dir, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as err:
        raise OtaSafetyAbortError(
            "backup_write_failed",
            f"Could not store the backup: {err.strerror or type(err).__name__}.",
        ) from err
    return final


def _verify_and_store(
    dump: bytearray, sha256: str, audit: Stage1AuditResult, backup_dir: Path, serial: str
) -> Path:
    _verify_flash_dump(memoryview(dump), audit)
    return _write_backup(dump, sha256, backup_dir, serial)


async def _async_read_flash(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    token: str,
    *,
    sink: bytearray | None,
    stage: str,
    progress_cb: ProgressCallback | None,
) -> str:
    """Stream one full 8 MiB ``/flash.bin`` read and return its SHA-256."""
    url = _stage1_url(host, port, "/flash.bin")
    params = {"token": _check_token(token)}
    hasher = hashlib.sha256()
    total = 0
    try:
        async with session.get(
            url, params=params, timeout=_FLASH_TIMEOUT, allow_redirects=False
        ) as resp:
            if resp.status != 200:
                raise OtaSafetyAbortError(
                    "flash_read_failed", f"Stage 1 /flash.bin answered HTTP {resp.status}."
                )
            async for chunk in resp.content.iter_chunked(_FLASH_READ_CHUNK_BYTES):
                end = total + len(chunk)
                if end > OTA_REQUIRED_FLASH_SIZE_BYTES:
                    raise OtaSafetyAbortError(
                        "backup_size_invalid", "Stage 1 sent more than 8 MiB of flash."
                    )
                if sink is not None:
                    sink[total:end] = chunk
                hasher.update(chunk)
                total = end
                await _emit_progress(progress_cb, stage, total, OTA_REQUIRED_FLASH_SIZE_BYTES)
    except (aiohttp.ClientError, TimeoutError, OSError) as err:
        raise OtaSafetyAbortError(
            "flash_read_failed", f"Reading the flash failed: {type(err).__name__}."
        ) from None
    if total != OTA_REQUIRED_FLASH_SIZE_BYTES:
        raise OtaSafetyAbortError(
            "backup_size_invalid",
            f"Stage 1 sent {total:,} bytes of flash; expected {OTA_REQUIRED_FLASH_SIZE_BYTES:,}.",
        )
    return hasher.hexdigest()


async def _async_revert_and_raise(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    token: str,
    error: OtaSafetyAbortError,
) -> NoReturn:
    try:
        await async_trigger_boot_stock(session, host, port, token)
    except OtaSafetyAbortError as revert_error:
        raise OtaSafetyAbortError(
            error.code,
            f"{error.message} Returning to stock also failed ({revert_error.message}) "
            "Power-cycle the robot: until OTA is unlocked that boots stock.",
        ) from error
    raise OtaSafetyAbortError(
        error.code,
        f"{error.message} The robot is rebooting back into stock firmware.",
        reverted_to_stock=True,
    ) from error


_BACKUPS_ACTIVE: set[str] = set()


async def async_backup_and_verify_stage1(
    session: aiohttp.ClientSession,
    host: str,
    port: int,
    token: str,
    backup_dir: str | Path,
    serial: str,
    progress_cb: ProgressCallback | None = None,
) -> BackupResult:
    """Audit Stage 1, store a double-read verified 8 MiB backup, then unlock Stage 1 OTA.

    A flash layout Stage 2 cannot safely use sends ``POST /boot-stock`` before
    raising :class:`OtaSafetyAbortError`.
    """
    clean_serial = _sanitize_serial_for_filename(serial)
    with _exclusive(_BACKUPS_ACTIVE, clean_serial, "A backup of this robot is already running."):
        status, body = await _stage1_call(
            session, "GET", host, port, "/info", token, "stage1_info_failed"
        )
        info = _json_reply(status, body, "/info", "stage1_info_failed")
        try:
            audit = audit_stage1_info(info)
        except OtaSafetyAbortError as err:
            await _async_revert_and_raise(session, host, port, token, err)

        dump = bytearray(OTA_REQUIRED_FLASH_SIZE_BYTES)
        first = await _async_read_flash(
            session, host, port, token, sink=dump, stage="backup_read_1", progress_cb=progress_cb
        )
        second = await _async_read_flash(
            session, host, port, token, sink=None, stage="backup_read_2", progress_cb=progress_cb
        )
        if first != second:
            raise OtaSafetyAbortError(
                "backup_double_read_mismatch",
                "Two reads of the flash differ, so neither can be trusted. Nothing was saved; "
                "check the Wi-Fi signal and try again.",
            )

        try:
            path = await asyncio.to_thread(
                _verify_and_store, dump, first, audit, Path(backup_dir), clean_serial
            )
        except OtaSafetyAbortError as err:
            if err.code in ("invalid_partition_table", "invalid_bootloader"):
                await _async_revert_and_raise(session, host, port, token, err)
            raise

        await _async_unlock_stage1_ota(session, host, port, token)
        return BackupResult(path=str(path), sha256=first, size=len(dump))


# =============================================================================
# Guard 6 — Stage 2 backup gate
# =============================================================================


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

    try:
        base_dir = Path(backup_dir).resolve()
        candidate = Path(str(backup_path_raw)).resolve()
        candidate.relative_to(base_dir)
    except (OSError, ValueError) as exc:
        raise OtaSafetyAbortError(
            "backup_path_outside_dir",
            "The recorded backup path is not inside the backup directory.",
        ) from exc

    try:
        # O_NONBLOCK so a FIFO in the backup directory cannot hang the caller.
        descriptor = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise FileNotFoundError(candidate)
            if info.st_size != OTA_REQUIRED_FLASH_SIZE_BYTES:
                raise OtaSafetyAbortError(
                    "backup_size_invalid",
                    (
                        f"Backup file on disk is {info.st_size:,} bytes; expected exactly "
                        f"{OTA_REQUIRED_FLASH_SIZE_BYTES:,} bytes (8 MiB)."
                    ),
                )
            handle.seek(ESP32_PART_TABLE_OFFSET)
            magic = handle.read(len(ESP32_PART_ENTRY_MAGIC))
            handle.seek(0)
            actual_sha = hashlib.file_digest(handle, "sha256").hexdigest()
    except FileNotFoundError:
        raise OtaSafetyAbortError(
            "backup_file_missing", "The verified 8 MiB backup file is not on disk."
        ) from None
    except OSError as err:
        raise OtaSafetyAbortError(
            "backup_unreadable",
            f"The backup file cannot be read: {err.strerror or type(err).__name__}.",
        ) from err

    if magic != ESP32_PART_ENTRY_MAGIC:
        raise OtaSafetyAbortError(
            "invalid_partition_table",
            (
                "The backup file is missing the ESP32 partition table magic (0xAA50) "
                f"at offset 0x{ESP32_PART_TABLE_OFFSET:X}."
            ),
        )

    expected_norm = str(expected_sha).strip().lower()
    if not hmac.compare_digest(actual_sha.encode(), expected_norm.encode()):
        raise OtaSafetyAbortError(
            "backup_sha256_mismatch",
            (
                "On-disk 8 MiB backup SHA-256 does not match the verified checkpoint "
                f"(expected {expected_norm[:12]}..., got {actual_sha[:12]}...)."
            ),
        )

    return candidate


# =============================================================================
# Stage 1 over the air: one server, one job, guards until the last byte
# =============================================================================


class OtaBroker(Protocol):
    """The part of the local MQTT broker the Stage 1 flash needs."""

    @property
    def devices(self) -> Mapping[str, PoobotsDevice]: ...

    async def async_send_commands(self, serial: str, commands: Sequence[str]) -> None: ...

    async def async_publish_ota_job(self, serial: str, job_id: str, firmware_url: str) -> None: ...

    def clear_ota_job(self, serial: str) -> None: ...


OtaServe = Callable[[LocalOtaHttpsServer], AbstractAsyncContextManager[None]]

_STAGE1_OTA_ACTIVE: set[str] = set()


@asynccontextmanager
async def _serve_ota(server: LocalOtaHttpsServer) -> AsyncIterator[None]:
    await server.async_start()
    try:
        yield
    finally:
        await server.async_stop()


async def _async_fresh_state(broker: OtaBroker, serial: str, timeout_s: float) -> None:
    """Ask the robot for its state and wait until it reports its status again."""
    device = broker.devices.get(serial)
    if device is None or not device.connected:
        raise OtaSafetyAbortError("preflight_changed", "The robot is no longer connected.")
    previous = device.state.status
    device.state.status = None
    try:
        await broker.async_send_commands(serial, [MACRO_REQUEST_STATE])
        async with asyncio.timeout(timeout_s):
            # The device state has no change event to wait on.
            while device.state.status is None:  # noqa: ASYNC110
                await asyncio.sleep(_POLL_S)
    except TimeoutError:
        raise OtaSafetyAbortError(
            "stale_telemetry",
            "The robot did not report its current status, so it is not safe to flash.",
        ) from None
    except (ConnectionError, ValueError) as err:
        raise OtaSafetyAbortError(
            "robot_unreachable", f"Could not ask the robot for its state: {type(err).__name__}."
        ) from err
    finally:
        if device.state.status is None:
            device.state.status = previous


def _job_status(broker: OtaBroker, serial: str, job_id: str) -> str:
    device = broker.devices.get(serial)
    record = device.last_job_status if device is not None else None
    if record is None or record.get("job_id") != job_id:
        return ""
    return str(record.get("status", "")).upper()


def _raise_if_job_failed(broker: OtaBroker, serial: str, job_id: str) -> str:
    status = _job_status(broker, serial, job_id)
    if status in _FAILED_JOB_STATUSES:
        raise OtaSafetyAbortError("ota_job_failed", f"The robot reported the OTA job as {status}.")
    return status


async def _async_await_download(
    server: LocalOtaHttpsServer,
    broker: OtaBroker,
    serial: str,
    job_id: str,
    download_timeout_s: float,
    result_timeout_s: float,
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + download_timeout_s
    while not server.finished.is_set():
        _raise_if_job_failed(broker, serial, job_id)
        if loop.time() >= deadline:
            raise OtaSafetyAbortError(
                "download_timeout",
                "The robot did not download the firmware in time. Check that it can reach "
                "Home Assistant on the OTA port.",
            )
        with suppress(TimeoutError):
            async with asyncio.timeout(_POLL_S):
                await server.finished.wait()
    if server.blocked_reason is not None:
        raise OtaSafetyAbortError(
            "preflight_changed",
            f"The download was stopped because the robot changed: {server.blocked_reason}",
        )
    if not server.download_complete.is_set():
        raise OtaSafetyAbortError("ota_server_stopped", "The firmware server was shut down.")

    # A job failure (bad image, flash error) arrives after the download. A reboot
    # ends the session; a robot that says nothing is taken as rebooting.
    deadline = loop.time() + result_timeout_s
    while loop.time() < deadline:
        if _raise_if_job_failed(broker, serial, job_id) == "SUCCEEDED":
            return
        device = broker.devices.get(serial)
        if device is None or not device.connected:
            return
        await asyncio.sleep(_POLL_S)


async def async_run_stage1_ota(
    *,
    serial: str,
    broker: OtaBroker,
    image: bytes,
    expected_sha256: str,
    ssl_context: ssl.SSLContext,
    hostname: str,
    port: int = DEFAULT_OTA_HTTPS_PORT,
    serve: OtaServe = _serve_ota,
    checkpoint_store: CheckpointStore | None = None,
    state_timeout_s: float = 15.0,
    download_timeout_s: float = 180.0,
    result_timeout_s: float = 30.0,
) -> None:
    """Flash Stage 1 over the air; raises :class:`OtaSafetyAbortError` on anything unsafe.

    Starts the temporary server, gets fresh telemetry, re-checks every guard with no
    await before the job is published, keeps checking while the robot downloads and
    always shuts the server down and withdraws the job.
    """
    clean_serial = serial.strip().upper()
    if not _SHA256_RE.fullmatch(expected_sha256.strip().lower()):
        raise OtaSafetyAbortError("invalid_sha256", "A 64-digit SHA-256 of the image is required.")

    def gate() -> str | None:
        result = evaluate_device_preflight(clean_serial, broker.devices.get(clean_serial))
        # A dropped MQTT link alone does not make the globe move.
        reasons = [b["title"] for b in result.blockers if b["code"] != "not_connected"]
        return "; ".join(reasons) or None

    with _exclusive(_STAGE1_OTA_ACTIVE, clean_serial, "A flash of this robot is already running."):
        server = LocalOtaHttpsServer(image, ssl_context, expected_sha256=expected_sha256, port=port)
        server.url_for(hostname)  # reject a bad host name before anything starts
        server.gate = gate
        try:
            async with serve(server):
                await _async_fresh_state(broker, clean_serial, state_timeout_s)
                job_id = f"poobots-stage1-{secrets.token_hex(8)}"
                # No await between this check and the publish call.
                result = evaluate_device_preflight(clean_serial, broker.devices.get(clean_serial))
                if not result.allowed:
                    raise OtaSafetyAbortError(
                        "preflight_changed",
                        "; ".join(f"{b['title']}. {b['detail']}" for b in result.blockers),
                    )
                try:
                    try:
                        async with asyncio.timeout(state_timeout_s):
                            await broker.async_publish_ota_job(
                                clean_serial, job_id, server.url_for(hostname)
                            )
                    except (OSError, ValueError) as err:
                        raise OtaSafetyAbortError(
                            "robot_unreachable",
                            f"Could not send the OTA job to the robot: {type(err).__name__}.",
                        ) from err
                    await _async_await_download(
                        server,
                        broker,
                        clean_serial,
                        job_id,
                        download_timeout_s,
                        result_timeout_s,
                    )
                finally:
                    broker.clear_ota_job(clean_serial)
        except OSError as err:
            raise OtaSafetyAbortError(
                "server_start_failed",
                f"The firmware server on port {port} failed: {err.strerror or type(err).__name__}.",
            ) from err
    if checkpoint_store is not None:
        await checkpoint_store.async_update(clean_serial, stage1_flashed=True, last_error="")


# =============================================================================
# Stage 2 configuration
# =============================================================================


def _sanitize_esphome_name(name: str) -> str:
    # 23 characters keeps the package's "${name}-fallback" access point within 32.
    slug = _SLUG_INVALID_RE.sub("-", (name or "").strip().lower()).strip("-")
    return slug[:23].strip("-") or "poobot"


def _clean_friendly_name(name: str) -> str:
    """Printable, one line, no ``/`` or ``$``, at most 120 bytes (ESPHome's limit)."""
    printable = "".join(c if c.isprintable() and c not in "/$" else " " for c in name or "")
    clean = " ".join(printable.split())
    return clean.encode()[:120].decode(errors="ignore").strip() or "Poobot"


def _yaml_quote(value: str) -> str:
    """A YAML double-quoted scalar: JSON escapes plus every other non-printable character."""
    quoted = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else f"\\U{ord(c):08x}" for c in quoted)


def generate_stage2_yaml(
    name: str,
    friendly_name: str,
    enable_ble_proxy: bool = False,
) -> str:
    """Generate the ESPHome Device Builder YAML for Stage 2.

    The firmware itself lives in the public Poobots packages at this release's tag;
    the generated file only holds the names and ``!secret`` references.
    """
    files = ["esphome/stage2/poobot-base.yaml"]
    if enable_ble_proxy:
        files.append("esphome/stage2/poobot-ble-proxy.yaml")
    lines = [
        "# Poobots Stage 2 ESPHome configuration (Litter-Robot 4)",
        "# secrets.yaml needs: wifi_ssid, wifi_password, api_key, ota_password, ap_password.",
        "substitutions:",
        f"  name: {_yaml_quote(_sanitize_esphome_name(name))}",
        f"  friendly_name: {_yaml_quote(_clean_friendly_name(friendly_name))}",
        f"  poobots_version: {_yaml_quote(VERSION)}",
        "",
        "packages:",
        "  poobots:",
        f"    url: {REPO_URL}",
        f"    ref: v{VERSION}",
        "    files:",
        *(f"      - {path}" for path in files),
        "    refresh: 1d",
        "",
        "api:",
        "  encryption:",
        "    key: !secret api_key",
        "",
        "ota:",
        "  - platform: esphome",
        "    password: !secret ota_password",
        "",
        "wifi:",
        "  ssid: !secret wifi_ssid",
        "  password: !secret wifi_password",
        "  ap:",
        "    password: !secret ap_password",
    ]
    return "\n".join(lines) + "\n"
