"""Switch entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    MACRO_REQUEST_STATE,
    REG_CONTROL_LOCK,
    REG_HOPPER_ENABLE,
    REG_SLEEP_SCHEDULE,
    REG_USB_PORT_POWER,
    SLEEP_ALL_DAYS,
)
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import RobotState, build_register_read, build_register_write

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class PoobotsSwitchDescription(SwitchEntityDescription):
    """Describes a writable toggle."""

    register: int
    value_fn: Callable[[RobotState], bool | None]
    on_value: int = 1


SWITCHES: tuple[PoobotsSwitchDescription, ...] = (
    PoobotsSwitchDescription(
        key="control_lock",
        entity_category=EntityCategory.CONFIG,
        register=REG_CONTROL_LOCK,
        value_fn=lambda s: s.control_lock,
    ),
    PoobotsSwitchDescription(
        key="sleep_mode",
        entity_category=EntityCategory.CONFIG,
        register=REG_SLEEP_SCHEDULE,
        value_fn=lambda s: s.sleep_schedule,
        on_value=SLEEP_ALL_DAYS,
    ),
    PoobotsSwitchDescription(
        key="litter_hopper",
        entity_category=EntityCategory.CONFIG,
        register=REG_HOPPER_ENABLE,
        value_fn=lambda s: s.hopper_enabled,
    ),
    PoobotsSwitchDescription(
        key="usb_port_power",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        register=REG_USB_PORT_POWER,
        value_fn=lambda s: s.usb_port_power,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots switches."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsSwitch(hub, serial, desc) for desc in SWITCHES],
    )


class PoobotsSwitch(PoobotsEntity, SwitchEntity):
    """A Poobots writable toggle."""

    entity_description: PoobotsSwitchDescription

    def __init__(
        self, hub: PoobotsHub, serial: str, description: PoobotsSwitchDescription
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        state = self._state
        return None if state is None else self.entity_description.value_fn(state)

    def _current_value(self) -> object:
        return self.is_on

    async def _async_write(self, value: int) -> None:
        register = self.entity_description.register
        await self._async_send(
            (
                build_register_write(register, value),
                MACRO_REQUEST_STATE,
                build_register_read(register),
            )
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_write(self.entity_description.on_value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_write(0)
