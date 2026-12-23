"""Guided Home Assistant Bluetooth (Protocomm) provisioner for Litter-Robot 4.

Implements the Litter-Robot 4 BLE Protocomm wire protocol over GATT using pure
Python proto3 encoding/decoding and Home Assistant's native Bluetooth stack
(``homeassistant.components.bluetooth`` / ``bleak`` / ``bleak_retry_connector``).

Protocol reference and proven provisioning sequence attributed to
``SisyphusMD/whiskerless`` (MIT License). All Home Assistant and ``bleak``
imports are performed lazily so the protobuf wire codec, message builders,
parsers, and chunking helpers can be imported and unit-tested without Home
Assistant or Bluetooth libraries installed. Every failure of a scan or a
provisioning run is raised as :class:`LR4BleProvisionError` with a reason code.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from enum import IntEnum
import inspect
import ipaddress
import logging
import re
from typing import TYPE_CHECKING

from .const import (
    LR4_ACTIVITY_TOPIC_FMT,
    LR4_ADVERTISER_NAME,
    LR4_CERT_CHUNK_BYTES,
    LR4_CMD_TOPIC_FMT,
    LR4_PROV_SERVICE_UUID,
    LR4_SCAN_MAX_PAGE,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# --- Proto3 wire types -------------------------------------------------------
WIRE_VARINT = 0
WIRE_LEN = 2

# --- Protocomm GATT endpoint names (0x2901 User Description) -----------------
USER_DESC_UUID = "00002901-0000-1000-8000-00805f9b34fb"

EP_SESSION = "prov-session"
EP_PROV_CONFIG = "prov-config"
EP_PROV_SCAN = "prov-scan"
EP_PROTO_VER = "proto-ver"
EP_MQTT = "mqtt-config"
EP_WHISKER = "whisker-config"

# --- Provisioning timing constants -------------------------------------------
WIFI_POLL_INTERVAL_S = 1.5
WIFI_SETTLE_S = 1.0
WIFI_LEASE_WAIT_S = 12.0
SCAN_POLL_INTERVAL_S = 0.5
DEFAULT_SCAN_TIMEOUT_S = 30.0
DEFAULT_WIFI_TIMEOUT_S = 30.0
GATT_TIMEOUT_S = 20.0
DISCONNECT_TIMEOUT_S = 10.0
# Far more access points than one radio reports; bounds a corrupt count.
MAX_SCAN_RESULTS = 100

# Field numbers of the response arms that carry a ``prov-config`` status.
_RESP_SET_CONFIG = 13
_RESP_APPLY_CONFIG = 15

# Robot serials are "LR4", a letter, then digits; model codes carry a hyphen.
_SERIAL_RE = re.compile(r"LR4[A-Z0-9]{5,29}")

# RFC 1918 private LAN ranges valid for a robot DHCP lease.
_LAN_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

ProgressCallback = Callable[[str], Awaitable[None] | None]

# --- Machine-readable failure reasons & plain-English recovery advice --------
REASON_NOT_FOUND = "not_found"
REASON_CONNECT_FAILED = "connect_failed"
REASON_MISSING_ENDPOINTS = "missing_endpoints"
REASON_WIFI_AUTH_FAILED = "wifi_auth_failed"
REASON_WIFI_NOT_FOUND = "wifi_not_found"
REASON_WIFI_TIMEOUT = "wifi_timeout"
REASON_CERT_WRITE_FAILED = "cert_write_failed"
REASON_APPLY_FAILED = "apply_failed"
REASON_APPLY_UNCONFIRMED = "apply_unconfirmed"
REASON_CONNECTION_LOST = "connection_lost"
REASON_INVALID_INPUT = "invalid_input"
REASON_INVALID_SERIAL = "invalid_serial"
REASON_SCAN_FAILED = "wifi_scan_failed"
REASON_WIFI_CONFIG_REJECTED = "wifi_config_rejected"
REASON_WIFI_FAILED = "wifi_failed"

RECOVERY_ADVICE: dict[str, str] = {
    REASON_NOT_FOUND: (
        "Hold the Connect button on the Litter-Robot 4 for 3 seconds until the "
        "light bar flashes blue, and make sure a Home Assistant Bluetooth "
        "adapter or ESPHome Bluetooth proxy is in range."
    ),
    REASON_CONNECT_FAILED: (
        "Move an ESPHome Bluetooth proxy closer to the Litter-Robot 4, toggle "
        "pairing mode (hold Connect for 3 seconds), and try again."
    ),
    REASON_MISSING_ENDPOINTS: (
        "Confirm you selected a Litter-Robot 4 in Bluetooth pairing mode "
        "(flashing blue light bar). Other devices are blocked for safety."
    ),
    REASON_WIFI_AUTH_FAILED: (
        "Check your 2.4 GHz Wi-Fi password and try again. Your robot's MQTT "
        "broker settings were NOT modified."
    ),
    REASON_WIFI_NOT_FOUND: (
        "The Litter-Robot 4 only supports 2.4 GHz Wi-Fi networks. Verify the "
        "SSID is broadcast on 2.4 GHz and within range, then try again."
    ),
    REASON_WIFI_TIMEOUT: (
        "The robot did not finish joining Wi-Fi before the timeout. Verify "
        "2.4 GHz signal strength and DHCP availability, then retry."
    ),
    REASON_CERT_WRITE_FAILED: (
        "Bluetooth certificate staging failed before commit. Put the robot "
        "back into pairing mode and retry provisioning."
    ),
    REASON_APPLY_FAILED: (
        "The robot rejected committing the MQTT configuration. Verify the "
        "broker hostname and certificates, then retry."
    ),
    REASON_APPLY_UNCONFIRMED: (
        "The link dropped while the robot was saving the broker settings, so "
        "they may or may not be saved. Power-cycle the robot; if it does not "
        "connect, put it back into pairing mode and provision it again."
    ),
    REASON_CONNECTION_LOST: (
        "The Bluetooth link to the robot dropped. The broker settings were not "
        "committed. Move a Bluetooth proxy closer, put the robot back into "
        "pairing mode and retry."
    ),
    REASON_INVALID_INPUT: "Correct the value and try again. Nothing was sent to the robot.",
    REASON_INVALID_SERIAL: (
        "Enter the serial number from the QR label on the back of your "
        "Litter-Robot 4 (LR4 followed by a letter and digits), not the "
        "hyphenated model code."
    ),
    REASON_SCAN_FAILED: (
        "Put the robot back into pairing mode and scan again, or type the "
        "network name yourself."
    ),
    REASON_WIFI_CONFIG_REJECTED: (
        "Put the robot back into pairing mode and retry. Your robot's MQTT "
        "broker settings were NOT modified."
    ),
    REASON_WIFI_FAILED: (
        "Check the 2.4 GHz network settings and signal, then try again. Your "
        "robot's MQTT broker settings were NOT modified."
    ),
}


class LR4BleProvisionError(Exception):
    """Structured BLE provisioning failure with machine-readable reason."""

    def __init__(
        self,
        reason: str,
        message: str,
        advice: str | None = None,
    ) -> None:
        self.reason = reason
        self.message = message
        self.advice = advice if advice is not None else RECOVERY_ADVICE.get(reason, "")
        full = f"{message} {self.advice}".strip() if self.advice else message
        super().__init__(full)


# =============================================================================
# Pure-Python Proto3 Wire Codec
# =============================================================================


def encode_varint(value: int) -> bytes:
    """Encode a non-negative integer as an unsigned LEB128 varint."""
    if value < 0:
        raise ValueError(f"varint value must be non-negative, got {value}")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _tag(field_number: int, wire_type: int) -> bytes:
    return encode_varint((field_number << 3) | wire_type)


def field_varint(field_number: int, value: int) -> bytes:
    """Encode a proto3 varint field; omitted when 0 (proto3 default)."""
    if value == 0:
        return b""
    return _tag(field_number, WIRE_VARINT) + encode_varint(value)


def field_string(field_number: int, value: str) -> bytes:
    """Encode a proto3 UTF-8 string field; omitted when empty."""
    if not value:
        return b""
    encoded = value.encode("utf-8")
    return _tag(field_number, WIRE_LEN) + encode_varint(len(encoded)) + encoded


def field_message(field_number: int, data: bytes) -> bytes:
    """Encode a length-delimited sub-message (always emitted to select oneof)."""
    return _tag(field_number, WIRE_LEN) + encode_varint(len(data)) + data


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    end = len(data)
    while pos < end:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift >= 70:
            raise ValueError("varint exceeds 64-bit wire limit")
    raise ValueError("truncated varint in protobuf payload")


def iter_fields(data: bytes) -> Iterator[tuple[int, int, int | bytes]]:
    """Yield ``(field_number, wire_type, value)`` pairs from a proto3 buffer.

    Raises ValueError on truncated or malformed input: a cut-off response must
    never read as "no status field", which proto3 means as success.
    """
    pos = 0
    end = len(data)
    while pos < end:
        key, pos = _read_varint(data, pos)
        field_number = key >> 3
        wire_type = key & 0x07
        if field_number == 0:
            raise ValueError("protobuf field number 0")
        if wire_type == WIRE_VARINT:
            value, pos = _read_varint(data, pos)
            yield field_number, wire_type, value
            continue
        if wire_type == WIRE_LEN:
            length, pos = _read_varint(data, pos)
        elif wire_type in (1, 5):  # fixed64 / fixed32, unused by these endpoints
            length = 8 if wire_type == 1 else 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire_type}")
        if pos + length > end:
            raise ValueError("truncated protobuf field")
        if wire_type == WIRE_LEN:
            yield field_number, wire_type, data[pos : pos + length]
        pos += length


def read_fields(data: bytes) -> dict[int, list[int | bytes]]:
    """Decode a proto3 message into ``{field_number: [values...]}``."""
    fields: dict[int, list[int | bytes]] = {}
    for field_number, _wire_type, value in iter_fields(data):
        fields.setdefault(field_number, []).append(value)
    return fields


# =============================================================================
# LR4 Protocomm Enums, Models & Message Builders / Parsers
# =============================================================================


class CertificateType(IntEnum):
    """Certificate slots accepted by the LR4 ``mqtt-config`` endpoint."""

    CERT_AWS_ROOT_CERT = 1
    CERT_DEVICE_CERT = 2
    CERT_DEVICE_KEY = 3


class EndpointType(IntEnum):
    """MQTT endpoint slots accepted by the LR4 ``mqtt-config`` endpoint."""

    CLOUD_ENDPOINT = 1   # Subscribe (command topic)
    DEVICE_ENDPOINT = 2  # Publish (activity/state topic)
    HOST = 3             # Broker host / TLS SNI target


class WifiStationState(IntEnum):
    """ESP-IDF ``WifiStationState`` returned by ``prov-config`` GetStatus."""

    CONNECTED = 0
    CONNECTING = 1
    DISCONNECTED = 2
    CONNECTION_FAILED = 3


class WifiConnectFailedReason(IntEnum):
    """ESP-IDF ``WifiConnectFailedReason`` returned on Wi-Fi join failure."""

    AUTH_ERROR = 0
    NETWORK_NOT_FOUND = 1


@dataclass(frozen=True, slots=True)
class WifiNetwork:
    """One 2.4 GHz Wi-Fi access point observed by the robot's radio."""

    ssid: str
    channel: int
    rssi: int
    secured: bool

    @property
    def display(self) -> str:
        """SSID with non-printable control characters escaped for safe UI display."""
        return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in self.ssid)

    @property
    def bars(self) -> int:
        """Signal strength mapped to 1-4 bars."""
        for threshold, bars in ((-60, 4), (-70, 3), (-80, 2)):
            if self.rssi >= threshold:
                return bars
        return 1


@dataclass(frozen=True, slots=True)
class WifiStatus:
    """Decoded ``RespGetStatus`` payload from ``prov-config``."""

    state: WifiStationState
    fail_reason: WifiConnectFailedReason | None = None
    ip4: str | None = None


@dataclass(frozen=True, slots=True)
class CertChunkWrite:
    """One 100-byte ``CERT_WRITE`` protocomm frame and its byte range metadata."""

    cert_type: CertificateType
    offset: int
    size: int
    total_size: int
    chunk: str
    payload: bytes


@dataclass(frozen=True, slots=True)
class DiscoveredLR4:
    """A Litter-Robot 4 discovered via Home Assistant's Bluetooth manager."""

    address: str
    name: str
    rssi: int | None
    ble_device: BLEDevice | None = None
    source: str | None = None


@dataclass(slots=True)
class ProvisionResult:
    """Outcome summary returned by :func:`async_provision_lr4`."""

    success: bool
    serial: str
    device_mac: str | None = None
    wifi_ip: str | None = None
    steps: list[str] = field(default_factory=list)
    message: str = ""


# --- whisker-config builders -------------------------------------------------


def whisker_device_id_request() -> bytes:
    """Build ``DEVICE_ID_REQUEST`` (read-only preflight returning 6-byte MAC)."""
    return field_varint(1, 1) + field_message(10, b"")


def whisker_device_id_set(serial: str) -> bytes:
    """Build ``DEVICE_ID_SET`` to configure the MQTT client-id / serial."""
    inner = field_string(1, serial)
    return field_varint(1, 5) + field_message(14, inner)


def whisker_reboot() -> bytes:
    """Build ``DEVICE_REBOOT``."""
    return field_varint(1, 3) + field_message(12, b"")


# --- mqtt-config builders ----------------------------------------------------


def mqtt_cert_write(
    cert_type: CertificateType,
    chunk: str,
    total_size: int,
    offset: int,
    size: int,
) -> bytes:
    """Build one ``CERT_WRITE`` chunk frame (msg=0 is omitted per proto3)."""
    inner = (
        field_varint(1, int(cert_type))
        + field_string(2, chunk)
        + field_varint(3, total_size)
        + field_varint(4, offset)
        + field_varint(5, size)
    )
    return field_varint(1, 0) + field_message(10, inner)


def mqtt_endpoint_write(endpoint_type: EndpointType, value: str) -> bytes:
    """Build ``ENDPOINT_WRITE`` for broker host or command/activity topic."""
    inner = field_varint(1, int(endpoint_type)) + field_string(2, value)
    return field_varint(1, 2) + field_message(12, inner)


def mqtt_apply_config() -> bytes:
    """Build ``APPLY_CONFIG`` to commit staged endpoints and certificates."""
    return field_varint(1, 4) + field_message(14, b"")


# --- prov-config builders ----------------------------------------------------


def wifi_set_config(ssid: str, passphrase: str) -> bytes:
    """Build ESP-IDF ``WiFiConfigPayload`` ``SetConfig`` (msg=2)."""
    inner = field_string(1, ssid) + field_string(2, passphrase)
    return field_varint(1, 2) + field_message(12, inner)


def wifi_apply_config() -> bytes:
    """Build ESP-IDF ``WiFiConfigPayload`` ``ApplyConfig`` (msg=4)."""
    return field_varint(1, 4)


def wifi_get_status() -> bytes:
    """Build ESP-IDF ``WiFiConfigPayload`` ``CmdGetStatus`` (msg=0)."""
    return field_message(10, b"")


# --- prov-scan builders ------------------------------------------------------


def wifi_scan_start(
    *,
    blocking: bool = True,
    passive: bool = False,
    group_channels: int = 5,
    period_ms: int = 120,
) -> bytes:
    """Build ESP-IDF ``WiFiScanPayload`` ``CmdScanStart`` (msg=0)."""
    inner = (
        field_varint(1, int(blocking))
        + field_varint(2, int(passive))
        + field_varint(3, group_channels)
        + field_varint(4, period_ms)
    )
    return field_message(10, inner)


def wifi_scan_status() -> bytes:
    """Build ESP-IDF ``WiFiScanPayload`` ``CmdScanStatus`` (msg=2)."""
    return field_varint(1, 2) + field_message(12, b"")


def wifi_scan_result(start_index: int, count: int) -> bytes:
    """Build ESP-IDF ``WiFiScanPayload`` ``CmdScanResult`` (msg=4)."""
    inner = field_varint(1, start_index) + field_varint(2, count)
    return field_varint(1, 4) + field_message(14, inner)


# --- Chunking helper ---------------------------------------------------------


def chunk_pem_writes(
    cert_type: CertificateType,
    pem_text: str,
    chunk_size: int = LR4_CERT_CHUNK_BYTES,
) -> list[CertChunkWrite]:
    """Split a PEM credential into strict byte-bounded ``mqtt_cert_write`` frames.

    Defaults to ``LR4_CERT_CHUNK_BYTES`` (100 bytes), matching the official
    Whisker onboarding app's proven chunk size across all LR4 firmware builds.
    """
    if chunk_size <= 0:
        raise ValueError(f"chunk_size must be positive, got {chunk_size}")
    if not pem_text:
        return []

    raw = pem_text.encode("utf-8")
    total_size = len(raw)
    writes: list[CertChunkWrite] = []
    offset = 0
    char_idx = 0
    text_len = len(pem_text)

    while char_idx < text_len:
        end_idx = char_idx
        byte_len = 0
        while end_idx < text_len:
            ch_len = len(pem_text[end_idx].encode("utf-8"))
            if byte_len + ch_len > chunk_size and byte_len > 0:
                break
            byte_len += ch_len
            end_idx += 1
        piece = pem_text[char_idx:end_idx]
        piece_size = len(piece.encode("utf-8"))
        payload = mqtt_cert_write(
            cert_type,
            piece,
            total_size=total_size,
            offset=offset,
            size=piece_size,
        )
        writes.append(
            CertChunkWrite(
                cert_type=cert_type,
                offset=offset,
                size=piece_size,
                total_size=total_size,
                chunk=piece,
                payload=payload,
            )
        )
        offset += piece_size
        char_idx = end_idx

    return writes


# --- Response parsers --------------------------------------------------------


def _first_int(fields: dict[int, list[int | bytes]], number: int) -> int | None:
    values = fields.get(number)
    return values[0] if values and isinstance(values[0], int) else None


def _sub_message(data: bytes, number: int) -> dict[int, list[int | bytes]] | None:
    """Decode the length-delimited field ``number`` of ``data``, if present."""
    values = read_fields(data).get(number)
    if not values or not isinstance(values[0], bytes):
        return None
    return read_fields(values[0])


def parse_status(response: bytes, arm: int | None = None) -> int:
    """Return the protocomm ``status`` of a response; absent means 0 (OK).

    Reads the top-level status (field 2) and, when ``arm`` is given, the status
    (field 1) inside that response arm. Raises ValueError if unreadable.
    """
    fields = read_fields(response)
    status = fields.get(2)
    if status:
        if not isinstance(status[0], int):
            raise ValueError("protocomm status is not a number")
        if status[0] != 0:
            return status[0]
    if arm is None:
        return 0
    return _first_int(_sub_message(response, arm) or {}, 1) or 0


def parse_wifi_status(response: bytes) -> WifiStatus | None:
    """Decode a ``prov-config`` ``RespGetStatus`` (oneof arm 11)."""
    try:
        fields = _sub_message(response, 11)
        if fields is None:
            return None

        connected = fields.get(11)
        if connected and isinstance(connected[0], bytes):
            ip_values = read_fields(connected[0]).get(1)
            ip4 = None
            if ip_values and isinstance(ip_values[0], bytes):
                ip4 = ip_values[0].decode("utf-8", "replace") or None
            return WifiStatus(WifiStationState.CONNECTED, ip4=ip4)
    except ValueError:
        return None

    fail = _first_int(fields, 10)
    if fail is not None:
        try:
            reason: WifiConnectFailedReason | None = WifiConnectFailedReason(fail)
        except ValueError:
            reason = None
        return WifiStatus(WifiStationState.CONNECTION_FAILED, fail_reason=reason)

    sta = _first_int(fields, 2)
    if sta in (1, 2, 3):
        return WifiStatus(WifiStationState(sta))
    return None


def parse_wifi_scan_status(response: bytes) -> tuple[bool, int] | None:
    """Decode ``RespScanStatus`` (arm 13) into ``(scan_finished, result_count)``."""
    try:
        fields = _sub_message(response, 13)
    except ValueError:
        return None
    if fields is None:
        return None
    return bool(_first_int(fields, 1)), _first_int(fields, 2) or 0


def parse_wifi_scan_results(response: bytes) -> list[WifiNetwork]:
    """Decode one ``RespScanResult`` page (arm 15) into :class:`WifiNetwork` entries."""
    try:
        arm = _sub_message(response, 15)
        entries = [
            read_fields(entry)
            for entry in (arm or {}).get(1, [])
            if isinstance(entry, bytes)
        ]
    except ValueError:
        return []
    found: list[WifiNetwork] = []
    for fields in entries:
        raw_ssid = fields.get(1)
        if not raw_ssid or not isinstance(raw_ssid[0], bytes):
            continue
        try:
            ssid = raw_ssid[0].decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not ssid:
            continue
        rssi = _first_int(fields, 3) or 0
        if rssi >= 1 << 63:
            rssi -= 1 << 64
        found.append(
            WifiNetwork(
                ssid=ssid,
                channel=_first_int(fields, 2) or 0,
                rssi=rssi,
                secured=bool(_first_int(fields, 5)),
            )
        )
    return found


def parse_device_mac(response: bytes) -> str | None:
    """Extract and format the 6-byte device MAC from ``DEVICE_ID_RESPONSE``."""
    try:
        inner = (_sub_message(response, 11) or {}).get(1)
    except ValueError:
        return None
    if not inner or not isinstance(inner[0], bytes):
        return None
    raw = inner[0]
    if len(raw) == 6:
        return raw.hex(":")
    text = raw.decode("utf-8", "replace").strip("\x00").strip()
    return text or None


# =============================================================================
# Validation & Formatting Helpers
# =============================================================================


def normalize_lr4_serial(value: str) -> str:
    """Validate and normalize a Litter-Robot 4 serial number.

    The serial is not repeated in the error text, which ends up in logs.
    """
    serial = value.strip().upper()
    if not _SERIAL_RE.fullmatch(serial) or sum(c.isdigit() for c in serial) < 4:
        raise LR4BleProvisionError(
            REASON_INVALID_SERIAL,
            "That is not a Litter-Robot 4 serial number.",
        )
    return serial


def _lan_address(reported: str | None) -> str | None:
    """Return ``reported`` if it is a valid RFC 1918 LAN IPv4 lease, else None."""
    if not reported:
        return None
    try:
        addr = ipaddress.IPv4Address(reported)
    except ValueError:
        return None
    if any(addr in network for network in _LAN_NETWORKS):
        return reported
    return None


async def _emit_progress(progress_cb: ProgressCallback | None, message: str) -> None:
    if progress_cb is None:
        return
    outcome = progress_cb(message)
    if inspect.isawaitable(outcome):
        await outcome


# =============================================================================
# Home Assistant Bluetooth Discovery & GATT Protocomm Transport
# =============================================================================


async def async_discover_lr4(hass: HomeAssistant) -> list[DiscoveredLR4]:
    """Discover connectable Litter-Robot 4 units via Home Assistant Bluetooth."""
    try:
        from homeassistant.components import bluetooth
    except ImportError as exc:
        raise LR4BleProvisionError(
            REASON_NOT_FOUND,
            "Home Assistant Bluetooth component is unavailable.",
        ) from exc

    target_uuid = LR4_PROV_SERVICE_UUID.lower()
    by_address: dict[str, DiscoveredLR4] = {}

    for info in bluetooth.async_discovered_service_info(hass, connectable=True):
        name = (info.name or "").strip()
        local_name = (info.advertisement.local_name or "").strip()
        if (
            target_uuid not in (u.lower() for u in info.service_uuids)
            and LR4_ADVERTISER_NAME not in (name, local_name)
        ):
            continue

        address = info.address.upper()
        candidate = DiscoveredLR4(
            address=address,
            name=local_name or name or LR4_ADVERTISER_NAME,
            rssi=info.rssi,
            ble_device=info.device,
            source=info.source,
        )
        existing = by_address.get(address)
        if existing is None or (
            info.rssi is not None
            and (existing.rssi is None or info.rssi > existing.rssi)
        ):
            by_address[address] = candidate

    return sorted(
        by_address.values(),
        key=lambda item: item.rssi if item.rssi is not None else -999,
        reverse=True,
    )


def _link_errors() -> tuple[type[Exception], ...]:
    """Exceptions Bleak backends raise when a GATT operation or the link fails."""
    from bleak.exc import BleakError

    return (BleakError, TimeoutError, OSError, EOFError)


class _ProtocommGattClient:
    """Thin Protocomm write-then-read client over a connected ``BleakClient``."""

    def __init__(self, client: BleakClient) -> None:
        self._client = client
        self.endpoints: dict[str, BleakGATTCharacteristic] = {}

    @property
    def is_connected(self) -> bool:
        return self._client.is_connected

    def assert_lr4_service(self) -> None:
        """Verify the LR4 Protocomm GATT service UUID is present before any write."""
        target = LR4_PROV_SERVICE_UUID.lower()
        uuids = {service.uuid.lower() for service in self._client.services}
        if target not in uuids:
            raise LR4BleProvisionError(
                REASON_MISSING_ENDPOINTS,
                f"Connected device does not advertise the LR4 provisioning service ({LR4_PROV_SERVICE_UUID}).",
            )

    async def discover_endpoints(self) -> None:
        """Resolve Protocomm endpoint names via GATT ``0x2901`` User Description."""
        found: dict[str, BleakGATTCharacteristic] = {}
        for service in self._client.services:
            for char in service.characteristics:
                desc = next(
                    (d for d in char.descriptors if d.uuid.lower() == USER_DESC_UUID),
                    None,
                )
                if desc is None:
                    continue
                try:
                    async with asyncio.timeout(GATT_TIMEOUT_S):
                        raw = await self._client.read_gatt_descriptor(desc.handle)
                except _link_errors() as exc:
                    if not self.is_connected:
                        raise
                    _LOGGER.debug(
                        "Skipping unreadable 0x2901 descriptor on %s: %s", char.uuid, exc
                    )
                    continue
                name = bytes(raw).split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
                if name:
                    found[name] = char
        self.endpoints = found

    async def request(self, endpoint: str, payload: bytes) -> bytes:
        """Write a request frame and read back the response on the same characteristic.

        Payloads are never logged: they carry Wi-Fi names, passwords, keys and serials.
        """
        char = self.endpoints.get(endpoint)
        if char is None:
            raise LR4BleProvisionError(
                REASON_MISSING_ENDPOINTS,
                f"Required Protocomm endpoint {endpoint!r} was not found on the robot.",
            )
        _LOGGER.debug("BLE -> %s (%d B)", endpoint, len(payload))
        async with asyncio.timeout(GATT_TIMEOUT_S):
            await self._client.write_gatt_char(char, payload, response=True)
            response = bytes(await self._client.read_gatt_char(char))
        _LOGGER.debug("BLE <- %s (%d B)", endpoint, len(response))
        return response


async def _async_connect_ble(ble_device: BLEDevice | None) -> BleakClient:
    """Connect to a ``BLEDevice`` via ``bleak_retry_connector``."""
    if ble_device is None:
        raise LR4BleProvisionError(
            REASON_NOT_FOUND,
            "No Bluetooth device handle was provided for the Litter-Robot 4.",
        )

    from bleak import BleakClient
    from bleak_retry_connector import establish_connection

    device_name = ble_device.name or LR4_ADVERTISER_NAME
    try:
        return await establish_connection(
            BleakClient,
            ble_device,
            device_name,
            max_attempts=3,
        )
    except _link_errors() as exc:
        raise LR4BleProvisionError(
            REASON_CONNECT_FAILED,
            f"Could not establish Bluetooth connection to {device_name}: {exc}",
        ) from exc


_DISCONNECTS: set[asyncio.Task[None]] = set()


async def _async_close(client: BleakClient) -> None:
    try:
        async with asyncio.timeout(DISCONNECT_TIMEOUT_S):
            await client.disconnect()
    except _link_errors() as exc:
        _LOGGER.debug("Ignoring BLE disconnect error: %s", exc)


async def _async_disconnect_ble(client: BleakClient) -> None:
    """Release the adapter or proxy slot, even while the caller is being cancelled.

    Called even when the client says it is not connected: backends free their
    connection slot in ``disconnect``.
    """
    task = asyncio.create_task(_async_close(client))
    _DISCONNECTS.add(task)
    task.add_done_callback(_DISCONNECTS.discard)
    await asyncio.shield(task)


@asynccontextmanager
async def _async_lr4_session(
    ble_device: BLEDevice | None,
) -> AsyncIterator[_ProtocommGattClient]:
    """Connect to a verified LR4 and always disconnect afterwards."""
    client = await _async_connect_ble(ble_device)
    try:
        transport = _ProtocommGattClient(client)
        transport.assert_lr4_service()
        await transport.discover_endpoints()
        yield transport
    finally:
        await _async_disconnect_ble(client)


# =============================================================================
# High-Level Robot Wi-Fi Scan & Guided Provisioning Flows
# =============================================================================


async def _async_scan(transport: _ProtocommGattClient) -> list[WifiNetwork]:
    started = await transport.request(EP_PROV_SCAN, wifi_scan_start())
    if parse_status(started) != 0:
        raise LR4BleProvisionError(
            REASON_SCAN_FAILED, "The Litter-Robot 4 refused to start a Wi-Fi scan."
        )
    while True:
        status = parse_wifi_scan_status(
            await transport.request(EP_PROV_SCAN, wifi_scan_status())
        )
        if status and status[0]:
            break
        await asyncio.sleep(SCAN_POLL_INTERVAL_S)

    count = min(status[1], MAX_SCAN_RESULTS)
    best_by_ssid: dict[str, WifiNetwork] = {}
    for start in range(0, count, LR4_SCAN_MAX_PAGE):
        page_size = min(LR4_SCAN_MAX_PAGE, count - start)
        page_raw = await transport.request(
            EP_PROV_SCAN,
            wifi_scan_result(start, page_size),
        )
        for net in parse_wifi_scan_results(page_raw):
            existing = best_by_ssid.get(net.ssid)
            if existing is None or net.rssi > existing.rssi:
                best_by_ssid[net.ssid] = net

    return sorted(best_by_ssid.values(), key=lambda net: net.rssi, reverse=True)


async def async_scan_robot_wifi(
    ble_device: BLEDevice | None,
    *,
    timeout: float = DEFAULT_SCAN_TIMEOUT_S,  # noqa: ASYNC109 - public API
) -> list[WifiNetwork]:
    """Ask the Litter-Robot 4 to scan visible 2.4 GHz Wi-Fi networks.

    Page reads are strictly clamped to ``min(LR4_SCAN_MAX_PAGE, remaining)`` so
    the stock LR4 firmware never drops the BLE connection on a short final page.
    """
    try:
        async with _async_lr4_session(ble_device) as transport:
            if EP_PROV_SCAN not in transport.endpoints:
                raise LR4BleProvisionError(
                    REASON_MISSING_ENDPOINTS,
                    "Robot did not expose the 'prov-scan' Wi-Fi scan endpoint.",
                )
            try:
                async with asyncio.timeout(timeout):
                    return await _async_scan(transport)
            except TimeoutError as exc:
                raise LR4BleProvisionError(
                    REASON_SCAN_FAILED,
                    "The Litter-Robot 4 did not complete its Wi-Fi scan in time.",
                ) from exc
            except ValueError as exc:
                raise LR4BleProvisionError(
                    REASON_SCAN_FAILED,
                    "The Litter-Robot 4 sent an unreadable Wi-Fi scan response.",
                ) from exc
    except _link_errors() as exc:
        raise LR4BleProvisionError(
            REASON_CONNECTION_LOST,
            f"Bluetooth failed during the Wi-Fi scan: {exc!r}",
        ) from exc


async def _async_join_wifi(
    transport: _ProtocommGattClient, ssid: str, password: str
) -> None:
    """Hand the robot its Wi-Fi credentials and make sure it accepted them."""
    for payload, arm, label in (
        (wifi_set_config(ssid, password), _RESP_SET_CONFIG, "credentials"),
        (wifi_apply_config(), _RESP_APPLY_CONFIG, "connect request"),
    ):
        response = await transport.request(EP_PROV_CONFIG, payload)
        try:
            status = parse_status(response, arm)
        except ValueError as exc:
            raise LR4BleProvisionError(
                REASON_WIFI_CONFIG_REJECTED,
                f"The robot's answer to the Wi-Fi {label} was unreadable.",
            ) from exc
        if status != 0:
            raise LR4BleProvisionError(
                REASON_WIFI_CONFIG_REJECTED,
                f"The robot rejected the Wi-Fi {label} with status {status}.",
            )


async def _async_verify_wifi_join(
    transport: _ProtocommGattClient,
    wait_s: float,
    progress_cb: ProgressCallback | None,
) -> str | None:
    """Poll ``prov-config`` GetStatus until CONNECTED or explicit join failure."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_s
    last_status: WifiStatus | None = None
    associated_at: float | None = None

    while loop.time() < deadline:
        await asyncio.sleep(WIFI_POLL_INTERVAL_S)
        try:
            raw = await transport.request(EP_PROV_CONFIG, wifi_get_status())
        except _link_errors() as exc:
            if not transport.is_connected:
                raise
            _LOGGER.debug("Transient Wi-Fi GetStatus read error: %s", exc)
            continue

        status = parse_wifi_status(raw)
        if status is None:
            continue
        last_status = status

        if status.state is WifiStationState.CONNECTION_FAILED:
            if status.fail_reason is WifiConnectFailedReason.AUTH_ERROR:
                raise LR4BleProvisionError(
                    REASON_WIFI_AUTH_FAILED,
                    "Wi-Fi authentication failed for the configured 2.4 GHz network.",
                )
            if status.fail_reason is WifiConnectFailedReason.NETWORK_NOT_FOUND:
                raise LR4BleProvisionError(
                    REASON_WIFI_NOT_FOUND,
                    "The configured 2.4 GHz network was not found by the robot.",
                )
            raise LR4BleProvisionError(
                REASON_WIFI_FAILED,
                "Wi-Fi connection failed for the configured 2.4 GHz network.",
            )

        if status.state is WifiStationState.CONNECTED:
            leased_ip = _lan_address(status.ip4)
            if leased_ip is None:
                if associated_at is None:
                    associated_at = loop.time()
                if loop.time() - associated_at < WIFI_LEASE_WAIT_S and loop.time() < deadline:
                    continue
            await _emit_progress(
                progress_cb,
                f"Wi-Fi connected ({leased_ip})" if leased_ip else "Wi-Fi connected",
            )
            await asyncio.sleep(WIFI_SETTLE_S)
            return leased_ip

    if last_status is not None and last_status.state is WifiStationState.CONNECTED:
        await _emit_progress(progress_cb, "Wi-Fi connected")
        await asyncio.sleep(WIFI_SETTLE_S)
        return _lan_address(last_status.ip4)

    raise LR4BleProvisionError(
        REASON_WIFI_TIMEOUT,
        f"Timed out after {wait_s:.0f}s waiting for the robot to join the configured 2.4 GHz network.",
    )


async def _async_mqtt_write(
    transport: _ProtocommGattClient,
    payload: bytes,
    reason: str,
    label: str,
    *,
    unreadable_reason: str | None = None,
) -> None:
    response = await transport.request(EP_MQTT, payload)
    try:
        status = parse_status(response)
    except ValueError as exc:
        raise LR4BleProvisionError(
            unreadable_reason or reason,
            f"Robot sent an unreadable answer to {label}.",
        ) from exc
    if status != 0:
        raise LR4BleProvisionError(
            reason,
            f"Robot rejected {label} with Protocomm status {status}.",
        )


async def _async_write_pem(
    transport: _ProtocommGattClient,
    cert_type: CertificateType,
    pem_text: str,
    label: str,
) -> int:
    chunks = chunk_pem_writes(cert_type, pem_text, chunk_size=LR4_CERT_CHUNK_BYTES)
    for chunk in chunks:
        await _async_mqtt_write(
            transport,
            chunk.payload,
            REASON_CERT_WRITE_FAILED,
            f"{label} chunk at offset {chunk.offset}",
        )
    return chunks[0].total_size


def _check_inputs(
    ssid: str,
    password: str,
    host: str,
    ca_cert_pem: str,
    client_cert_pem: str | None,
    client_key_pem: str | None,
) -> None:
    """Reject unusable values before anything is sent to the robot."""
    problem = None
    # Spaces are legal in an SSID, so only an all-blank name counts as missing.
    if not ssid.strip():
        problem = "A Wi-Fi network name is required."
    elif len(ssid.encode("utf-8")) > 32:
        problem = "A Wi-Fi network name is at most 32 bytes."
    elif len(password.encode("utf-8")) > 64:
        problem = "A Wi-Fi password is at most 64 bytes."
    elif not host:
        problem = "A broker hostname is required."
    elif "BEGIN CERTIFICATE" not in ca_cert_pem:
        problem = "The CA certificate is not a PEM certificate."
    elif bool(client_cert_pem) != bool(client_key_pem):
        problem = "Client certificate and client private key must both be provided together."
    elif client_cert_pem and "BEGIN CERTIFICATE" not in client_cert_pem:
        problem = "The client certificate is not a PEM certificate."
    elif client_key_pem and "PRIVATE KEY" not in client_key_pem:
        problem = "The client key is not a PEM private key."
    if problem:
        raise LR4BleProvisionError(REASON_INVALID_INPUT, problem)


async def async_provision_lr4(
    ble_device: BLEDevice | None,
    serial: str,
    wifi_ssid: str,
    wifi_password: str,
    broker_host: str,
    ca_cert_pem: str,
    client_cert_pem: str | None = None,
    client_key_pem: str | None = None,
    progress_cb: ProgressCallback | None = None,
    *,
    wifi_timeout: float = DEFAULT_WIFI_TIMEOUT_S,
    reboot: bool = True,
) -> ProvisionResult:
    """Provision a Litter-Robot 4 onto Wi-Fi and the local Poobots TLS MQTT hub.

    Executes the proven Whisker/LR4 onboarding order:
    1. Resolve ``whisker-config``, ``prov-config``, and ``mqtt-config`` via GATT ``0x2901``.
    2. Read 6-byte device MAC (``whisker_device_id_request``).
    3. Write ``whisker_device_id_set(serial)``.
    4. Write ``wifi_set_config`` + ``wifi_apply_config`` and poll ``wifi_get_status``.
    5. Write ``HOST``, ``CLOUD_ENDPOINT``, and ``DEVICE_ENDPOINT`` MQTT endpoints.
    6. Write ``CERT_AWS_ROOT_CERT`` (and optional client cert/key) in 100-byte chunks.
    7. Commit with ``mqtt_apply_config()``.
    8. Trigger ``whisker_reboot()``.
    """
    normalized_serial = normalize_lr4_serial(serial)
    clean_host = broker_host.strip()
    _check_inputs(
        wifi_ssid,
        wifi_password,
        clean_host,
        ca_cert_pem,
        client_cert_pem,
        client_key_pem,
    )

    result = ProvisionResult(success=False, serial=normalized_serial)
    committing = False

    async def _step(msg: str) -> None:
        result.steps.append(msg)
        _LOGGER.debug("LR4 BLE provision: %s", msg)
        await _emit_progress(progress_cb, msg)

    try:
        async with _async_lr4_session(ble_device) as transport:
            # 1. Endpoints were resolved from their 0x2901 User Descriptions.
            missing = [
                ep
                for ep in (EP_WHISKER, EP_PROV_CONFIG, EP_MQTT)
                if ep not in transport.endpoints
            ]
            if missing:
                raise LR4BleProvisionError(
                    REASON_MISSING_ENDPOINTS,
                    f"Missing required LR4 Protocomm endpoints: {', '.join(missing)}.",
                )
            await _step(
                f"Resolved BLE endpoints: {', '.join(sorted(transport.endpoints))}"
            )

            # 2. Read 6-byte device MAC.
            mac_resp = await transport.request(
                EP_WHISKER, whisker_device_id_request()
            )
            result.device_mac = parse_device_mac(mac_resp)
            await _step(f"Verified robot MAC: {result.device_mac or 'unknown'}")

            # 3. Set device serial (MQTT client-id) before Wi-Fi finalize.
            set_id_resp = await transport.request(
                EP_WHISKER,
                whisker_device_id_set(normalized_serial),
            )
            try:
                set_id_status: int | str = parse_status(set_id_resp)
            except ValueError:
                set_id_status = "unreadable"
            if set_id_status != 0:
                _LOGGER.warning(
                    "DEVICE_ID_SET returned non-zero status=%s", set_id_status
                )
            await _step(f"Configured device serial {normalized_serial}")

            # 4. Configure Wi-Fi and verify STA join before touching MQTT config.
            await _async_join_wifi(transport, wifi_ssid, wifi_password)
            await _step("Connecting robot to 2.4 GHz Wi-Fi...")
            result.wifi_ip = await _async_verify_wifi_join(
                transport,
                wait_s=wifi_timeout,
                progress_cb=progress_cb,
            )

            # 5. Stage MQTT host and command/activity endpoints.
            cloud_topic = LR4_CMD_TOPIC_FMT.format(serial=normalized_serial)
            device_topic = LR4_ACTIVITY_TOPIC_FMT.format(serial=normalized_serial)
            for endpoint_type, value, label in (
                (EndpointType.HOST, clean_host, "ENDPOINT_HOST"),
                (EndpointType.CLOUD_ENDPOINT, cloud_topic, "ENDPOINT_CLOUD"),
                (EndpointType.DEVICE_ENDPOINT, device_topic, "ENDPOINT_DEVICE"),
            ):
                await _async_mqtt_write(
                    transport,
                    mqtt_endpoint_write(endpoint_type, value),
                    REASON_APPLY_FAILED,
                    label,
                )
            await _step(f"Staged MQTT broker host {clean_host}")

            # 6. Write CA root cert (and optional client cert + key) in 100-byte chunks.
            ca_bytes = await _async_write_pem(
                transport,
                CertificateType.CERT_AWS_ROOT_CERT,
                ca_cert_pem,
                "CERT_AWS_ROOT_CERT",
            )
            await _step(f"Staged root CA certificate ({ca_bytes} bytes)")

            if client_cert_pem and client_key_pem:
                cert_bytes = await _async_write_pem(
                    transport,
                    CertificateType.CERT_DEVICE_CERT,
                    client_cert_pem,
                    "CERT_DEVICE_CERT",
                )
                await _step(f"Staged device certificate ({cert_bytes} bytes)")

                key_bytes = await _async_write_pem(
                    transport,
                    CertificateType.CERT_DEVICE_KEY,
                    client_key_pem,
                    "CERT_DEVICE_KEY",
                )
                await _step(f"Staged device private key ({key_bytes} bytes)")

            # 7. Commit MQTT configuration to NVS.
            committing = True
            await _async_mqtt_write(
                transport,
                mqtt_apply_config(),
                REASON_APPLY_FAILED,
                "APPLY_CONFIG",
                unreadable_reason=REASON_APPLY_UNCONFIRMED,
            )
            await _step("Committed MQTT configuration to robot NVS")

            # 8. Reboot robot so it connects to the local Poobots TLS broker.
            if reboot:
                try:
                    await transport.request(EP_WHISKER, whisker_reboot())
                except _link_errors() as exc:
                    _LOGGER.debug("Expected BLE link drop during reboot: %s", exc)
                await _step("Rebooting robot to connect to local MQTT hub")
    except _link_errors() as exc:
        reason = REASON_APPLY_UNCONFIRMED if committing else REASON_CONNECTION_LOST
        raise LR4BleProvisionError(
            reason, f"Bluetooth failed during provisioning: {exc!r}"
        ) from exc

    result.success = True
    result.message = (
        f"Provisioned {normalized_serial}; waiting for local MQTT connection to {clean_host}."
    )
    return result
