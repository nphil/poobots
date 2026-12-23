"""Number entities for Poobots (stock-firmware path)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    CLEAN_CYCLE_WAIT_MAX,
    CLEAN_CYCLE_WAIT_MIN,
    DOMAIN,
    MACRO_REQUEST_STATE,
    REG_CLEAN_CYCLE_WAIT,
    REG_NIGHT_LIGHT_BRIGHTNESS,
    REG_PANEL_BRIGHTNESS,
)
from .entity import PoobotsEntity, async_setup_device_platform
from .hub import PoobotsConfigEntry, PoobotsHub
from .protocol import RobotState, build_register_read, build_register_write

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class PoobotsNumberDescription(NumberEntityDescription):
    """Describes a writable numeric setting."""

    value_fn: Callable[[RobotState], int | None]
    register: int


@dataclass(frozen=True, kw_only=True)
class PoobotsPanelDescription(PoobotsNumberDescription):
    """One half of the panel brightness register (bright room / dark room)."""

    bright_room: bool


def _percent(key: str, value_fn: Callable[[RobotState], int | None], register: int) -> PoobotsNumberDescription:
    return PoobotsNumberDescription(
        key=key,
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        mode=NumberMode.SLIDER,
        value_fn=value_fn,
        register=register,
    )


NUMBERS: tuple[PoobotsNumberDescription, ...] = (
    _percent("night_light_brightness", lambda s: s.night_light_brightness, REG_NIGHT_LIGHT_BRIGHTNESS),
    # "panel_brightness" keeps its original meaning: the dim level used in a dark room.
    PoobotsPanelDescription(
        key="panel_brightness",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda s: s.panel_brightness_dark,
        register=REG_PANEL_BRIGHTNESS,
        bright_room=False,
    ),
    PoobotsPanelDescription(
        key="panel_brightness_bright_room",
        entity_category=EntityCategory.CONFIG,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda s: s.panel_brightness_bright,
        register=REG_PANEL_BRIGHTNESS,
        bright_room=True,
    ),
    PoobotsNumberDescription(
        key="clean_cycle_wait_time",
        entity_category=EntityCategory.CONFIG,
        device_class=NumberDeviceClass.DURATION,
        native_min_value=CLEAN_CYCLE_WAIT_MIN,
        native_max_value=CLEAN_CYCLE_WAIT_MAX,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        mode=NumberMode.BOX,
        value_fn=lambda s: s.wait_time,
        register=REG_CLEAN_CYCLE_WAIT,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Poobots numbers."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [
            PoobotsPanelNumber(hub, serial, desc)
            if isinstance(desc, PoobotsPanelDescription)
            else PoobotsNumber(hub, serial, desc)
            for desc in NUMBERS
        ],
    )


class PoobotsNumber(PoobotsEntity, NumberEntity):
    """A Poobots writable numeric setting."""

    entity_description: PoobotsNumberDescription

    def __init__(
        self, hub: PoobotsHub, serial: str, description: PoobotsNumberDescription
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int | None:
        state = self._state
        return None if state is None else self.entity_description.value_fn(state)

    def _current_value(self) -> object:
        return self.native_value

    async def async_set_native_value(self, value: float) -> None:
        # Home Assistant has already enforced the min/max of this entity.
        register = self.entity_description.register
        await self._async_send(
            (build_register_write(register, round(value)), MACRO_REQUEST_STATE)
        )


class PoobotsPanelNumber(PoobotsNumber):
    """Panel brightness: one register holds both halves, so both must be written."""

    entity_description: PoobotsPanelDescription

    async def async_set_native_value(self, value: float) -> None:
        state = self._state
        bright_room = self.entity_description.bright_room
        other = None
        if state is not None:
            other = state.panel_brightness_dark if bright_room else state.panel_brightness_bright
        if state is None or other is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="panel_brightness_unknown"
            )
        level = round(value)
        previous = (state.panel_brightness_bright, state.panel_brightness_dark)
        bright, dark = (level, other) if bright_room else (other, level)
        # Set before sending: a second change must build on this one.
        state.panel_brightness_bright, state.panel_brightness_dark = bright, dark
        try:
            await self._async_send(
                (
                    build_register_write(REG_PANEL_BRIGHTNESS, bright << 8 | dark),
                    MACRO_REQUEST_STATE,
                    build_register_read(REG_PANEL_BRIGHTNESS),
                )
            )
        except HomeAssistantError:
            state.panel_brightness_bright, state.panel_brightness_dark = previous
            raise
        self.async_write_ha_state()
