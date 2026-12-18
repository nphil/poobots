import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import text_sensor
from esphome.const import CONF_ID, CONF_PORT

AUTO_LOAD = ["text_sensor"]

CONF_TOKEN = "token"
CONF_TOKEN_SENSOR = "token_sensor"

lr4_stage1_ns = cg.esphome_ns.namespace("lr4_stage1")
Lr4Stage1Component = lr4_stage1_ns.class_("Lr4Stage1Component", cg.Component)

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(Lr4Stage1Component),
        cv.Optional(CONF_PORT, default=8099): cv.port,
        cv.Optional(CONF_TOKEN): cv.All(cv.string_strict, cv.Length(min=16)),
        cv.Optional(CONF_TOKEN_SENSOR): text_sensor.text_sensor_schema(),
    }
).extend(cv.COMPONENT_SCHEMA)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_port(config[CONF_PORT]))
    if CONF_TOKEN in config:
        cg.add(var.set_token(config[CONF_TOKEN]))
    if CONF_TOKEN_SENSOR in config:
        sens = await text_sensor.new_text_sensor(config[CONF_TOKEN_SENSOR])
        cg.add(var.set_token_sensor(sens))
