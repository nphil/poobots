"""Sensor entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfMass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .diary import Diary
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import HOPPER_OPTIONS, STATUS_OPTIONS, RobotState
from .visits import Cat

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PoobotsSensorDescription(SensorEntityDescription):
    """Describes a Poobots sensor."""

    value_fn: Callable[[RobotState], str | int | float | None]


SENSORS: tuple[PoobotsSensorDescription, ...] = (
    PoobotsSensorDescription(
        key="status",
        device_class=SensorDeviceClass.ENUM,
        options=list(STATUS_OPTIONS),
        value_fn=lambda s: s.status,
    ),
    PoobotsSensorDescription(
        key="waste_drawer_level",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.waste_drawer_level,
    ),
    PoobotsSensorDescription(
        key="litter_level",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.litter_level,
    ),
    PoobotsSensorDescription(
        key="last_cat_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.POUNDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda s: s.pet_weight,
    ),
    PoobotsSensorDescription(
        key="clean_cycles",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.clean_cycles,
    ),
    PoobotsSensorDescription(
        key="wifi_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.rssi,
    ),
    PoobotsSensorDescription(
        key="hopper_level",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.hopper_level,
    ),
    PoobotsSensorDescription(
        key="hopper_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(HOPPER_OPTIONS),
        value_fn=lambda s: s.hopper_status,
    ),
    PoobotsSensorDescription(
        key="esp_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.esp_version,
    ),
    PoobotsSensorDescription(
        key="mainboard_firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.mainboard_version,
    ),
)


@dataclass(frozen=True, kw_only=True)
class CatSensorDescription(SensorEntityDescription):
    """Describes a sensor of a cat, fed by the diary."""

    value_fn: Callable[[Diary, str], datetime | float | None]


CAT_SENSORS: tuple[CatSensorDescription, ...] = (
    CatSensorDescription(
        key="last_visit",
        translation_key="cat_last_visit",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=Diary.last_visit_at,
    ),
    CatSensorDescription(
        key="visits_today",
        translation_key="cat_visits_today",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=Diary.visits_today,
    ),
    CatSensorDescription(
        key="weight",
        translation_key="cat_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.POUNDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=Diary.last_weight,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots sensors."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsSensor(hub, serial, desc) for desc in SENSORS],
    )
    diary = entry.runtime_data.diary
    for cat in diary.cats.values():
        async_add_entities(
            [CatSensor(diary, cat, desc) for desc in CAT_SENSORS], config_subentry_id=cat.id
        )


class CatSensor(SensorEntity):
    """What the diary knows about one cat."""

    entity_description: CatSensorDescription
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, diary: Diary, cat: Cat, description: CatSensorDescription) -> None:
        self.entity_description = description
        self._diary = diary
        self._cat_id = cat.id
        self._attr_unique_id = f"{cat.id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"cat_{cat.id}")},
            entry_type=DeviceEntryType.SERVICE,
            name=cat.name,
            manufacturer="Poobots",
            model="Cat",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._diary.async_listen(self._update))

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | float | None:
        return self.entity_description.value_fn(self._diary, self._cat_id)


class PoobotsSensor(PoobotsEntity, SensorEntity):
    """A Poobots telemetry sensor."""

    entity_description: PoobotsSensorDescription

    def __init__(
        self, hub: PoobotsHub, serial: str, description: PoobotsSensorDescription
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | int | float | None:
        state = self._state
        return None if state is None else self.entity_description.value_fn(state)

    def _current_value(self) -> object:
        return self.native_value
