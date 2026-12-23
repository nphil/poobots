"""Poobots companion for the Litter-Robot 4 mainboard: visits, cycles, hopper, drawer, settings."""

from esphome import automation
import esphome.codegen as cg
from esphome.components import binary_sensor, switch, time
from esphome.components.litter_robot4 import (
    CONF_LITTER_ROBOT4_ID,
    LitterRobot4Component,
)
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_TIME_ID
from esphome.types import ConfigType

CODEOWNERS = ["@nphil"]
DEPENDENCIES = ["litter_robot4", "api", "network", "time"]
AUTO_LOAD = ["binary_sensor", "button", "datetime", "number", "sensor", "switch", "text_sensor"]

CONF_POOBOT_LR4_ID = "poobot_lr4_id"
CONF_AUTO_CYCLE_ID = "auto_cycle_id"
CONF_WEIGHT_DETECTED_ID = "weight_detected_id"
CONF_CURTAIN_DETECTED_ID = "curtain_detected_id"
CONF_ON_VISIT = "on_visit"
CONF_ON_CAT_CONFIRMED = "on_cat_confirmed"

poobot_lr4_ns = cg.esphome_ns.namespace("poobot_lr4")
PoobotLr4 = poobot_lr4_ns.class_(
    "PoobotLr4", cg.Component, cg.Parented.template(LitterRobot4Component)
)

HUB_SCHEMA = cv.Schema({cv.GenerateID(CONF_POOBOT_LR4_ID): cv.use_id(PoobotLr4)})

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(PoobotLr4),
        cv.GenerateID(CONF_LITTER_ROBOT4_ID): cv.use_id(LitterRobot4Component),
        cv.GenerateID(CONF_TIME_ID): cv.use_id(time.RealTimeClock),
        cv.Required(CONF_AUTO_CYCLE_ID): cv.use_id(switch.Switch),
        cv.Required(CONF_WEIGHT_DETECTED_ID): cv.use_id(binary_sensor.BinarySensor),
        cv.Required(CONF_CURTAIN_DETECTED_ID): cv.use_id(binary_sensor.BinarySensor),
        cv.Optional(CONF_ON_VISIT): automation.validate_automation({}),
        cv.Optional(CONF_ON_CAT_CONFIRMED): automation.validate_automation({}),
    }
).extend(cv.COMPONENT_SCHEMA)


async def to_code(config: ConfigType) -> None:
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await cg.register_parented(var, config[CONF_LITTER_ROBOT4_ID])
    for key, setter in (
        (CONF_TIME_ID, var.set_time),
        (CONF_AUTO_CYCLE_ID, var.set_auto_cycle),
        (CONF_WEIGHT_DETECTED_ID, var.set_weight_detected),
        (CONF_CURTAIN_DETECTED_ID, var.set_curtain_detected),
    ):
        cg.add(setter(await cg.get_variable(config[key])))
    for conf in config.get(CONF_ON_VISIT, []):
        await automation.build_callback_automation(
            var,
            "add_on_visit_callback",
            [(cg.float_, "weight"), (cg.uint32, "duration")],
            conf,
        )
    for conf in config.get(CONF_ON_CAT_CONFIRMED, []):
        await automation.build_callback_automation(
            var, "add_on_cat_confirmed_callback", [], conf
        )
