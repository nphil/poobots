"""Problem flags and the cleaning watchdog."""

import esphome.codegen as cg
from esphome.components import binary_sensor
import esphome.config_validation as cv
from esphome.const import (
    DEVICE_CLASS_CONNECTIVITY,
    DEVICE_CLASS_PROBLEM,
    ENTITY_CATEGORY_DIAGNOSTIC,
)
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA

DEPENDENCIES = ["poobot_lr4"]

SENSORS = {
    "scale_ready": binary_sensor.binary_sensor_schema(
        icon="mdi:scale-balance", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
    "usb_fault": binary_sensor.binary_sensor_schema(
        icon="mdi:usb-port",
        device_class=DEVICE_CLASS_PROBLEM,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ),
    "laser_dirty": binary_sensor.binary_sensor_schema(
        icon="mdi:laser-pointer",
        device_class=DEVICE_CLASS_PROBLEM,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    ),
    "hopper_empty": binary_sensor.binary_sensor_schema(icon="mdi:cup-off-outline"),
    "cleaning_overdue": binary_sensor.binary_sensor_schema(
        icon="mdi:timer-alert-outline", device_class=DEVICE_CLASS_PROBLEM
    ),
    "needs_cleaning": binary_sensor.binary_sensor_schema(icon="mdi:broom"),
    "mainboard_link": binary_sensor.binary_sensor_schema(
        device_class=DEVICE_CLASS_CONNECTIVITY, entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {cv.Optional(key): schema for key, schema in SENSORS.items()}
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key in SENSORS:
        if conf := config.get(key):
            var = await binary_sensor.new_binary_sensor(conf)
            cg.add(getattr(hub, f"set_{key}")(var))
