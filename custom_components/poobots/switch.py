"""Switch entities for Poobots (Option A local MQTT)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    MACRO_REQUEST_STATE,
    REG_CONTROL_LOCK,
    REG_HOPPER_ENABLE,
    REG_SLEEP_MODE,
    REG_USB_PORT_POWER,
)
from .entity import (
    PoobotsEntity,
    async_setup_device_platform,
    coerce_bool,
    encode_write_command,
    get_device_value,
)

if TYPE_CHECKING:
    from .hub import PoobotsHub


@dataclass(frozen=True, kw_only=True)
class PoobotsSwitchDescription(SwitchEntityDescription):
    """Describes a Poobots writable toggle switch."""

    register: int
    value_keys: tuple[str, ...]
    on_value: int = 1
    off_value: int = 0


SWITCHES: tuple[PoobotsSwitchDescription, ...] = (
    PoobotsSwitchDescription(
        key="control_lock",
        name="Control Lock",
        icon="mdi:lock",
        entity_category=EntityCategory.CONFIG,
        register=REG_CONTROL_LOCK,
        value_keys=("control_lock", "keypad_lockout", "isKeypadLockout"),
    ),
    PoobotsSwitchDescription(
        key="sleep_mode",
        name="Sleep Mode",
        icon="mdi:weather-night",
        entity_category=EntityCategory.CONFIG,
        register=REG_SLEEP_MODE,
        value_keys=("sleep_mode_enabled", "sleep_mode", "isSleepModeEnabled"),
    ),
    PoobotsSwitchDescription(
        key="litter_hopper",
        name="LitterHopper",
        icon="mdi:tray-plus",
        entity_category=EntityCategory.CONFIG,
        register=REG_HOPPER_ENABLE,
        value_keys=("hopper_enabled", "isHopperEnabled", "hopper_enable"),
    ),
    PoobotsSwitchDescription(
        key="usb_port_power",
        name="USB Port Power",
        icon="mdi:usb-port",
        entity_category=EntityCategory.CONFIG,
        register=REG_USB_PORT_POWER,
        value_keys=("usb_port_power", "usb_power", "isUSBPowerOn"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Poobots switch entities from a config entry."""
    async_setup_device_platform(
        entry,
        async_add_entities,
        lambda hub, serial: [PoobotsSwitch(hub, serial, desc) for desc in SWITCHES],
    )


class PoobotsSwitch(PoobotsEntity, SwitchEntity):
    """Representation of a Poobots writable toggle."""

    entity_description: PoobotsSwitchDescription

    def __init__(
        self,
        hub: PoobotsHub,
        serial: str,
        description: PoobotsSwitchDescription,
    ) -> None:
        super().__init__(hub, serial, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        val = get_device_value(
            self.device,
            *self.entity_description.value_keys,
            register=self.entity_description.register,
        )
        return coerce_bool(val)

    async def async_turn_on(self, **kwargs: Any) -> None:
        cmd = encode_write_command(
            self.entity_description.register, self.entity_description.on_value
        )
        await self._async_send_commands([cmd, MACRO_REQUEST_STATE])

    async def async_turn_off(self, **kwargs: Any) -> None:
        cmd = encode_write_command(
            self.entity_description.register, self.entity_description.off_value
        )
        await self._async_send_commands([cmd, MACRO_REQUEST_STATE])
