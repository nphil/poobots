"""Decoder and outbound-guard regression tests (stock ESP 1.4.4 payloads)."""

from __future__ import annotations

import json

import pytest

from custom_components.poobots import const
from custom_components.poobots.protocol import (
    STATUS_OPTIONS,
    RobotState,
    UnsafeOpcodeError,
    apply_lr4_payload,
    build_command_payload,
    build_register_read,
    build_register_write,
    decode_status,
)


def decoded(payload: dict[str, object], state: RobotState | None = None) -> RobotState:
    state = state or RobotState()
    apply_lr4_payload(state, payload)
    return state


def echo(register: int, value: int, state: RobotState | None = None) -> RobotState:
    return decoded({"data": [f"0x{register:02X}{value:04X}"]}, state)


@pytest.mark.parametrize("opcode", [0xA3, 0xA4, 0xAC, 0xAD])
def test_blocked_opcodes_never_leave(opcode: int) -> None:
    assert opcode in const.UNSAFE_WRITE_OPCODES
    for command in (f"0x02{opcode:02X}0000", f"0x01{opcode:02X}0000", f"0x02{opcode:02x}0001"):
        with pytest.raises(UnsafeOpcodeError):
            build_command_payload("LR4S000001", [command])


@pytest.mark.parametrize(
    "command",
    [
        "0x02010101",  # panel Power button takes the robot off the network
        "0x02011001",  # panel Connect button
        "0x020C0101",  # runs the hopper motor
        "0x02160002",  # below the shortest clean-cycle wait
        "0x0216001F",  # above the longest
        "0x020E6500",  # panel brightness above 100 %
        "0x02180003",
        "0x02110001",  # real-time clock register
        "0x02A20000",  # macro that is not on the read-only list
        "0x02A00001",
    ],
)
def test_writes_outside_the_allowlist_are_refused(command: str) -> None:
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload("LR4S000001", [command])


@pytest.mark.parametrize(
    "command", ["", "0x0201", "02010201", "0x03010201", "0x02GGGG01", "not-a-command", 7]
)
def test_malformed_commands_are_refused(command: object) -> None:
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload("LR4S000001", [command])  # type: ignore[list-item]


@pytest.mark.parametrize(("serial", "commands"), [("", ["0x02010201"]), ("LR4S000001", [])])
def test_payload_needs_a_serial_and_a_command(serial: str, commands: list[str]) -> None:
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload(serial, commands)


def test_allowed_commands_are_normalised() -> None:
    assert build_register_read(0x4E) == "0x014E0000"
    assert build_register_write(const.REG_USB_PORT_POWER, 1) == "0x02380001"
    raw = build_command_payload("LR4S000001", ["0x02010201", " 0x02a00000 "])
    assert json.loads(raw) == {"serial": "LR4S000001", "data": ["0x02010201", "0x02A00000"]}
    with pytest.raises(ValueError):
        build_register_read(0x100)
    with pytest.raises(UnsafeOpcodeError):
        build_register_write(const.REG_USB_PORT_POWER, 0x10000)


def test_settings_use_the_robots_registers_not_the_clock() -> None:
    # 0x11/0x13/0x14 are the real-time clock; they used to be read as these settings.
    clock = RobotState()
    for register in (0x11, 0x13, 0x14):
        echo(register, 1, clock)
    assert (clock.wait_time, clock.control_lock, clock.sleep_days) == (None, None, None)
    assert echo(0x16, 7).wait_time == 7
    assert echo(0x17, 1).control_lock is True
    assert echo(0x1D, 0x7F).sleep_schedule is True
    assert echo(0x1D, 0).sleep_schedule is False
    assert echo(0x32, 1).sleeping is True


def test_detection_event_clear_is_not_a_cat() -> None:
    assert echo(0x37, 0x10).cat_detected is False
    assert echo(0x37, 0x11).cat_detected is True
    assert echo(0x37, 0x20).cat_detected is None  # scale load event


@pytest.mark.parametrize(
    ("raw", "slug"),
    [
        (4, "ready"),
        ("4", "ready"),
        (10, "clean_cycle"),
        (13, "power_up_cycle"),
        (25, "cat_detected"),
        ("ROBOT_CAT_DETECT", "cat_detected"),
        ("Ready", "ready"),
        ("find_dump", "clean_cycle"),
        (999, None),
        ("something new", None),
        (None, None),
        ([], None),
    ],
)
def test_status_codes_map_to_slugs(raw: object, slug: str | None) -> None:
    assert decode_status(raw) == slug


def test_unmapped_status_is_unknown_never_the_previous_ready() -> None:
    state = decoded({"robotStatus": 4})
    assert state.status == "ready"
    decoded({"robotStatus": 999}, state)
    assert state.status is None
    decoded({"robotStatus": 999, "robotCycleStatus": 3}, state)
    assert state.status == "clean_cycle"
    assert set(STATUS_OPTIONS) >= {"clean_cycle", "ready"}
    echo(const.REG_ROBOT_STATUS, 4, state)
    assert state.status == "ready"


def test_litter_distance_is_converted_to_percent() -> None:
    assert decoded({"litterLevel": 440}).litter_level == 100
    assert decoded({"litterLevel": 500}).litter_level == 0
    assert decoded({"litterLevelPercentage": 70, "litterLevel": 500}).litter_level == 70
    assert echo(const.REG_LITTER_DISTANCE_MM, 470).litter_level == 50
    assert echo(const.REG_LITTER_DISTANCE_MM, 0).litter_level is None
    # The sensor reads the cat or the moving globe: keep the last good value.
    busy = decoded({"litterLevelPercentage": 70, "robotStatus": 4})
    decoded({"robotStatus": 10, "litterLevel": 500}, busy)
    assert busy.litter_level == 70


def test_cat_weight_comes_from_register_09_in_hundredths() -> None:
    assert echo(0x09, 1125).pet_weight == 11.25
    assert echo(0x57, 125).pet_weight is None
    assert echo(0x09, 0xFFFF).pet_weight is None
    assert decoded({"catWeight": 0}).pet_weight is None
    assert decoded({"catWeight": 9.5}).pet_weight == 9.5


@pytest.mark.parametrize(
    ("code", "enabled", "connected", "status"),
    [
        (0x0000, False, None, "disabled"),
        (0x0001, True, None, "enabled"),
        (0x0020, True, True, "enabled"),
        (0x0030, None, False, "not_connected"),
        (0x0103, True, True, "dispensing"),
        (0x1001, True, True, "enabled"),
        (0x4000, None, None, None),
    ],
)
def test_hopper_register_values(
    code: int, enabled: bool | None, connected: bool | None, status: str | None
) -> None:
    state = echo(const.REG_HOPPER_ENABLE, code)
    assert (state.hopper_enabled, state.hopper_connected, state.hopper_status) == (
        enabled,
        connected,
        status,
    )


@pytest.mark.parametrize(
    ("word", "status"),
    [
        ("HOPPER_DISABLED", "disabled"),
        ("removed", "not_connected"),
        ("motor_fault", "motor_fault"),
        ("EMPTY", "empty"),
        ("dispensing", "dispensing"),
        ("enabled", "enabled"),
        (32, "enabled"),
        ("mystery", None),
        ([], None),
    ],
)
def test_hopper_words(word: object, status: str | None) -> None:
    assert decoded({"hopperStatus": word}).hopper_status == status


def test_hopper_removed_flag_wins() -> None:
    state = decoded({"hopperStatus": "enabled", "isHopperRemoved": True})
    assert state.hopper_connected is False


def test_non_finite_numbers_do_not_crash_the_decoder() -> None:
    state = decoded(
        {"wifiRssi": float("inf"), "DFILevelPercent": "nan", "catWeight": "x", "wait": True,
         "odometerCleanCycles": True}
    )
    assert (state.rssi, state.waste_drawer_level, state.clean_cycles) == (None, None, None)


def test_fault_is_reported_by_either_source_and_cleared_by_zero() -> None:
    assert RobotState().motor_fault is None
    assert decoded({"globeMotorFaultStatus": 0}).motor_fault is False
    assert decoded({"globeMotorFaultStatus": "FAULT_CLEAR"}).motor_fault is False
    assert decoded({"globeMotorFaultStatus": "OVERTORQUE"}).motor_fault is True
    state = decoded({"globeMotorFaultStatus": 2})
    echo(const.REG_MOTOR_FAULT, 0, state)
    assert state.motor_fault is False
    echo(const.REG_MOTOR_FAULT, 3, state)
    assert state.motor_fault is True


def test_named_fields_and_nested_documents() -> None:
    state = decoded(
        {
            "state": {
                "reported": {
                    "espFirmware": "1.4.4",
                    "mbHardware": 1,
                    "mbBom": 2,
                    "mbSuite": 3,
                    "mbRevision": 4,
                    "laserBoardVersion": "7",
                    "sleepStatus": "SLEEPING",
                    "weekdaySleepModeEnabled": 0xFF,
                    "nightLightMode": "MODE_AUTO",
                    "nightLightBrightness": 140,
                    "DisplayIntensityHigh": 80,
                    "DisplayIntensityLow": 20,
                    "isKeypadLockout": "off",
                    "isBonnetRemoved": 0,
                    "catDetect": 2,
                }
            }
        }
    )
    assert state.mainboard_version == "1.2.3.4"
    assert state.tof_version == "7"
    assert state.sleeping is True
    assert state.sleep_days == 0x7F
    assert state.night_light_mode == "auto"
    assert state.night_light_brightness == 100
    assert (state.panel_brightness_bright, state.panel_brightness_dark) == (80, 20)
    assert state.control_lock is False
    assert state.bonnet_removed is False
    assert state.cat_detected is False
    decoded({"sleepStatus": "awake", "catDetect": True, "nightLightMode": 7}, state)
    decoded({"sleepStatus": "WAKE", "nightLightMode": "disco"}, state)
    assert state.sleeping is False
    assert state.night_light_mode == "auto"
    assert state.cat_detected is True


def test_register_echoes_for_the_remaining_settings() -> None:
    state = RobotState()
    for register, value in (
        (const.REG_PANEL_BRIGHTNESS, 0x5014),
        (const.REG_NIGHT_LIGHT_MODE, 1),
        (const.REG_NIGHT_LIGHT_BRIGHTNESS, 60),
        (const.REG_BONNET_REMOVED, 1),
        (const.REG_DFI_LEVEL_PERCENT, 130),
        (const.REG_DFI_FULL, 1),
        (const.REG_LASER_DIRTY, 1),
        (const.REG_CLEAN_CYCLE_COUNT, 12),
        (const.REG_USB_PORT_POWER, 1),
    ):
        echo(register, value, state)
    decoded({"data": ["junk", 5]}, state)
    assert (state.panel_brightness_bright, state.panel_brightness_dark) == (80, 20)
    assert state.night_light_mode == "on"
    assert state.night_light_brightness == 60
    assert state.bonnet_removed and state.drawer_full and state.laser_dirty
    assert state.waste_drawer_level == 100
    assert state.clean_cycles == 12
    assert state.usb_port_power is True
