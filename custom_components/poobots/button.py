"""Button entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CMD_CLEAN_CYCLE, CMD_EMPTY_CYCLE, CMD_RESET, DOMAIN, REFRESH_COMMANDS
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class PoobotsButtonDescription(ButtonEntityDescription):
    """Describes a Poobots action button."""

    commands: tuple[str, ...]
    panel_button: bool = True


BUTTONS: tuple[PoobotsButtonDescription, ...] = (
    PoobotsButtonDescription(key="clean_cycle", commands=(CMD_CLEAN_CYCLE,)),
    PoobotsButtonDescription(key="reset", commands=(CMD_RESET,)),
    PoobotsButtonDescription(key="empty_cycle", commands=(CMD_EMPTY_CYCLE,)),
    PoobotsButtonDescription(
        key="refresh_telemetry",
        entity_category=EntityCategory.DIAGNOSTIC,
        commands=REFRESH_COMMANDS,
        panel_button=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots buttons."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsButton(hub, serial, desc) for desc in BUTTONS],
    )


class PoobotsButton(PoobotsEntity, ButtonEntity):
    """A Poobots action button."""

    entity_description: PoobotsButtonDescription

    def __init__(
        self, hub: PoobotsHub, serial: str, description: PoobotsButtonDescription
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        state = self._state
        # A locked control panel ignores button presses without telling anyone.
        if self.entity_description.panel_button and state is not None and state.control_lock:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="control_locked"
            )
        await self._async_send(self.entity_description.commands)
