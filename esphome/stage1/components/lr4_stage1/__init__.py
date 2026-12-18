import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_PORT

CONF_TOKEN = "token"

lr4_stage1_ns = cg.esphome_ns.namespace("lr4_stage1")
Lr4Stage1Component = lr4_stage1_ns.class_("Lr4Stage1Component", cg.Component)

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(Lr4Stage1Component),
        cv.Optional(CONF_PORT, default=8099): cv.port,
        cv.Required(CONF_TOKEN): cv.All(cv.string_strict, cv.Length(min=16)),
    }
).extend(cv.COMPONENT_SCHEMA)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_port(config[CONF_PORT]))
    cg.add(var.set_token(config[CONF_TOKEN]))
