"""Pure-Python MQTT 3.1.1 wire codec and Litter-Robot 4 payload/register protocol.

Zero external dependencies. Provides:
- Complete MQTT 3.1.1 packet reader/parsers/builders (CONNECT, CONNACK, PUBLISH QoS 0/1,
  PUBACK, PUBREC, PUBREL, PUBCOMP, SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK,
  PINGREQ, PINGRESP, DISCONNECT).
- Strict command safety guard (`UnsafeOpcodeError`) refusing blocked write/macro opcodes
  (`0xA3`, `0xA4`, `0xAC`, `0xAD`) and malformed hex command frames.
- `RobotState` dataclass and decoders (`apply_lr4_state_payload`, `apply_lr4_activity_payload`)
  for both named JSON fields (`ESP 1.4.4` `/state` & `/activity`) and `0xRRVVVV` register echoes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import re
import struct
import time
from typing import Any

from .const import (
    REG_CLEAN_CYCLE_WAIT,
    REG_CONTROL_LOCK,
    REG_HOPPER_ENABLE,
    REG_NIGHT_LIGHT_BRIGHTNESS,
    REG_NIGHT_LIGHT_MODE,
    REG_PANEL_BRIGHTNESS,
    REG_SLEEP_MODE,
    UNSAFE_WRITE_OPCODES,
)

# MQTT 3.1.1 packet types (upper nibble of byte 0)
MQTT_CONNECT = 1
MQTT_CONNACK = 2
MQTT_PUBLISH = 3
MQTT_PUBACK = 4
MQTT_PUBREC = 5
MQTT_PUBREL = 6
MQTT_PUBCOMP = 7
MQTT_SUBSCRIBE = 8
MQTT_SUBACK = 9
MQTT_UNSUBSCRIBE = 10
MQTT_UNSUBACK = 11
MQTT_PINGREQ = 12
MQTT_PINGRESP = 13
MQTT_DISCONNECT = 14

MAX_MQTT_PACKET_SIZE = 65536

# LR4 register read/write & echo regexes
_CMD_HEX_RE = re.compile(r"^0[xX]([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{4})$")
_ECHO_6_RE = re.compile(r"^0[xX]([0-9A-Fa-f]{2})([0-9A-Fa-f]{4})$")

# Direct status/sensor registers observed in LR4 `0xRRVVVV` echoes
_REG_MOTOR_FAULT = 0x35
_REG_CAT_DETECT = 0x37
_REG_BONNET_REMOVED = 0x3A
_REG_DFI_LEVEL_PERCENT = 0x43
_REG_DFI_FULL = 0x44
_REG_LASER_DIRTY = 0x4C
_REG_WEIGHT_DECILBS = 0x57

_NIGHT_LIGHT_CODE_MAP: dict[int, str] = {
    0: "off",
    1: "on",
    2: "auto",
}

_PANEL_BRIGHTNESS_WORDS: dict[str, int] = {
    "off": 0,
    "low": 25,
    "dim": 25,
    "medium": 50,
    "med": 50,
    "high": 100,
    "bright": 100,
}


class UnsafeOpcodeError(ValueError):
    """Raised when asked to build or transmit a blocked or malformed LR4 command."""


# ---------------------------------------------------------------------------
# MQTT 3.1.1 wire codec
# ---------------------------------------------------------------------------


def _encode_remaining_length(length: int) -> bytes:
    if length < 0:
        raise ValueError("MQTT remaining length cannot be negative")
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


def _encode_mqtt_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > 0xFFFF:
        raise ValueError("MQTT string exceeds 65535 bytes")
    return struct.pack("!H", len(raw)) + raw


def parse_mqtt_string(buf: bytes, offset: int) -> tuple[str, int]:
    """Decode a length-prefixed UTF-8 MQTT string starting at offset."""
    if offset + 2 > len(buf):
        raise ValueError("Truncated MQTT string length")
    str_len = struct.unpack_from("!H", buf, offset)[0]
    offset += 2
    if offset + str_len > len(buf):
        raise ValueError("Truncated MQTT string payload")
    return buf[offset : offset + str_len].decode("utf-8", errors="replace"), offset + str_len


async def read_mqtt_packet(
    reader: asyncio.StreamReader, *, timeout_s: float = 180.0
) -> tuple[int, int, bytes] | None:
    """Read one MQTT 3.1.1 packet; returns `(pkt_type, flags, body)` or `None` on EOF."""
    try:
        first = await asyncio.wait_for(reader.readexactly(1), timeout=timeout_s)
    except asyncio.IncompleteReadError:
        return None

    b0 = first[0]
    pkt_type = (b0 >> 4) & 0x0F
    flags = b0 & 0x0F

    multiplier = 1
    remaining = 0
    for _ in range(4):
        raw_b = await asyncio.wait_for(reader.readexactly(1), timeout=15.0)
        encoded = raw_b[0]
        remaining += (encoded & 0x7F) * multiplier
        if (encoded & 0x80) == 0:
            break
        multiplier *= 128
    else:
        raise ValueError("Malformed MQTT remaining length")

    if remaining > MAX_MQTT_PACKET_SIZE:
        raise ValueError(
            f"MQTT packet exceeds limit ({remaining} > {MAX_MQTT_PACKET_SIZE})"
        )

    body = (
        await asyncio.wait_for(reader.readexactly(remaining), timeout=15.0)
        if remaining > 0
        else b""
    )
    return pkt_type, flags, body


def parse_mqtt_connect(body: bytes) -> dict[str, Any]:
    """Parse an MQTT 3.1 / 3.1.1 CONNECT packet body."""
    proto_name, off = parse_mqtt_string(body, 0)
    if off + 4 > len(body):
        raise ValueError("Truncated MQTT CONNECT header")
    proto_level = body[off]
    connect_flags = body[off + 1]
    keepalive = struct.unpack_from("!H", body, off + 2)[0]
    off += 4
    client_id, off = parse_mqtt_string(body, off)
    return {
        "protocol_name": proto_name,
        "protocol_level": proto_level,
        "connect_flags": connect_flags,
        "clean_session": bool(connect_flags & 0x02),
        "keepalive": keepalive,
        "client_id": client_id,
    }


def parse_mqtt_publish(flags: int, body: bytes) -> tuple[str, int, int | None, bytes]:
    """Parse an MQTT PUBLISH packet -> `(topic, qos, packet_id, payload)`."""
    qos = (flags >> 1) & 0x03
    topic, off = parse_mqtt_string(body, 0)
    packet_id: int | None = None
    if qos > 0:
        if off + 2 > len(body):
            raise ValueError("Truncated PUBLISH packet_id")
        packet_id = struct.unpack_from("!H", body, off)[0]
        off += 2
    return topic, qos, packet_id, body[off:]


def parse_mqtt_puback(body: bytes) -> int:
    """Parse an MQTT PUBACK packet body -> `packet_id`."""
    if len(body) < 2:
        raise ValueError("Truncated PUBACK packet")
    return int(struct.unpack_from("!H", body, 0)[0])


def parse_mqtt_subscribe(body: bytes) -> tuple[int, list[tuple[str, int]]]:
    """Parse an MQTT SUBSCRIBE packet body -> `(packet_id, [(topic, qos), ...])`."""
    if len(body) < 2:
        raise ValueError("Truncated SUBSCRIBE packet")
    packet_id = struct.unpack_from("!H", body, 0)[0]
    off = 2
    topics: list[tuple[str, int]] = []
    while off < len(body):
        topic, off = parse_mqtt_string(body, off)
        if off >= len(body):
            raise ValueError("Truncated SUBSCRIBE QoS byte")
        qos = body[off] & 0x03
        off += 1
        topics.append((topic, qos))
    return packet_id, topics


def parse_mqtt_unsubscribe(body: bytes) -> tuple[int, list[str]]:
    """Parse an MQTT UNSUBSCRIBE packet body -> `(packet_id, [topic, ...])`."""
    if len(body) < 2:
        raise ValueError("Truncated UNSUBSCRIBE packet")
    packet_id = struct.unpack_from("!H", body, 0)[0]
    off = 2
    topics: list[str] = []
    while off < len(body):
        topic, off = parse_mqtt_string(body, off)
        topics.append(topic)
    return packet_id, topics


def build_mqtt_connect(
    client_id: str,
    *,
    keepalive: int = 60,
    clean_session: bool = True,
) -> bytes:
    """Build an MQTT 3.1.1 CONNECT packet."""
    flags = 0x02 if clean_session else 0x00
    body = (
        _encode_mqtt_string("MQTT")
        + bytes([4, flags])
        + struct.pack("!H", keepalive & 0xFFFF)
        + _encode_mqtt_string(client_id)
    )
    return bytes([MQTT_CONNECT << 4]) + _encode_remaining_length(len(body)) + body


def build_mqtt_connack(return_code: int = 0, session_present: bool = False) -> bytes:
    """Build an MQTT 3.1.1 CONNACK packet."""
    return bytes([MQTT_CONNACK << 4, 2, 1 if session_present else 0, return_code & 0xFF])


def build_mqtt_publish(
    topic: str,
    payload: bytes,
    *,
    qos: int = 0,
    packet_id: int | None = None,
    retain: bool = False,
    dup: bool = False,
) -> bytes:
    """Build an MQTT 3.1.1 PUBLISH packet (QoS 0 or QoS 1)."""
    if qos not in (0, 1):
        raise ValueError(f"Unsupported PUBLISH QoS {qos} (expected 0 or 1)")
    flags = ((1 if dup else 0) << 3) | ((qos & 0x03) << 1) | (1 if retain else 0)
    body = bytearray(_encode_mqtt_string(topic))
    if qos > 0:
        if packet_id is None:
            raise ValueError("packet_id required when qos > 0")
        body.extend(struct.pack("!H", packet_id & 0xFFFF))
    body.extend(payload)
    return (
        bytes([(MQTT_PUBLISH << 4) | flags])
        + _encode_remaining_length(len(body))
        + bytes(body)
    )


def build_mqtt_puback(packet_id: int) -> bytes:
    """Build an MQTT 3.1.1 PUBACK packet."""
    return bytes([MQTT_PUBACK << 4, 2]) + struct.pack("!H", packet_id & 0xFFFF)


def build_mqtt_pubrec(packet_id: int) -> bytes:
    """Build an MQTT 3.1.1 PUBREC packet."""
    return bytes([MQTT_PUBREC << 4, 2]) + struct.pack("!H", packet_id & 0xFFFF)


def build_mqtt_pubcomp(packet_id: int) -> bytes:
    """Build an MQTT 3.1.1 PUBCOMP packet."""
    return bytes([MQTT_PUBCOMP << 4, 2]) + struct.pack("!H", packet_id & 0xFFFF)


def build_mqtt_subscribe(
    packet_id: int, topics: Sequence[tuple[str, int]]
) -> bytes:
    """Build an MQTT 3.1.1 SUBSCRIBE packet."""
    body = bytearray(struct.pack("!H", packet_id & 0xFFFF))
    for topic, qos in topics:
        body.extend(_encode_mqtt_string(topic))
        body.append(qos & 0x03)
    return (
        bytes([(MQTT_SUBSCRIBE << 4) | 0x02])
        + _encode_remaining_length(len(body))
        + bytes(body)
    )


def build_mqtt_suback(packet_id: int, return_codes: Sequence[int]) -> bytes:
    """Build an MQTT 3.1.1 SUBACK packet."""
    payload = struct.pack("!H", packet_id & 0xFFFF) + bytes(return_codes)
    return bytes([MQTT_SUBACK << 4]) + _encode_remaining_length(len(payload)) + payload


def build_mqtt_unsubscribe(packet_id: int, topics: Sequence[str]) -> bytes:
    """Build an MQTT 3.1.1 UNSUBSCRIBE packet."""
    body = bytearray(struct.pack("!H", packet_id & 0xFFFF))
    for topic in topics:
        body.extend(_encode_mqtt_string(topic))
    return (
        bytes([(MQTT_UNSUBSCRIBE << 4) | 0x02])
        + _encode_remaining_length(len(body))
        + bytes(body)
    )


def build_mqtt_unsuback(packet_id: int) -> bytes:
    """Build an MQTT 3.1.1 UNSUBACK packet."""
    return bytes([MQTT_UNSUBACK << 4, 2]) + struct.pack("!H", packet_id & 0xFFFF)


def build_mqtt_pingreq() -> bytes:
    """Build an MQTT 3.1.1 PINGREQ packet."""
    return bytes([MQTT_PINGREQ << 4, 0])


def build_mqtt_pingresp() -> bytes:
    """Build an MQTT 3.1.1 PINGRESP packet."""
    return bytes([MQTT_PINGRESP << 4, 0])


def build_mqtt_disconnect() -> bytes:
    """Build an MQTT 3.1.1 DISCONNECT packet."""
    return bytes([MQTT_DISCONNECT << 4, 0])


# ---------------------------------------------------------------------------
# LR4 register command builders & safety enforcement
# ---------------------------------------------------------------------------


def validate_command_hex(command: str) -> str:
    """Validate and normalize a 10-char `0xTTRRVVVV` LR4 command string.

    Raises `UnsafeOpcodeError` for malformed hex strings, unsupported command types,
    or any write/macro opcode in `UNSAFE_WRITE_OPCODES` (`0xA3`, `0xA4`, `0xAC`, `0xAD`).
    """
    if not isinstance(command, str):
        raise UnsafeOpcodeError(f"LR4 command must be a hex string, got {type(command).__name__}")
    trimmed = command.strip()
    match = _CMD_HEX_RE.fullmatch(trimmed)
    if not match:
        raise UnsafeOpcodeError(
            f"Malformed LR4 command {command!r}: expected 10-character '0xTTRRVVVV' hex string"
        )
    op_type = int(match.group(1), 16)
    reg = int(match.group(2), 16)
    val = int(match.group(3), 16)

    if op_type not in (0x01, 0x02):
        raise UnsafeOpcodeError(
            f"Unsupported LR4 command type 0x{op_type:02X} in {command!r} (must be 0x01 or 0x02)"
        )
    if op_type == 0x02 and reg in UNSAFE_WRITE_OPCODES:
        raise UnsafeOpcodeError(
            f"Blocked unsafe LR4 write/macro opcode 0x{reg:02X} ({command!r})"
        )
    return f"0x{op_type:02X}{reg:02X}{val:04X}"


def build_register_read(reg: int, sub_index: int = 0) -> str:
    """Build a 10-character LR4 register read command (`0x01RRVVVV`)."""
    if isinstance(reg, bool) or not isinstance(reg, int) or not (0 <= reg <= 0xFF):
        raise ValueError(f"Register out of range 0x00..0xFF: {reg!r}")
    if (
        isinstance(sub_index, bool)
        or not isinstance(sub_index, int)
        or not (0 <= sub_index <= 0xFFFF)
    ):
        raise ValueError(f"Sub-index out of range 0x0000..0xFFFF: {sub_index!r}")
    return f"0x01{reg:02X}{sub_index:04X}"


def build_register_write(reg: int, value: int) -> str:
    """Build a 10-character LR4 register write command (`0x02RRVVVV`).

    Raises `UnsafeOpcodeError` if `reg` is in `UNSAFE_WRITE_OPCODES` or out of range.
    """
    if isinstance(reg, bool) or not isinstance(reg, int) or not (0 <= reg <= 0xFF):
        raise UnsafeOpcodeError(f"Register out of range 0x00..0xFF: {reg!r}")
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not (0 <= value <= 0xFFFF)
    ):
        raise UnsafeOpcodeError(f"Register value out of range 0x0000..0xFFFF: {value!r}")
    if reg in UNSAFE_WRITE_OPCODES:
        raise UnsafeOpcodeError(
            f"Blocked unsafe LR4 write/macro opcode 0x{reg:02X}"
        )
    return f"0x02{reg:02X}{value:04X}"


def build_command_payload(serial: str, commands: list[str]) -> bytes:
    """Build the JSON payload for `prod/LR4/<serial>/command`.

    Every command is strictly checked against `UNSAFE_WRITE_OPCODES` and hex format.
    """
    clean_serial = serial.strip() if isinstance(serial, str) else ""
    if not clean_serial:
        raise UnsafeOpcodeError("Robot serial is required to build a command payload")
    if not isinstance(commands, (list, tuple)) or not commands:
        raise UnsafeOpcodeError("At least one LR4 command is required")
    normalized = [validate_command_hex(cmd) for cmd in commands]
    payload = {"serial": clean_serial, "data": normalized}
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# LR4 decoded robot state & payload reconciliation
# ---------------------------------------------------------------------------


@dataclass
class RobotState:
    """Decoded live state for one Litter-Robot 4 unit."""

    serial: str = ""
    esp_version: str | None = None
    mainboard_version: str | None = None
    tof_version: str | None = None
    status: str | None = None
    waste_drawer_level: int | None = None
    litter_level: int | None = None
    pet_weight: float | None = None
    clean_cycles: int | None = None
    rssi: int | None = None
    bonnet_removed: bool | None = None
    cat_detected: bool | None = None
    drawer_full: bool | None = None
    motor_fault: bool | None = None
    laser_dirty: bool | None = None
    sleep_mode: bool | None = None
    control_lock: bool | None = None
    night_light_mode: str | None = None
    night_light_brightness: int | None = None
    panel_brightness: int | None = None
    wait_time: int | None = None
    hopper_connected: bool | None = None
    hopper_enabled: bool | None = None
    hopper_empty: bool | None = None
    hopper_status: str | None = None
    hopper_level: int | None = None
    last_cat_visit: float | None = None
    last_state_at: float = 0.0
    raw_registers: dict[int, int] = field(default_factory=dict)

    @property
    def has_status(self) -> bool:
        return self.last_state_at > 0.0 or self.status is not None


def _parse_bool(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes", "on", "active", "enabled"):
            return True
        if low in ("false", "0", "no", "off", "inactive", "disabled", "none"):
            return False
    return None


def _parse_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return round(val)
    if isinstance(val, str):
        s = val.strip()
        if re.fullmatch(r"-?\d+", s):
            return int(s)
        try:
            return round(float(s))
        except ValueError:
            return None
    return None


def _parse_float(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        try:
            return float(val.strip())
        except ValueError:
            return None
    return None


def _parse_str(val: Any) -> str | None:
    if val is None:
        return None
    text = str(val).strip()
    return text or None


def _parse_timestamp(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def _normalize_night_light_mode(val: Any) -> str | None:
    if isinstance(val, int) and not isinstance(val, bool):
        return _NIGHT_LIGHT_CODE_MAP.get(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low.startswith("mode_"):
            low = low[5:]
        if low in ("off", "0"):
            return "off"
        if low in ("on", "1"):
            return "on"
        if low in ("auto", "2"):
            return "auto"
    return None


def _parse_panel_brightness(val: Any) -> int | None:
    if isinstance(val, str):
        low = val.strip().lower()
        if low in _PANEL_BRIGHTNESS_WORDS:
            return _PANEL_BRIGHTNESS_WORDS[low]
    parsed = _parse_int(val)
    if parsed is not None:
        return max(0, min(100, parsed))
    return None


def _parse_motor_fault(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if not low:
            return None
        if low in ("false", "0", "none", "ok", "clear", "no_fault", "off"):
            return False
        return True
    return None


def _first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> tuple[bool, Any]:
    for key in keys:
        if key in payload and payload[key] is not None:
            return True, payload[key]
    return False, None


def _apply_register_echo(state: RobotState, token: str, now: float) -> bool:
    """Decode one `0xRRVVVV` (or `0xTTRRVVVV`) register echo entry into `state`."""
    s = token.strip()
    m6 = _ECHO_6_RE.fullmatch(s)
    if m6:
        reg = int(m6.group(1), 16)
        val = int(m6.group(2), 16)
    else:
        m8 = _CMD_HEX_RE.fullmatch(s)
        if not m8:
            return False
        reg = int(m8.group(2), 16)
        val = int(m8.group(3), 16)

    state.raw_registers[reg] = val

    if reg == _REG_DFI_LEVEL_PERCENT:
        state.waste_drawer_level = max(0, min(100, val & 0xFF))
    elif reg == _REG_DFI_FULL:
        state.drawer_full = val != 0
    elif reg == _REG_LASER_DIRTY:
        state.laser_dirty = val != 0
    elif reg == _REG_BONNET_REMOVED:
        state.bonnet_removed = val != 0
    elif reg == _REG_CAT_DETECT:
        detected = val != 0
        state.cat_detected = detected
        if detected:
            state.last_cat_visit = now
    elif reg == _REG_MOTOR_FAULT:
        state.motor_fault = val != 0
    elif reg == REG_NIGHT_LIGHT_MODE:
        mode = _NIGHT_LIGHT_CODE_MAP.get(val & 0xFF)
        if mode is not None:
            state.night_light_mode = mode
    elif reg == REG_NIGHT_LIGHT_BRIGHTNESS:
        state.night_light_brightness = max(0, min(100, val & 0xFF))
    elif reg == REG_PANEL_BRIGHTNESS:
        state.panel_brightness = max(0, min(100, val & 0xFF))
    elif reg == REG_CLEAN_CYCLE_WAIT:
        state.wait_time = val & 0xFF
    elif reg == REG_CONTROL_LOCK:
        state.control_lock = (val & 0x01) != 0
    elif reg == REG_SLEEP_MODE:
        state.sleep_mode = (val & 0x01) != 0
    elif reg == REG_HOPPER_ENABLE:
        state.hopper_enabled = bool(val & 0x01)
    elif reg == _REG_WEIGHT_DECILBS and val > 0:
        state.pet_weight = round(val / 10.0, 2)

    return True


def _apply_lr4_payload(
    state: RobotState,
    payload: dict[str, Any],
    *,
    is_activity: bool,
) -> RobotState:
    """Reconcile named JSON fields and `data` register echoes into `RobotState`."""
    if not isinstance(payload, dict):
        return state

    now = time.time()

    # Unwrap optional nested reported/state container while keeping top-level fields
    merged: dict[str, Any] = dict(payload)
    nested_state = payload.get("state")
    if isinstance(nested_state, dict):
        reported = nested_state.get("reported")
        if isinstance(reported, dict):
            for k, v in reported.items():
                merged.setdefault(k, v)
        else:
            for k, v in nested_state.items():
                merged.setdefault(k, v)

    found, val = _first_present(merged, ("serial", "deviceSerial"))
    if found:
        serial_str = _parse_str(val)
        if serial_str:
            state.serial = serial_str

    found, val = _first_present(merged, ("espFirmware", "espVersion", "ESPVersion"))
    if found:
        s = _parse_str(val)
        if s:
            state.esp_version = s

    found, val = _first_present(
        merged,
        (
            "picFirmware",
            "stmFirmware",
            "STMFirmwareVersion",
            "mainboardVersion",
            "robotFirmware",
            "PICVersion",
        ),
    )
    if found:
        s = _parse_str(val)
        if s:
            state.mainboard_version = s

    found, val = _first_present(
        merged, ("tofFirmware", "laserboardFirmware", "tofVersion", "TOFVersion")
    )
    if found:
        s = _parse_str(val)
        if s:
            state.tof_version = s

    found, val = _first_present(merged, ("robotStatus", "status"))
    if found:
        status_str = _parse_str(val)
        if status_str:
            state.status = status_str
            low_status = status_str.lower()
            if "cat_detect" in low_status or "cat detect" in low_status:
                state.cat_detected = True
                state.last_cat_visit = now
            elif low_status in ("robot_idle", "ready", "idle") and not is_activity:
                if state.cat_detected is None:
                    state.cat_detected = False

    found, val = _first_present(
        merged, ("DFILevelPercent", "dfiLevelPercent", "wasteDrawerLevel")
    )
    if found:
        lvl = _parse_int(val)
        if lvl is not None:
            state.waste_drawer_level = max(0, min(100, lvl))

    found, val = _first_present(merged, ("litterLevel", "litterLevelPercent"))
    if found:
        lvl = _parse_int(val)
        if lvl is not None:
            state.litter_level = max(0, min(100, lvl))

    found, val = _first_present(merged, ("catWeight", "petWeight"))
    if found:
        weight = _parse_float(val)
        if weight is not None:
            if weight > 0.0:
                state.pet_weight = round(weight, 2)
                if is_activity or state.last_cat_visit is None:
                    state.last_cat_visit = now
            elif state.pet_weight is None:
                state.pet_weight = 0.0

    found, val = _first_present(
        merged, ("cycleCount", "cleanCycles", "odometerCleanCycles")
    )
    if found:
        cycles = _parse_int(val)
        if cycles is not None and cycles >= 0:
            state.clean_cycles = cycles

    found, val = _first_present(merged, ("wifiRssi", "rssi", "wifiRSSI"))
    if found:
        rssi = _parse_int(val)
        if rssi is not None:
            state.rssi = rssi

    found, val = _first_present(merged, ("isBonnetRemoved", "bonnetRemoved"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.bonnet_removed = b

    found, val = _first_present(merged, ("isCatDetected", "catDetected", "catDetect"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.cat_detected = b
            if b:
                state.last_cat_visit = now

    found, val = _first_present(
        merged, ("isDFIFull", "isDrawerFull", "drawerFull", "isWasteDrawerFull")
    )
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.drawer_full = b

    found, val = _first_present(
        merged, ("isMotorFault", "motorFault", "globeMotorFaultStatus")
    )
    if found:
        b = _parse_motor_fault(val)
        if b is not None:
            state.motor_fault = b

    found, val = _first_present(merged, ("isLaserDirty", "laserDirty"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.laser_dirty = b

    found, val = _first_present(
        merged, ("sleepModeActive", "isSleepModeActive", "sleepMode")
    )
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.sleep_mode = b

    found, val = _first_present(
        merged, ("isKeypadLockout", "keypadLockout", "controlLock")
    )
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.control_lock = b

    found, val = _first_present(merged, ("nightLightMode",))
    if found:
        mode = _normalize_night_light_mode(val)
        if mode is not None:
            state.night_light_mode = mode

    found, val = _first_present(merged, ("nightLightLevel", "nightLightBrightness"))
    if found:
        bri = _parse_int(val)
        if bri is not None:
            state.night_light_brightness = max(0, min(100, bri))

    found, val = _first_present(merged, ("panelBrightnessHigh", "panelBrightness"))
    if found:
        bri = _parse_panel_brightness(val)
        if bri is not None:
            state.panel_brightness = bri

    found, val = _first_present(
        merged, ("cleanCycleWaitTimeMinutes", "cleanCycleWaitTime", "waitTime")
    )
    if found:
        wt = _parse_int(val)
        if wt is not None and wt >= 0:
            state.wait_time = wt

    explicit_hopper_removed = False
    found, val = _first_present(merged, ("isHopperRemoved",))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.hopper_connected = not b
            explicit_hopper_removed = True

    found, val = _first_present(merged, ("isHopperConnected", "hopperConnected"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.hopper_connected = b
            explicit_hopper_removed = True

    explicit_hopper_enabled = False
    found, val = _first_present(merged, ("isHopperEnabled", "hopperEnabled"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.hopper_enabled = b
            explicit_hopper_enabled = True

    explicit_hopper_empty = False
    found, val = _first_present(merged, ("isHopperEmpty", "hopperEmpty"))
    if found:
        b = _parse_bool(val)
        if b is not None:
            state.hopper_empty = b
            explicit_hopper_empty = True

    found, val = _first_present(merged, ("hopperStatus",))
    if found:
        hs = _parse_str(val)
        if hs:
            state.hopper_status = hs
            low_hs = hs.lower()
            if not explicit_hopper_enabled:
                if low_hs == "enabled":
                    state.hopper_enabled = True
                elif low_hs == "disabled":
                    state.hopper_enabled = False
            if not explicit_hopper_empty and "empty" in low_hs:
                state.hopper_empty = True
            if not explicit_hopper_removed:
                if "removed" in low_hs or "disconnected" in low_hs:
                    state.hopper_connected = False
                elif any(
                    word in low_hs
                    for word in ("enabled", "dispens", "ready", "idle", "empty")
                ):
                    state.hopper_connected = True

    found, val = _first_present(merged, ("hopperLevel", "hopperFillPercent"))
    if found:
        lvl = _parse_int(val)
        if lvl is not None:
            state.hopper_level = max(0, min(100, lvl))

    found, val = _first_present(merged, ("lastCatVisit",))
    if found:
        ts = _parse_timestamp(val)
        if ts is not None:
            state.last_cat_visit = ts

    # Process `data` array of `0xRRVVVV` (or `0xTTRRVVVV`) register echo strings
    data_list = merged.get("data")
    if isinstance(data_list, list):
        for item in data_list:
            if isinstance(item, str):
                _apply_register_echo(state, item, now)

    state.last_state_at = now
    return state


def apply_lr4_state_payload(
    state: RobotState, payload: dict[str, Any]
) -> RobotState:
    """Decode a full `prod/LR4/<serial>/state` JSON payload into `RobotState`."""
    return _apply_lr4_payload(state, payload, is_activity=False)


def apply_lr4_activity_payload(
    state: RobotState, payload: dict[str, Any]
) -> RobotState:
    """Decode an incremental `prod/LR4/<serial>/activity` JSON payload into `RobotState`."""
    return _apply_lr4_payload(state, payload, is_activity=True)
