"""Scale zeroing and manual litter dispensing, both refused unless the robot is idle."""

import esphome.codegen as cg
from esphome.components import button
import esphome.config_validation as cv
from esphome.const import ENTITY_CATEGORY_CONFIG
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA, PoobotLr4, poobot_lr4_ns

DEPENDENCIES = ["poobot_lr4"]

PoobotButton = poobot_lr4_ns.class_(
    "PoobotButton", button.Button, cg.Parented.template(PoobotLr4)
)

# Key -> (icon, dispenses litter)
BUTTONS = {
    "tare_scale": ("mdi:scale-balance", False),
    "dispense_litter": ("mdi:tray-plus", True),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(key): button.button_schema(
            PoobotButton, icon=icon, entity_category=ENTITY_CATEGORY_CONFIG
        )
        for key, (icon, _) in BUTTONS.items()
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key, (_, dispense) in BUTTONS.items():
        if conf := config.get(key):
            var = await button.new_button(conf)
            await cg.register_parented(var, hub)
            cg.add(var.set_dispense(dispense))
