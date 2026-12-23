"""Start and end of the every-day sleep schedule."""

import esphome.codegen as cg
from esphome.components import datetime
import esphome.config_validation as cv
from esphome.const import CONF_ENTITY_CATEGORY, CONF_ICON, ENTITY_CATEGORY_CONFIG
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA, PoobotLr4, poobot_lr4_ns

DEPENDENCIES = ["poobot_lr4"]

PoobotTime = poobot_lr4_ns.class_(
    "PoobotTime", datetime.TimeEntity, cg.Parented.template(PoobotLr4)
)

# Key -> (is the wake time, setter)
TIMES = {"sleep_start": (False, "set_sleep_time"), "sleep_end": (True, "set_wake_time")}


def _schema(icon: str) -> cv.Schema:
    return datetime.time_schema(PoobotTime).extend(
        {
            cv.Optional(CONF_ICON, default=icon): cv.icon,
            cv.Optional(CONF_ENTITY_CATEGORY, default=ENTITY_CATEGORY_CONFIG): cv.entity_category,
        }
    )


CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional("sleep_start"): _schema("mdi:weather-night"),
        cv.Optional("sleep_end"): _schema("mdi:weather-sunset-up"),
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key, (is_wake, setter) in TIMES.items():
        if conf := config.get(key):
            var = await datetime.new_datetime(conf)
            await cg.register_parented(var, hub)
            cg.add(var.set_wake(is_wake))
            cg.add(getattr(hub, setter)(var))
