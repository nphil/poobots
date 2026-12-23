"""Visit and cycle time stamps, hopper status and mainboard version."""

import esphome.codegen as cg
from esphome.components import text_sensor
import esphome.config_validation as cv
from esphome.const import DEVICE_CLASS_TIMESTAMP, ENTITY_CATEGORY_DIAGNOSTIC
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA

DEPENDENCIES = ["poobot_lr4"]

SENSORS = {
    "last_visit": text_sensor.text_sensor_schema(device_class=DEVICE_CLASS_TIMESTAMP),
    "last_cycle": text_sensor.text_sensor_schema(device_class=DEVICE_CLASS_TIMESTAMP),
    "last_cycle_result": text_sensor.text_sensor_schema(
        icon="mdi:check-circle-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
    "hopper_status": text_sensor.text_sensor_schema(icon="mdi:cup"),
    "mainboard": text_sensor.text_sensor_schema(
        icon="mdi:chip", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    ),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {cv.Optional(key): schema for key, schema in SENSORS.items()}
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key in SENSORS:
        if conf := config.get(key):
            var = await text_sensor.new_text_sensor(conf)
            cg.add(getattr(hub, f"set_{key}")(var))
