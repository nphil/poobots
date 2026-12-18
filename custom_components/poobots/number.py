"""Number entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    MACRO_REQUEST_STATE,
    REG_CLEAN_CYCLE_WAIT,
    REG_NIGHT_LIGHT_BRIGHTNESS,
    REG_PANEL_BRIGHTNESS,
)
from .entity import (
    PoobotsEntity,
    async_setup_device_platform,
    encode_write_command,
    get_device_value,
)

if TYPE_CHECKING:
    from .hub import PoobotsHub

VALID_CLEAN_WAIT_MINUTES: tuple[int, ...] = (3, 7, 15, 25, 30)


@dataclass(frozen=True, kw_only=True)
class PoobotsNumberDescription(NumberEntityDescription):
    """Describes a Poobots writable numeric register."""

    register: int
    value_keys: tuple[str, ...]
    allowed_values: tuple[int, ...] | None = None
    mode: NumberMode = NumberMode.SLIDER


NUMBERS: tuple[PoobotsNumberDescription, ...] = (
    PoobotsNumberDescription(
        key="night_light_brightness",
        name="Night Light Brightness",
        icon="mdi:brightness-6",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        register=REG_NIGHT_LIGHT_BRIGHTNESS,
        value_keys=("night_light_brightness", "nightLightBrightness"),
        mode=NumberMode.SLIDER,
    ),
    PoobotsNumberDescription(
        key="panel_brightness",
        name="Panel Brightness",
        icon="mdi:brightness-5",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        register=REG_PANEL_BRIGHTNESS,
        value_keys=("panel_brightness", "panelBrightness", "panel_brightness_high"),
        mode=NumberMode.SLIDER,
    ),
    PoobotsNumberDescription(
        key="clean_cycle_wait_time",
        name="Clean Cycle Wait Time",
        icon="mdi:timer-outline",
        entity_category=EntityCategory.CONFIG,
        native_min_value=3,
        native_max_value=30,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        register=REG_CLEAN_CYCLE_WAIT,
        value_keys=(
            "wait_time",
            "clean_cycle_wait_time",
            "clean_cycle_wait",
            "cleanCycleWaitTimeMinutes",
        ),
        allowed_values=VALID_CLEAN_WAIT_MINUTES,
        mode=NumberMode.BOX,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots number entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsNumber(hub, serial, desc) for desc in NUMBERS],
    )


class PoobotsNumber(PoobotsEntity, NumberEntity):
    """Representation of a Poobots writable numeric setting."""

    entity_description: PoobotsNumberDescription

    def __init__(
        self,
        hub: PoobotsHub,
        serial: str,
        description: PoobotsNumberDescription,
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description
        self._attr_mode = description.mode

    @property
    def native_value(self) -> float | None:
        val = get_device_value(self.device, *self.entity_description.value_keys)
        if val is None:
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        target = int(round(value))
        allowed = self.entity_description.allowed_values
        if allowed:
            target = min(allowed, key=lambda candidate: abs(candidate - target))
        else:
            min_v = int(self.entity_description.native_min_value or 0)
            max_v = int(self.entity_description.native_max_value or 100)
            target = max(min_v, min(max_v, target))
        cmd = encode_write_command(self.entity_description.register, target)
        await self._async_send_commands([cmd, MACRO_REQUEST_STATE])
