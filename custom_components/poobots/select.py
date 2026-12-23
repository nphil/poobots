"""Select entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import MACRO_REQUEST_STATE, REG_NIGHT_LIGHT_MODE
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import NIGHT_LIGHT_MODES, build_register_write

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots selects."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsNightLightModeSelect(hub, serial)],
    )


class PoobotsNightLightModeSelect(PoobotsEntity, SelectEntity):
    """Globe night light mode."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hub: PoobotsHub, serial: str) -> None:
        super().__init__(hub, serial, "night_light_mode")
        self._attr_options = list(NIGHT_LIGHT_MODES)

    @property
    def current_option(self) -> str | None:
        state = self._state
        return None if state is None else state.night_light_mode

    def _current_value(self) -> object:
        return self.current_option

    async def async_select_option(self, option: str) -> None:
        # Home Assistant rejects options outside `_attr_options` before this runs.
        await self._async_send(
            (
                build_register_write(REG_NIGHT_LIGHT_MODE, NIGHT_LIGHT_MODES.index(option)),
                MACRO_REQUEST_STATE,
            )
        )
