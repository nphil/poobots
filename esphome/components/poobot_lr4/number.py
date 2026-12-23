"""Brightness settings and the manual dispense time."""

import esphome.codegen as cg
from esphome.components import number
import esphome.config_validation as cv
from esphome.const import ENTITY_CATEGORY_CONFIG, UNIT_PERCENT, UNIT_SECOND
from esphome.types import ConfigType

from . import CONF_POOBOT_LR4_ID, HUB_SCHEMA, PoobotLr4, poobot_lr4_ns

DEPENDENCIES = ["poobot_lr4"]

PoobotNumber = poobot_lr4_ns.class_(
    "PoobotNumber", number.Number, cg.Parented.template(PoobotLr4)
)
NumberKind = poobot_lr4_ns.enum("NumberKind", is_class=True)

# Key -> (kind, icon, unit, min, max, step)
NUMBERS = {
    "night_light_brightness": (NumberKind.NIGHT_LIGHT, "mdi:lightbulb-night", UNIT_PERCENT, 0, 100, 5),
    "panel_bright_room": (NumberKind.PANEL_BRIGHT_ROOM, "mdi:brightness-7", UNIT_PERCENT, 0, 100, 5),
    "panel_dark_room": (NumberKind.PANEL_DARK_ROOM, "mdi:brightness-4", UNIT_PERCENT, 0, 100, 5),
    "panel_dims_below": (NumberKind.DIM_BELOW, "mdi:brightness-auto", UNIT_PERCENT, 1, 95, 1),
    "panel_brightens_above": (NumberKind.BRIGHTEN_ABOVE, "mdi:brightness-auto", UNIT_PERCENT, 6, 100, 1),
    "dispense_time": (NumberKind.DISPENSE_TIME, "mdi:timer-sand", UNIT_SECOND, 1, 20, 1),
}

CONFIG_SCHEMA = HUB_SCHEMA.extend(
    {
        cv.Optional(key): number.number_schema(
            PoobotNumber,
            icon=icon,
            unit_of_measurement=unit,
            entity_category=ENTITY_CATEGORY_CONFIG,
        )
        for key, (_, icon, unit, _, _, _) in NUMBERS.items()
    }
)


async def to_code(config: ConfigType) -> None:
    hub = await cg.get_variable(config[CONF_POOBOT_LR4_ID])
    for key, (kind, _, _, low, high, step) in NUMBERS.items():
        if conf := config.get(key):
            var = await number.new_number(conf, min_value=low, max_value=high, step=step)
            await cg.register_parented(var, hub)
            cg.add(var.set_kind(kind))
            cg.add(hub.set_number(kind, var))
