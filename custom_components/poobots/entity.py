"""Base entity shared by the Poobots platforms."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .mqtt_server import PoobotsDevice
from .protocol import RobotState, UnsafeOpcodeError

if TYPE_CHECKING:
    from .hub import PoobotsConfigEntry, PoobotsHub


def software_version(state: RobotState) -> str | None:
    """Device registry version string from the two firmware versions."""
    parts = []
    if state.esp_version:
        parts.append(f"ESP {state.esp_version}")
    if state.mainboard_version:
        parts.append(f"MB {state.mainboard_version}")
    return " / ".join(parts) or None


@callback
def async_setup_device_platform(
    entry: PoobotsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[PoobotsHub, str], Sequence[Entity]],
) -> None:
    """Add entities for known robots now and for new ones as they connect."""
    hub = entry.runtime_data
    known: set[str] = set()

    @callback
    def _sync(_dev: PoobotsDevice | None = None) -> None:
        # A removed robot that comes back must get its entities again.
        known.intersection_update(hub.broker.devices)
        new = [serial for serial in hub.broker.devices if serial not in known]
        if new:
            known.update(new)
            async_add_entities(entity for serial in new for entity in factory(hub, serial))

    _sync()
    entry.async_on_unload(hub.broker.register_listener(_sync))


class PoobotsEntity(Entity):
    """Entity bound to one Litter-Robot 4 serial; written only when it changes."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: PoobotsHub, serial: str, key: str) -> None:
        self._hub = hub
        self._serial = serial
        self._attr_translation_key = key
        self._attr_unique_id = f"{serial}_{key}"
        dev = hub.broker.devices.get(serial)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            manufacturer="Whisker",
            model="Litter-Robot 4",
            name=f"Litter-Robot 4 ({serial[-4:]})",
            serial_number=serial,
            sw_version=software_version(dev.state) if dev else None,
        )
        self._written: tuple[bool, object] | None = None

    @property
    def _device(self) -> PoobotsDevice | None:
        return self._hub.broker.devices.get(self._serial)

    @property
    def _state(self) -> RobotState | None:
        dev = self._device
        return None if dev is None else dev.state

    @property
    def available(self) -> bool:
        dev = self._device
        return dev is not None and dev.reachable

    def _current_value(self) -> object:
        """The value this entity shows, used to skip unchanged state writes."""
        return None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._written = (self.available, self._current_value())
        self.async_on_remove(self._hub.broker.register_listener(self._handle_update))

    @callback
    def _handle_update(self, dev: PoobotsDevice) -> None:
        if dev.serial != self._serial:
            return
        current = (self.available, self._current_value())
        if current != self._written:
            self._written = current
            self.async_write_ha_state()

    async def _async_send(self, commands: Sequence[str]) -> None:
        try:
            await self._hub.broker.async_send_commands(self._serial, commands)
        except UnsafeOpcodeError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="command_not_allowed"
            ) from err
        except ConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="robot_offline",
                translation_placeholders={"robots": f"…{self._serial[-4:]}"},
            ) from err
