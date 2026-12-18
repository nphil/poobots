"""Sensor entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfMass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import PoobotsEntity, async_setup_device_platform, get_device_value

if TYPE_CHECKING:
    from .hub import PoobotsHub


@dataclass(frozen=True, kw_only=True)
class PoobotsSensorDescription(SensorEntityDescription):
    """Describes a Poobots sensor entity."""

    value_keys: tuple[str, ...]
    round_digits: int | None = None
    as_int: bool = False


SENSORS: tuple[PoobotsSensorDescription, ...] = (
    PoobotsSensorDescription(
        key="status",
        name="Status",
        icon="mdi:cat",
        value_keys=("status", "robot_status", "robotStatus"),
    ),
    PoobotsSensorDescription(
        key="waste_drawer_level",
        name="Waste Drawer Level",
        icon="mdi:delete-variant",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_keys=("waste_drawer_level", "dfi_level_percent", "DFILevelPercent"),
        as_int=True,
    ),
    PoobotsSensorDescription(
        key="litter_level",
        name="Litter Level",
        icon="mdi:layers-triple",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_keys=("litter_level", "litter_level_percent", "litterLevel"),
        as_int=True,
    ),
    PoobotsSensorDescription(
        key="last_cat_weight",
        name="Last Cat Weight",
        icon="mdi:scale",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.POUNDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_keys=("last_cat_weight", "cat_weight", "pet_weight", "catWeight"),
        round_digits=2,
    ),
    PoobotsSensorDescription(
        key="clean_cycles",
        name="Clean Cycles",
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_keys=("clean_cycles", "clean_cycle_count", "total_cycles", "odometerCleanCycles"),
        as_int=True,
    ),
    PoobotsSensorDescription(
        key="wifi_signal",
        name="Wi-Fi Signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_keys=("wifi_rssi", "rssi", "wifi_signal", "wifiRssi"),
        as_int=True,
    ),
    PoobotsSensorDescription(
        key="hopper_level",
        name="Hopper Level",
        icon="mdi:tray-full",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_keys=("hopper_level", "hopper_fill", "hopperLevel"),
        as_int=True,
    ),
    PoobotsSensorDescription(
        key="hopper_status",
        name="Hopper Status",
        icon="mdi:tray-arrow-down",
        value_keys=("hopper_status", "hopperStatus"),
    ),
    PoobotsSensorDescription(
        key="esp_firmware",
        name="ESP Firmware",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_keys=("esp_firmware", "esp_version", "espFirmware"),
    ),
    PoobotsSensorDescription(
        key="mainboard_firmware",
        name="Mainboard Firmware",
        icon="mdi:memory",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_keys=(
            "mainboard_firmware",
            "mainboard_version",
            "pic_version",
            "stm32_version",
            "picFirmware",
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots sensor entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsSensor(hub, serial, desc) for desc in SENSORS],
    )


class PoobotsSensor(PoobotsEntity, SensorEntity):
    """Representation of a Poobots telemetry sensor."""

    entity_description: PoobotsSensorDescription

    def __init__(
        self,
        hub: PoobotsHub,
        serial: str,
        description: PoobotsSensorDescription,
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        val = get_device_value(self.device, *self.entity_description.value_keys)
        if val is None:
            return None
        if self.entity_description.as_int:
            try:
                return int(round(float(val)))
            except (TypeError, ValueError):
                return None
        if self.entity_description.round_digits is not None:
            try:
                return round(float(val), self.entity_description.round_digits)
            except (TypeError, ValueError):
                return None
        return val
