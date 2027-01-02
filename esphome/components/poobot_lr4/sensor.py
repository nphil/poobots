"""Readings, visits, cycles and drawer estimates."""

import esphome.codegen as cg
from esphome.components import sensor
import esphome.config_validation as cv
from esphome.const import (
    CONF_FORCE_UPDATE,
    DEVICE_CLASS_CURRENT,
    DEVICE_CLASS_DISTANCE,
    DEVICE_CLASS_DURATION,
    DEVICE_CLASS_VOLTAGE,
    DEVICE_CLASS_WEIGHT,
    ENTITY_CATEGORY_DIAGNOSTIC,
    STATE_CLASS_MEASUREMENT,
    STATE_CLASS_TOTAL_INCREASING,
    UNIT_DEGREES,
    UNIT_MILLIAMP,
    UNIT_MILLIMETER,
    UNIT_PERCENT,
    UNIT_POUND,
    UNIT_SECOND,
    UNIT_VOLT,
)
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA

DEPENDENCIES = ["poobot_lr4"]


def _reading(**kwargs) -> cv.Schema:
    kwargs.setdefault("accuracy_decimals", 0)
    kwargs.setdefault("state_class", STATE_CLASS_MEASUREMENT)
    return sensor.sensor_schema(entity_category=ENTITY_CATEGORY_DIAGNOSTIC, **kwargs)


def _code(icon: str) -> cv.Schema:
    """A state code: a number without a meaningful average, so no long-term statistics."""
    return sensor.sensor_schema(
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC, accuracy_decimals=0, icon=icon
    )


_PERCENT = {"unit_of_measurement": UNIT_PERCENT}
_DISTANCE = {"unit_of_measurement": UNIT_MILLIMETER, "device_class": DEVICE_CLASS_DISTANCE}
_CURRENT = {"unit_of_measurement": UNIT_MILLIAMP, "device_class": DEVICE_CLASS_CURRENT}

# Key -> (mainboard register, schema)
READINGS = {
    "pinch_status": (0x36, _code("mdi:hand-back-left-off")),
    "drawer_cycles": (
        0x42,
        _reading(icon="mdi:counter", state_class=STATE_CLASS_TOTAL_INCREASING),
    ),
    "cycles_since_full": (0x45, _reading(icon="mdi:alert-circle-outline")),
    "drawer_highest_pile": (0x49, _reading(icon="mdi:triangle-outline", **_PERCENT)),
    "motor_retract_fault": (0x4D, _code("mdi:cog-off")),
    "cycle_phase": (0x4E, _code("mdi:rotate-right")),
    "cycle_sub_status": (0x4F, _code("mdi:state-machine")),
    "supply_voltage": (
        0x50,
        _reading(
            unit_of_measurement=UNIT_VOLT,
            device_class=DEVICE_CLASS_VOLTAGE,
            accuracy_decimals=1,
        ),
    ),
    "ambient_light": (0x51, _reading(icon="mdi:brightness-6", **_PERCENT)),
    "bonnet_reading": (0x52, _reading(icon="mdi:dome-light", **_PERCENT)),
    "hall_reading": (0x53, _reading(icon="mdi:magnet", **_PERCENT)),
    "globe_motor_current": (0x54, _reading(**_CURRENT)),
    "hopper_motor_current": (0x55, _reading(**_CURRENT)),
    "drawer_reading": (0x56, _reading(icon="mdi:tray", **_PERCENT)),
    "live_weight": (
        0x57,
        _reading(
            unit_of_measurement=UNIT_POUND,
            device_class=DEVICE_CLASS_WEIGHT,
            accuracy_decimals=1,
        ),
    ),
    "curtain_left": (0x58, _reading(**_DISTANCE)),
    "curtain_center": (0x59, _reading(**_DISTANCE)),
    "curtain_right": (0x5A, _reading(**_DISTANCE)),
}

# Key -> (setter, schema)
DERIVED = {
    "last_visit_weight": (
        "set_visit_weight",
        sensor.sensor_schema(
            unit_of_measurement=UNIT_POUND,
            device_class=DEVICE_CLASS_WEIGHT,
            state_class=STATE_CLASS_MEASUREMENT,
            accuracy_decimals=2,
        ),
    ),
    "last_visit_duration": (
        "set_visit_duration",
        sensor.sensor_schema(
            unit_of_measurement=UNIT_SECOND,
            device_class=DEVICE_CLASS_DURATION,
            state_class=STATE_CLASS_MEASUREMENT,
            accuracy_decimals=0,
        ),
    ),
    # Each time the scale zeroes itself, also when it lands where it was: that too is a measurement.
    "scale_zero_point": (
        "set_scale_zero",
        _reading(
            icon="mdi:scale-balance",
            unit_of_measurement="g",
            device_class=DEVICE_CLASS_WEIGHT,
            accuracy_decimals=1,
        ).extend({cv.Optional(CONF_FORCE_UPDATE, default=True): cv.boolean}),
    ),
    "last_cycle_duration": (
        "set_cycle_duration",
        _reading(unit_of_measurement=UNIT_SECOND, device_class=DEVICE_CLASS_DURATION),
    ),
    "last_cycle_peak_current": ("set_cycle_peak_current", _reading(**_CURRENT)),
    "hopper_level": (
        "set_hopper_level",
        sensor.sensor_schema(
            icon="mdi:cup",
            state_class=STATE_CLASS_MEASUREMENT,
            accuracy_decimals=0,
            **_PERCENT,
        ),
    ),
    "globe_position": (
        "set_globe_position",
        sensor.sensor_schema(
            icon="mdi:rotate-360",
            unit_of_measurement=UNIT_DEGREES,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            accuracy_decimals=0,
        ),
    ),
    "drawer_cycles_left": (
        "set_drawer_cycles_left",
        sensor.sensor_schema(
            icon="mdi:rotate-right",
            unit_of_measurement="cycles",
            state_class=STATE_CLASS_MEASUREMENT,
            accuracy_decimals=0,
        ),
    ),
    "drawer_days_left": (
        "set_drawer_days_left",
        sensor.sensor_schema(
            icon="mdi:calendar-clock",
            unit_of_measurement="d",
            device_class=DEVICE_CLASS_DURATION,
            state_class=STATE_CLASS_MEASUREMENT,
            accuracy_decimals=1,
        ),
    ),
}

# The three spots at which the drawer is measured, in the mainboard's order, seen from the front
PILES = ("waste_pile_right", "waste_pile_middle", "waste_pile_left")

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(key): schema
        for key, (_, schema) in (READINGS | DERIVED).items()
    }
    | {cv.Optional(key): _reading(icon="mdi:triangle-outline", **_PERCENT) for key in PILES}
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key, (register, _) in READINGS.items():
        if conf := config.get(key):
            cg.add(hub.set_reading_sensor(register, await sensor.new_sensor(conf)))
    for key, (setter, _) in DERIVED.items():
        if conf := config.get(key):
            cg.add(getattr(hub, setter)(await sensor.new_sensor(conf)))
    for spot, key in enumerate(PILES):
        if conf := config.get(key):
            cg.add(hub.set_waste_pile(spot, await sensor.new_sensor(conf)))
