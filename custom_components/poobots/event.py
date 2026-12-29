"""One "Visit" event per litter box, on the robot's own device."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .diary import Diary
from .hub import PoobotsConfigEntry
from .visits import Box


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    diary = entry.runtime_data.diary
    devices = dr.async_get(hass)
    for box in diary.boxes.values():
        if device := devices.async_get(box.device_id):
            async_add_entities(
                [VisitEvent(diary, box, device)], config_subentry_id=box.id
            )


class VisitEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "visit"

    def __init__(self, diary: Diary, box: Box, device: dr.AnyDeviceEntry) -> None:
        self._attr_event_types = ["visit"]
        self._diary = diary
        self._box_id = box.id
        self._attr_unique_id = f"{box.id}_visit"
        # The robot belongs to another integration: link to its device, do not make one.
        self.device_entry = device

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._diary.async_listen_visits(self._box_id, self._visit))

    @callback
    def _visit(self, visit: dict[str, Any]) -> None:
        self._trigger_event("visit", visit)
        self.async_write_ha_state()
