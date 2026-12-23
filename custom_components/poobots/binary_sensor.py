"""Binary sensor entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import RobotState

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PoobotsBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Poobots binary sensor."""

    value_fn: Callable[[RobotState], bool | None]


BINARY_SENSORS: tuple[PoobotsBinarySensorDescription, ...] = (
    PoobotsBinarySensorDescription(
        key="waste_drawer_full",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda s: s.drawer_full,
    ),
    PoobotsBinarySensorDescription(
        key="cat_detected",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        value_fn=lambda s: s.cat_detected,
    ),
    PoobotsBinarySensorDescription(
        key="bonnet_removed",
        device_class=BinarySensorDeviceClass.OPENING,
        value_fn=lambda s: s.bonnet_removed,
    ),
    PoobotsBinarySensorDescription(
        key="globe_motor_fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda s: s.motor_fault,
    ),
    PoobotsBinarySensorDescription(
        key="sleep_mode_active",
        value_fn=lambda s: s.sleeping,
    ),
    PoobotsBinarySensorDescription(
        key="laser_dirty",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.laser_dirty,
    ),
    PoobotsBinarySensorDescription(
        key="hopper_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda s: s.hopper_connected,
    ),
    PoobotsBinarySensorDescription(
        key="hopper_empty",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.hopper_empty,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots binary sensors."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsBinarySensor(hub, serial, desc) for desc in BINARY_SENSORS],
    )


class PoobotsBinarySensor(PoobotsEntity, BinarySensorEntity):
    """A Poobots binary sensor."""

    entity_description: PoobotsBinarySensorDescription

    def __init__(
        self, hub: PoobotsHub, serial: str, description: PoobotsBinarySensorDescription
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        state = self._state
        return None if state is None else self.entity_description.value_fn(state)

    def _current_value(self) -> object:
        return self.is_on
