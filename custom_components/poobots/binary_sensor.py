"""Binary sensor entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PoobotsEntity, async_setup_device_platform, coerce_bool, get_device_value

if TYPE_CHECKING:
    from .hub import PoobotsHub


@dataclass(frozen=True, kw_only=True)
class PoobotsBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a Poobots binary sensor entity."""

    value_keys: tuple[str, ...]


BINARY_SENSORS: tuple[PoobotsBinarySensorDescription, ...] = (
    PoobotsBinarySensorDescription(
        key="waste_drawer_full",
        name="Waste Drawer Full",
        icon="mdi:delete-alert",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_keys=("waste_drawer_full", "drawer_full", "isDFIFull"),
    ),
    PoobotsBinarySensorDescription(
        key="cat_detected",
        name="Cat Detected",
        icon="mdi:cat",
        device_class=BinarySensorDeviceClass.OCCUPANCY,
        value_keys=("cat_detected", "isCatDetected", "isWeightDetected"),
    ),
    PoobotsBinarySensorDescription(
        key="bonnet_removed",
        name="Bonnet Removed",
        icon="mdi:alert-circle-outline",
        device_class=BinarySensorDeviceClass.OPENING,
        value_keys=("bonnet_removed", "isBonnetRemoved"),
    ),
    PoobotsBinarySensorDescription(
        key="globe_motor_fault",
        name="Globe Motor Fault",
        icon="mdi:engine-off",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_keys=("globe_motor_fault", "motor_fault", "globeMotorFault"),
    ),
    PoobotsBinarySensorDescription(
        key="sleep_mode_active",
        name="Sleep Mode",
        icon="mdi:weather-night",
        value_keys=("sleep_mode_active", "sleeping", "isSleeping", "sleep_mode"),
    ),
    PoobotsBinarySensorDescription(
        key="laser_dirty",
        name="Laser Dirty",
        icon="mdi:laser-pointer",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_keys=("laser_dirty", "isLaserDirty"),
    ),
    PoobotsBinarySensorDescription(
        key="hopper_connected",
        name="Hopper Connected",
        icon="mdi:tray-full",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_keys=("hopper_connected", "isHopperConnected", "hopper"),
    ),
    PoobotsBinarySensorDescription(
        key="hopper_empty",
        name="Hopper Empty",
        icon="mdi:tray-alert",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_keys=("hopper_empty", "hopper_out_of_litter", "isHopperEmpty"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots binary sensor entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsBinarySensor(hub, serial, desc) for desc in BINARY_SENSORS],
    )


class PoobotsBinarySensor(PoobotsEntity, BinarySensorEntity):
    """Representation of a Poobots binary sensor."""

    entity_description: PoobotsBinarySensorDescription

    def __init__(
        self,
        hub: PoobotsHub,
        serial: str,
        description: PoobotsBinarySensorDescription,
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        val = get_device_value(self.device, *self.entity_description.value_keys)
        return coerce_bool(val)
