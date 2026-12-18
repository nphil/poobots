"""Button entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CMD_CLEAN_CYCLE,
    CMD_EMPTY_CYCLE,
    CMD_RESET,
    MACRO_REQUEST_RSSI,
    MACRO_REQUEST_STATE,
    MACRO_REQUEST_VERSIONS,
)
from .entity import PoobotsEntity, async_setup_device_platform

if TYPE_CHECKING:
    from .hub import PoobotsHub


@dataclass(frozen=True, kw_only=True)
class PoobotsButtonDescription(ButtonEntityDescription):
    """Describes a Poobots action button."""

    commands: tuple[str, ...]


BUTTONS: tuple[PoobotsButtonDescription, ...] = (
    PoobotsButtonDescription(
        key="clean_cycle",
        name="Clean Cycle",
        icon="mdi:rotate-right",
        commands=(CMD_CLEAN_CYCLE,),
    ),
    PoobotsButtonDescription(
        key="reset",
        name="Reset",
        icon="mdi:restart",
        commands=(CMD_RESET,),
    ),
    PoobotsButtonDescription(
        key="empty_cycle",
        name="Empty Cycle",
        icon="mdi:delete-empty",
        commands=(CMD_EMPTY_CYCLE,),
    ),
    PoobotsButtonDescription(
        key="refresh_telemetry",
        name="Refresh Telemetry",
        icon="mdi:refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
        commands=(MACRO_REQUEST_STATE, MACRO_REQUEST_VERSIONS, MACRO_REQUEST_RSSI),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots button entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsButton(hub, serial, desc) for desc in BUTTONS],
    )


class PoobotsButton(PoobotsEntity, ButtonEntity):
    """Representation of a Poobots action button."""

    entity_description: PoobotsButtonDescription

    def __init__(
        self,
        hub: PoobotsHub,
        serial: str,
        description: PoobotsButtonDescription,
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        await self._async_send_commands(list(self.entity_description.commands))
