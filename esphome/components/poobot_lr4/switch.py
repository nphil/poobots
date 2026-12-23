"""USB port power and the every-day sleep schedule."""

import esphome.codegen as cg
from esphome.components import switch
import esphome.config_validation as cv
from esphome.const import ENTITY_CATEGORY_CONFIG
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA, PoobotLr4, poobot_lr4_ns

DEPENDENCIES = ["poobot_lr4"]

PoobotSwitch = poobot_lr4_ns.class_(
    "PoobotSwitch", switch.Switch, cg.Parented.template(PoobotLr4)
)

# Key -> (icon, is the sleep schedule, setter)
SWITCHES = {
    "usb_power": ("mdi:usb-port", False, "set_usb_power_switch"),
    "sleep_schedule": ("mdi:weather-night", True, "set_sleep_switch"),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(key): switch.switch_schema(
            PoobotSwitch,
            icon=icon,
            entity_category=ENTITY_CATEGORY_CONFIG,
            default_restore_mode="DISABLED",
        )
        for key, (icon, _, _) in SWITCHES.items()
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key, (_, is_sleep, setter) in SWITCHES.items():
        if conf := config.get(key):
            var = await switch.new_switch(conf)
            await cg.register_parented(var, hub)
            cg.add(var.set_sleep(is_sleep))
            cg.add(getattr(hub, setter)(var))
