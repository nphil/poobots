"""Binary sensors: the stock-firmware robot's, and what the diary has to warn about."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .diary import Diary
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import RobotState
from .visits import Box, Cat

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
    diary = entry.runtime_data.diary
    for cat in diary.cats.values():
        async_add_entities([UnusualVisits(diary, cat)], config_subentry_id=cat.id)
    devices = dr.async_get(hass)
    for box in diary.boxes.values():
        if device := devices.async_get(box.device_id):
            async_add_entities(
                [RecurringFault(diary, box, device)], config_subentry_id=box.id
            )


def _iso(at: int) -> str:
    return dt_util.utc_from_timestamp(at / 1000).isoformat()


class _DiaryProblem(BinarySensorEntity):
    """A warning worked out from the diary."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, diary: Diary, unique_id: str, key: str) -> None:
        self._diary = diary
        self._attr_unique_id = f"{unique_id}_{key}"
        self._attr_translation_key = key

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._diary.async_listen(self._update))

    @callback
    def _update(self) -> None:
        self.async_write_ha_state()


class UnusualVisits(_DiaryProblem):
    """A cat goes far more often than it should, or not at all."""

    def __init__(self, diary: Diary, cat: Cat) -> None:
        super().__init__(diary, cat.id, "unusual_visits")
        self._cat_id = cat.id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"cat_{cat.id}")},
            entry_type=DeviceEntryType.SERVICE,
            name=cat.name,
            manufacturer="Poobots",
            model="Cat",
        )

    @property
    def is_on(self) -> bool:
        return self._diary.habits[self._cat_id]["alarm"] is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        habit = self._diary.habits[self._cat_id]
        alarm, usual = habit["alarm"] or {}, habit["usual"]
        return {
            "reason": alarm.get("reason"),
            "visits": alarm.get("visits"),
            "hours": alarm.get("hours"),
            "level": alarm.get("level"),
            "since": _iso(alarm["since"]) if alarm else None,
            "usual": f"{usual[0]} to {usual[1]}" if usual else None,
        }


class RecurringFault(_DiaryProblem):
    """The same fault keeps coming back during the robot's cleans."""

    def __init__(self, diary: Diary, box: Box, device: dr.AnyDeviceEntry) -> None:
        super().__init__(diary, box.id, "recurring_fault")
        self._box_id = box.id
        # The robot belongs to another integration: link to its device, do not make one.
        self.device_entry = device

    @property
    def is_on(self) -> bool:
        return self._diary.trouble[self._box_id] is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        trouble = self._diary.trouble[self._box_id] or {}
        return {
            "fault": trouble.get("kind"),
            "cleans": trouble.get("cleans"),
            "of": trouble.get("of"),
            "tries": trouble.get("tries"),
            "level": trouble.get("level"),
            "since": _iso(trouble["since"]) if trouble else None,
        }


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
