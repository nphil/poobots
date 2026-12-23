"""Pure-Python MQTT 3.1.1 wire codec and Litter-Robot 4 payload/register protocol.

Zero external dependencies. Provides:
- MQTT 3.1.1 packet reader, parsers and builders.
- The outbound command guard: a write leaves only if its register is on an allowlist
  with an allowed value, and the blocked opcodes (0xA3, 0xA4, 0xAC, 0xAD) never do.
- `RobotState` and the decoders for the stock ESP 1.4.4 `/state` and `/activity`
  payloads (named fields and `0xRRVVVV` register echoes).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
import math
import re
import struct
from typing import TypedDict

from . import const
from .const import (
    CLEAN_CYCLE_WAIT_MAX,
    CLEAN_CYCLE_WAIT_MIN,
    REG_CLEAN_CYCLE_WAIT,
    REG_CONTROL_LOCK,
    REG_HOPPER_ENABLE,
    REG_NIGHT_LIGHT_BRIGHTNESS,
    REG_NIGHT_LIGHT_MODE,
    REG_PANEL_BRIGHTNESS,
    REG_PANEL_BUTTON,
    REG_SLEEP_SCHEDULE,
    REG_USB_PORT_POWER,
    SLEEP_ALL_DAYS,
    UNSAFE_WRITE_OPCODES,
)

type JsonDict = dict[str, object]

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

_CMD_HEX_RE = re.compile(r"^0[xX]([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{4})$")
_ECHO_RE = re.compile(r"^0[xX](?:0[0-9A-Fa-f])?([0-9A-Fa-f]{2})([0-9A-Fa-f]{4})$")

# Cycle, Reset, Empty. Never Power (0x0101) or Connect (0x1001): both take the robot
# off the network.
_PANEL_BUTTONS = (0x0201, 0x0401, 0x0801)
# Read-only telemetry macros: state, RSSI, Wi-Fi event, ToF burst, versions.
_SAFE_MACROS = (0xA0, 0xA1, 0xA7, 0xA9, 0xAE)


def _panel_brightness_ok(value: int) -> bool:
    return (value >> 8) <= 100 and (value & 0xFF) <= 100


_ALLOWED_WRITES: dict[int, Callable[[int], bool]] = {
    REG_PANEL_BUTTON: _PANEL_BUTTONS.__contains__,
    REG_HOPPER_ENABLE: range(2).__contains__,  # 0x01XX would run the hopper motor
    REG_PANEL_BRIGHTNESS: _panel_brightness_ok,
    REG_CLEAN_CYCLE_WAIT: range(CLEAN_CYCLE_WAIT_MIN, CLEAN_CYCLE_WAIT_MAX + 1).__contains__,
    REG_CONTROL_LOCK: range(2).__contains__,
    REG_NIGHT_LIGHT_MODE: range(3).__contains__,
    REG_NIGHT_LIGHT_BRIGHTNESS: range(101).__contains__,
    REG_SLEEP_SCHEDULE: (0, SLEEP_ALL_DAYS).__contains__,
    REG_USB_PORT_POWER: range(2).__contains__,
    **dict.fromkeys(_SAFE_MACROS, (0).__eq__),
}

NIGHT_LIGHT_MODES: tuple[str, ...] = ("off", "on", "auto")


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


class ConnectPacket(TypedDict):
    """Decoded MQTT CONNECT header."""

    protocol_name: str
    protocol_level: int
    connect_flags: int
    clean_session: bool
    keepalive: int
    client_id: str


def parse_mqtt_connect(body: bytes) -> ConnectPacket:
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
    if qos == 3:
        raise ValueError("PUBLISH uses the reserved QoS 3")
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

    Raises `UnsafeOpcodeError` for malformed strings, unknown command types, any
    blocked opcode, and any write whose register and value are not allowlisted.
    """
    if not isinstance(command, str):
        raise UnsafeOpcodeError(f"LR4 command must be a hex string, got {type(command).__name__}")
    match = _CMD_HEX_RE.fullmatch(command.strip())
    if not match:
        raise UnsafeOpcodeError(
            f"Malformed LR4 command {command!r}: expected 10-character '0xTTRRVVVV' hex string"
        )
    op_type, reg, val = (int(group, 16) for group in match.groups())
    if op_type not in (0x01, 0x02):
        raise UnsafeOpcodeError(
            f"Unsupported LR4 command type 0x{op_type:02X} in {command!r} (must be 0x01 or 0x02)"
        )
    if reg in UNSAFE_WRITE_OPCODES:
        raise UnsafeOpcodeError(f"Blocked unsafe LR4 write/macro opcode 0x{reg:02X} ({command!r})")
    if op_type == 0x02:
        allowed = _ALLOWED_WRITES.get(reg)
        if allowed is None or not allowed(val):
            raise UnsafeOpcodeError(
                f"LR4 write of 0x{val:04X} to register 0x{reg:02X} is not allowlisted"
            )
    return f"0x{op_type:02X}{reg:02X}{val:04X}"


def build_register_read(reg: int, sub_index: int = 0) -> str:
    """Build a 10-character LR4 register read command (`0x01RRVVVV`)."""
    if not (0 <= reg <= 0xFF) or not (0 <= sub_index <= 0xFFFF):
        raise ValueError(f"Register read out of range: {reg!r}/{sub_index!r}")
    return validate_command_hex(f"0x01{reg:02X}{sub_index:04X}")


def build_register_write(reg: int, value: int) -> str:
    """Build a 10-character LR4 register write command (`0x02RRVVVV`).

    Raises `UnsafeOpcodeError` unless the register and value are allowlisted.
    """
    if not (0 <= reg <= 0xFF) or not (0 <= value <= 0xFFFF):
        raise UnsafeOpcodeError(f"Register write out of range: {reg!r}={value!r}")
    return validate_command_hex(f"0x02{reg:02X}{value:04X}")


def build_command_payload(serial: str, commands: Sequence[str]) -> bytes:
    """Build the JSON payload for `prod/LR4/<serial>/command`."""
    clean_serial = serial.strip()
    if not clean_serial:
        raise UnsafeOpcodeError("Robot serial is required to build a command payload")
    if not commands:
        raise UnsafeOpcodeError("At least one LR4 command is required")
    payload = {"serial": clean_serial, "data": [validate_command_hex(cmd) for cmd in commands]}
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# LR4 decoded robot state
# ---------------------------------------------------------------------------

STATUS_OPTIONS: tuple[str, ...] = (
    "ready",
    "clean_cycle",
    "empty_cycle",
    "cat_detected",
    "cat_sensor_timing",
    "drawer_exposed",
    "bonnet_removed",
    "changing_filter",
    "power_up_cycle",
    "calibrating",
    "powering_up",
    "powering_down",
    "off",
)
CYCLING_STATUSES = frozenset({"clean_cycle", "empty_cycle", "power_up_cycle"})
# The distance sensor reads the globe, a cat or nothing at all in these states.
_LITTER_UNRELIABLE = CYCLING_STATUSES | {
    "cat_detected",
    "cat_sensor_timing",
    "changing_filter",
    "drawer_exposed",
}
_STATUS_CODES: dict[int, str] = {
    1: "powering_down",
    2: "powering_up",
    3: "powering_down",
    4: "ready",
    5: "bonnet_removed",
    6: "cat_sensor_timing",
    7: "cat_sensor_timing",
    10: "clean_cycle",
    11: "empty_cycle",
    12: "drawer_exposed",
    13: "power_up_cycle",
    14: "changing_filter",
    23: "calibrating",
    24: "calibrating",
    25: "cat_detected",
}
_STATUS_WORDS: dict[str, str] = {
    **{name: name for name in STATUS_OPTIONS},
    "idle": "ready",
    "clean": "clean_cycle",
    "find_dump": "clean_cycle",
    "empty": "empty_cycle",
    "cat_detect": "cat_detected",
    "cat_detect_delay": "cat_sensor_timing",
    "bonnet": "bonnet_removed",
    "change_filter": "changing_filter",
    "power_up": "powering_up",
    "power_down": "powering_down",
    "power_off": "off",
}
HOPPER_OPTIONS: tuple[str, ...] = (
    "disabled",
    "enabled",
    "dispensing",
    "not_connected",
    "motor_fault",
    "empty",
)


@dataclass
class RobotState:
    """Decoded live state for one Litter-Robot 4 unit. `None` means never reported."""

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
    laser_dirty: bool | None = None
    sleeping: bool | None = None
    control_lock: bool | None = None
    sleep_days: int | None = None
    night_light_mode: str | None = None
    night_light_brightness: int | None = None
    panel_brightness_bright: int | None = None
    panel_brightness_dark: int | None = None
    wait_time: int | None = None
    hopper_connected: bool | None = None
    hopper_enabled: bool | None = None
    hopper_empty: bool | None = None
    hopper_level: int | None = None
    hopper_status: str | None = None
    usb_port_power: bool | None = None
    # The fault arrives as an activity echo; the state document does not mirror it
    # reliably, so each source is kept and either one reports a fault.
    fault_code_activity: int | None = None
    fault_code_document: int | None = None

    @property
    def motor_fault(self) -> bool | None:
        """Whether the globe motor reports a fault."""
        codes = (self.fault_code_activity, self.fault_code_document)
        if all(code is None for code in codes):
            return None
        return any(codes)

    @property
    def sleep_schedule(self) -> bool | None:
        """Whether the sleep schedule is enabled on any weekday."""
        return None if self.sleep_days is None else self.sleep_days != 0


def litter_percent_from_distance(millimetres: int) -> int:
    """Approximate fill percent from the laser distance (about 440 mm is full)."""
    percent = 100 - (millimetres - 440) / 0.6
    return min(max(round(percent / 10) * 10, 0), 100)


def _bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value != 0
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("true", "1", "on", "yes"):
            return True
        if word in ("false", "0", "off", "no"):
            return False
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _int(value: object) -> int | None:
    number = _number(value)
    return None if number is None else round(number)


def _percent(value: object) -> int | None:
    number = _int(value)
    return None if number is None else min(max(number, 0), 100)


def _text(value: object) -> str | None:
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    return str(value).strip() or None


def decode_status(value: object) -> str | None:
    """Map a register code or cloud status word to a `STATUS_OPTIONS` slug."""
    number = _int(value)
    if number is not None:
        return _STATUS_CODES.get(number)
    if not isinstance(value, str):
        return None
    word = value.strip().lower().replace(" ", "_").removeprefix("robot_")
    return _STATUS_WORDS.get(word)


def _night_light_mode(value: object) -> str | None:
    number = _int(value)
    if number is not None:
        return NIGHT_LIGHT_MODES[number] if 0 <= number < len(NIGHT_LIGHT_MODES) else None
    if not isinstance(value, str):
        return None
    word = value.strip().lower().removeprefix("mode_")
    return word if word in NIGHT_LIGHT_MODES else None


def _sleeping(value: object) -> bool | None:
    if isinstance(value, str):
        word = value.strip().lower()
        if word.startswith("sleep"):
            return True
        if word.startswith("wake"):
            return False
    return _bool(value)


def _fault_code(value: object) -> int | None:
    """Globe motor fault: 0 is clear; a cloud word other than "clear" is a fault."""
    number = _int(value)
    if number is not None or not isinstance(value, str) or not value.strip():
        return number
    word = value.strip().lower()
    return 0 if "clear" in word or word == "none" else 1


def _mainboard_version(fields: JsonDict) -> str | None:
    if version := _text(_first(fields, "picFirmwareVersion", "picFirmware")):
        return version
    keys = ("mbHardware", "mbBom", "mbSuite", "mbRevision")
    parts = [part for key in keys if (part := _int(fields.get(key))) is not None]
    return ".".join(map(str, parts)) if len(parts) == len(keys) and any(parts) else None


def _set_hopper_code(state: RobotState, code: int) -> None:
    """Apply a `0x0C` hopper value."""
    if code == 0x0000:
        state.hopper_enabled, state.hopper_status = False, "disabled"
    elif code == 0x0030:
        state.hopper_connected, state.hopper_status = False, "not_connected"
    else:
        if code in (0x0001, 0x0020) or code >> 8 in (0x10, 0x20):
            status = "enabled"
        elif code >> 8 == 0x01:
            status = "dispensing"
        else:
            return
        state.hopper_enabled, state.hopper_status = True, status
        if code != 0x0001:  # the enable command says nothing about the hardware
            state.hopper_connected = True


def _set_hopper_word(state: RobotState, value: object) -> None:
    number = _int(value)
    if number is not None:
        _set_hopper_code(state, number)
        return
    if not isinstance(value, str):
        return
    word = value.strip().lower()
    if "disabled" in word:
        state.hopper_enabled, state.hopper_status = False, "disabled"
    elif "disconnected" in word or "removed" in word or "not_connected" in word:
        state.hopper_connected, state.hopper_status = False, "not_connected"
    elif word.startswith("motor"):
        state.hopper_connected, state.hopper_status = True, "motor_fault"
    elif "empty" in word:
        state.hopper_connected, state.hopper_empty = True, True
        state.hopper_status = "empty"
    elif "dispens" in word:
        state.hopper_connected, state.hopper_status = True, "dispensing"
    elif word in ("enabled", "ready", "idle"):
        state.hopper_connected, state.hopper_enabled = True, True
        state.hopper_status = "enabled"


def _set_status(state: RobotState, value: object) -> None:
    if value is None:
        return
    status = decode_status(value)
    # An unmapped value is unknown: keeping the previous "ready" would pass the OTA
    # safety preflight while the robot is doing something we cannot name.
    state.status = status
    if status == "cat_detected":
        state.cat_detected = True
    elif status == "ready" and state.cat_detected is None:
        state.cat_detected = False


def _set_litter(state: RobotState, percent: int) -> None:
    if state.status not in _LITTER_UNRELIABLE and not state.cat_detected:
        state.litter_level = percent


def _apply_register_echo(state: RobotState, token: str) -> None:
    """Apply one `0xRRVVVV` (or `0xTTRRVVVV`) register echo."""
    match = _ECHO_RE.fullmatch(token.strip())
    if not match:
        return
    reg, val = (int(group, 16) for group in match.groups())
    signed = val - 0x10000 if val & 0x8000 else val
    match reg:
        case const.REG_ROBOT_STATUS:
            _set_status(state, val)
        case const.REG_DETECTION_EVENT:
            # Only the curtain means a cat; 0x20/0x21 are scale load events.
            if val in (0x10, 0x11):
                state.cat_detected = val == 0x11
        case const.REG_CAT_WEIGHT:
            if signed > 0:
                state.pet_weight = round(signed / 100, 2)
        case const.REG_MOTOR_FAULT:
            state.fault_code_activity = val
            if not val:
                state.fault_code_document = 0
        case const.REG_BONNET_REMOVED:
            state.bonnet_removed = val != 0
        case const.REG_DFI_LEVEL_PERCENT:
            state.waste_drawer_level = min(val, 100)
        case const.REG_DFI_FULL:
            state.drawer_full = val != 0
        case const.REG_LASER_DIRTY:
            state.laser_dirty = val != 0
        case const.REG_LITTER_DISTANCE_MM:
            if val:
                _set_litter(state, litter_percent_from_distance(val))
        case const.REG_CLEAN_CYCLE_COUNT:
            state.clean_cycles = val
        case const.REG_SLEEP_STATUS:
            state.sleeping = val != 0
        case const.REG_SLEEP_SCHEDULE:
            state.sleep_days = val & SLEEP_ALL_DAYS
        case const.REG_CLEAN_CYCLE_WAIT:
            state.wait_time = val
        case const.REG_CONTROL_LOCK:
            state.control_lock = val != 0
        case const.REG_NIGHT_LIGHT_MODE:
            state.night_light_mode = _night_light_mode(val) or state.night_light_mode
        case const.REG_NIGHT_LIGHT_BRIGHTNESS:
            state.night_light_brightness = min(val, 100)
        case const.REG_PANEL_BRIGHTNESS:
            state.panel_brightness_bright = min(val >> 8, 100)
            state.panel_brightness_dark = min(val & 0xFF, 100)
        case const.REG_HOPPER_ENABLE:
            _set_hopper_code(state, val)
        case const.REG_USB_PORT_POWER:
            state.usb_port_power = val != 0


def _first(payload: JsonDict, *keys: str) -> object:
    for key in keys:
        value = payload.get(key)
        if value is not None:
            return value
    return None


def _apply_fields(state: RobotState, fields: JsonDict) -> None:
    """Apply the named fields of a stock state or activity document."""
    for attr, value in (
        ("esp_version", _text(fields.get("espFirmware"))),
        ("mainboard_version", _mainboard_version(fields)),
        ("tof_version", _text(_first(fields, "laserBoardVersion", "tofFirmware"))),
        ("waste_drawer_level", _percent(fields.get("DFILevelPercent"))),
        ("clean_cycles", _int(fields.get("odometerCleanCycles"))),
        ("rssi", _int(fields.get("wifiRssi"))),
        ("bonnet_removed", _bool(fields.get("isBonnetRemoved"))),
        ("drawer_full", _bool(fields.get("isDFIFull"))),
        ("sleeping", _sleeping(fields.get("sleepStatus"))),
        ("control_lock", _bool(fields.get("isKeypadLockout"))),
        ("night_light_mode", _night_light_mode(fields.get("nightLightMode"))),
        ("night_light_brightness", _percent(fields.get("nightLightBrightness"))),
        ("panel_brightness_bright", _percent(fields.get("DisplayIntensityHigh"))),
        ("panel_brightness_dark", _percent(fields.get("DisplayIntensityLow"))),
        ("wait_time", _int(fields.get("cleanCycleWaitTime"))),
        ("fault_code_document", _fault_code(fields.get("globeMotorFaultStatus"))),
        ("hopper_level", _percent(fields.get("hopperLevel"))),
    ):
        if value is not None:
            setattr(state, attr, value)

    days = _int(fields.get("weekdaySleepModeEnabled"))
    if days is not None:
        state.sleep_days = days & SLEEP_ALL_DAYS

    _set_status(state, fields.get("robotStatus"))
    # The cycle machine names an active cycle when robotStatus itself is unmapped.
    if state.status is None and _int(fields.get("robotCycleStatus")) in (2, 3, 4, 5):
        state.status = "clean_cycle"
    detect = _int(fields.get("catDetect"))
    if detect is not None:
        state.cat_detected = bool(detect & 0x01)  # bit 1 is scale load, not a cat
    elif (flag := _bool(fields.get("catDetect"))) is not None:
        state.cat_detected = flag

    weight = _number(fields.get("catWeight"))
    if weight is not None and weight > 0:
        state.pet_weight = round(weight, 2)

    if (percent := _percent(fields.get("litterLevelPercentage"))) is not None:
        _set_litter(state, percent)
    elif (distance := _int(fields.get("litterLevel"))) is not None and distance > 0:
        _set_litter(state, litter_percent_from_distance(distance))

    _set_hopper_word(state, fields.get("hopperStatus"))
    if (removed := _bool(fields.get("isHopperRemoved"))) is not None:
        state.hopper_connected = not removed


def apply_lr4_payload(state: RobotState, payload: JsonDict) -> None:
    """Reconcile a `/state` or `/activity` document into `state`."""
    fields = dict(payload)
    nested = payload.get("state")
    if isinstance(nested, dict):
        reported = nested.get("reported")
        for key, value in (reported if isinstance(reported, dict) else nested).items():
            fields.setdefault(str(key), value)
    _apply_fields(state, fields)
    data = fields.get("data")
    if isinstance(data, list):
        for item in data:
            if isinstance(item, str):
                _apply_register_echo(state, item)
