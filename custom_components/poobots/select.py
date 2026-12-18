"""Select entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import MACRO_REQUEST_STATE, REG_NIGHT_LIGHT_MODE
from .entity import (
    PoobotsEntity,
    async_setup_device_platform,
    encode_write_command,
    get_device_value,
)

if TYPE_CHECKING:
    from .hub import PoobotsHub

NIGHT_LIGHT_OPTION_TO_CODE: dict[str, int] = {
    "Off": 0,
    "On": 1,
    "Auto": 2,
}
NIGHT_LIGHT_CODE_TO_OPTION: dict[int, str] = {
    code: label for label, code in NIGHT_LIGHT_OPTION_TO_CODE.items()
}
NIGHT_LIGHT_STR_ALIASES: dict[str, str] = {
    "off": "Off",
    "on": "On",
    "auto": "Auto",
    "0": "Off",
    "1": "On",
    "2": "Auto",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots select entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsNightLightModeSelect(hub, serial)],
    )


class PoobotsNightLightModeSelect(PoobotsEntity, SelectEntity):
    """Select entity for the Litter-Robot 4 globe night light mode."""

    _attr_name = "Night Light Mode"
    _attr_icon = "mdi:lightbulb-night"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(NIGHT_LIGHT_OPTION_TO_CODE.keys())

    def __init__(self, hub: PoobotsHub, serial: str) -> None:
        super().__init__(hub, serial, "night_light_mode")

    @property
    def current_option(self) -> str | None:
        val = get_device_value(self.device, "night_light_mode", "globeLightMode", "night_light")
        if val is None:
            return None
        if isinstance(val, int) and val in NIGHT_LIGHT_CODE_TO_OPTION:
            return NIGHT_LIGHT_CODE_TO_OPTION[val]
        return NIGHT_LIGHT_STR_ALIASES.get(str(val).strip().lower())

    async def async_select_option(self, option: str) -> None:
        if option not in NIGHT_LIGHT_OPTION_TO_CODE:
            raise ValueError(f"Unsupported night light mode: {option}")
        cmd = encode_write_command(REG_NIGHT_LIGHT_MODE, NIGHT_LIGHT_OPTION_TO_CODE[option])
        await self._async_send_commands([cmd, MACRO_REQUEST_STATE])
