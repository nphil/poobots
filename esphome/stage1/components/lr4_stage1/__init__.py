"""Stage 1: read-only stock flash backup server that keeps the robot recoverable."""

import re

import esphome.codegen as cg
from esphome.components.esp32 import include_builtin_idf_component
import esphome.config_validation as cv
from esphome.const import CONF_DISABLED, CONF_ID, CONF_PORT
import esphome.final_validate as fv

from esphome.components import socket, text_sensor

DEPENDENCIES = ["esp32", "wifi"]
AUTO_LOAD = ["socket", "text_sensor"]

CONF_TOKEN = "token"
CONF_TOKEN_SENSOR = "token_sensor"
CONF_NO_CONNECT_ROLLBACK = "no_connect_rollback"

# The calls that would make Stage 1 permanent or destroy stock data (see lr4_stage1.cpp).
_WRAPPED_SYMBOLS = (
    "esp_ota_mark_app_valid_cancel_rollback",
    "esp_ota_resume",
    "nvs_flash_erase",
    "nvs_flash_erase_partition",
)

lr4_stage1_ns = cg.esphome_ns.namespace("lr4_stage1")
Lr4Stage1Component = lr4_stage1_ns.class_("Lr4Stage1Component", cg.Component)


def _token(value):
    # The server compares the raw query string, so only URL-safe characters work.
    value = cv.string_strict(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", value):
        raise cv.Invalid("token must be 16 to 64 characters of A-Z, a-z, 0-9, '-' or '_'")
    return value


CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(Lr4Stage1Component),
            cv.Optional(CONF_PORT, default=8099): cv.port,
            cv.Optional(CONF_TOKEN): _token,
            cv.Optional(CONF_TOKEN_SENSOR): text_sensor.text_sensor_schema(),
            cv.Optional(
                CONF_NO_CONNECT_ROLLBACK, default="30min"
            ): cv.positive_time_period_milliseconds,
        }
    ).extend(cv.COMPONENT_SCHEMA),
    socket.consume_sockets(3, "lr4_stage1"),
    socket.consume_sockets(1, "lr4_stage1", socket.SocketType.TCP_LISTEN),
    socket.consume_sockets(1, "lr4_stage1", socket.SocketType.UDP),
)


def _final_validate(config):
    full = fv.full_config.get()
    esp32 = full["esp32"]
    if esp32.get("flash_size") != "8MB":
        raise cv.Invalid("lr4_stage1 needs 'esp32: flash_size: 8MB' (the LR4S has 8 MiB of flash)")
    safe_mode = full.get("safe_mode")
    if safe_mode is None or safe_mode.get(CONF_DISABLED):
        raise cv.Invalid("safe_mode must stay enabled: without it Stage 1 cannot roll back")
    if not esp32["framework"]["advanced"].get("enable_ota_rollback"):
        raise cv.Invalid("OTA rollback must stay enabled")
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    include_builtin_idf_component("esp_http_server")
    for symbol in _WRAPPED_SYMBOLS:
        cg.add_build_flag(f"-Wl,--wrap={symbol}")
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_port(config[CONF_PORT]))
    cg.add(var.set_no_connect_rollback(config[CONF_NO_CONNECT_ROLLBACK].total_milliseconds))
    if CONF_TOKEN in config:
        cg.add(var.set_token(config[CONF_TOKEN]))
    if CONF_TOKEN_SENSOR in config:
        sens = await text_sensor.new_text_sensor(config[CONF_TOKEN_SENSOR])
        cg.add(var.set_token_sensor(sens))
