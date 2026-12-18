"""Base entity and shared helpers for Poobots (Option A local MQTT) platforms."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, UNSAFE_WRITE_OPCODES

if TYPE_CHECKING:
    from .hub import PoobotsHub


def get_device_value(
    device: Any | None,
    *keys: str,
    register: int | None = None,
    default: Any = None,
) -> Any:
    """Read a telemetry field from a PoobotsDevice, its RobotState, or raw registers."""
    if device is None:
        return default

    containers: list[Any] = [device]
    for container_attr in ("state", "telemetry", "raw_state"):
        container = (
            device.get(container_attr)
            if isinstance(device, Mapping)
            else getattr(device, container_attr, None)
        )
        if container is not None:
            containers.append(container)

    for container in containers:
        for key in keys:
            val = (
                container.get(key)
                if isinstance(container, Mapping)
                else getattr(container, key, None)
            )
            if val is not None:
                return val

    if register is not None:
        for container in containers:
            raw_regs = (
                container.get("raw_registers")
                if isinstance(container, Mapping)
                else getattr(container, "raw_registers", None)
            )
            if isinstance(raw_regs, Mapping) and register in raw_regs:
                return raw_regs[register]

    return default


def coerce_bool(value: Any) -> bool | None:
    """Convert raw LR4 telemetry values (bool, int, string) into a clean bool."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "on", "yes", "enabled", "active", "full", "connected"):
            return True
        if low in ("0", "false", "off", "no", "disabled", "inactive", "empty", "disconnected"):
            return False
    return None


def encode_write_command(register: int, value: int) -> str:
    """Format a safe 10-character LR4 MQTT register write command (0x02RRVVVV)."""
    if register in UNSAFE_WRITE_OPCODES:
        raise ValueError(f"Refusing to send safety-blocked opcode 0x{register:02X}")
    if not (0 <= register <= 0xFF):
        raise ValueError(f"Register out of range: 0x{register:X}")
    if not (0 <= value <= 0xFFFF):
        raise ValueError(f"16-bit register value out of range: {value}")
    return f"0x02{register:02X}{value:04X}"


def async_setup_device_platform(
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    entity_factory: Callable[[PoobotsHub, str], list[Entity]],
) -> None:
    """Register existing broker devices and dynamically add new ones as they connect."""
    hub: PoobotsHub | None = getattr(entry, "runtime_data", None)
    if hub is None or getattr(hub, "broker", None) is None:
        return

    broker = hub.broker
    known_serials: set[str] = set()

    def _sync_devices(*_args: Any, **_kwargs: Any) -> None:
        devices = getattr(broker, "devices", None)
        if not isinstance(devices, Mapping):
            return
        new_entities: list[Entity] = []
        for serial in list(devices.keys()):
            if serial not in known_serials:
                known_serials.add(serial)
                new_entities.extend(entity_factory(hub, serial))
        if new_entities:
            async_add_entities(new_entities)

    _sync_devices()
    unsub = broker.register_listener(_sync_devices)
    if callable(unsub):
        entry.async_on_unload(unsub)


class PoobotsEntity(Entity):
    """Base entity bound to a single Litter-Robot 4 serial on the local MQTT broker."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: PoobotsHub, serial: str, key: str) -> None:
        self._hub = hub
        self._serial = serial
        self._key = key
        self._unsub: Callable[[], None] | None = None
        self._attr_unique_id = f"{serial}_{key}"

    @property
    def device(self) -> Any | None:
        broker = getattr(self._hub, "broker", None)
        devices = getattr(broker, "devices", None) if broker is not None else None
        if isinstance(devices, Mapping):
            return devices.get(self._serial)
        return None

    @property
    def available(self) -> bool:
        dev = self.device
        if dev is None:
            return False
        return bool(getattr(dev, "reachable", False))

    @property
    def device_info(self) -> DeviceInfo:
        dev = self.device
        name = (
            get_device_value(dev, "name", "friendly_name")
            or f"Litter-Robot 4 ({self._serial[-4:]})"
        )
        esp_fw = get_device_value(dev, "esp_firmware", "esp_version", "espFirmware")
        mb_fw = get_device_value(
            dev, "mainboard_firmware", "mainboard_version", "pic_version", "stm32_version"
        )
        sw_parts: list[str] = []
        if esp_fw:
            sw_parts.append(f"ESP {esp_fw}")
        if mb_fw:
            sw_parts.append(f"MB {mb_fw}")
        sw_version = " / ".join(sw_parts) if sw_parts else None
        hw_version = get_device_value(dev, "hw_version", "hardware_version")
        return DeviceInfo(
            identifiers={(DOMAIN, self._serial)},
            manufacturer="Whisker",
            model="Litter-Robot 4",
            name=str(name),
            serial_number=self._serial,
            sw_version=sw_version,
            hw_version=str(hw_version) if hw_version else None,
        )

    def _handle_broker_update(self, *args: Any, **_kwargs: Any) -> None:
        if args:
            first = args[0]
            if isinstance(first, str) and first != self._serial:
                return
            first_serial = getattr(first, "serial", None)
            if isinstance(first_serial, str) and first_serial != self._serial:
                return
        if self.hass is not None:
            self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        broker = getattr(self._hub, "broker", None)
        if broker is not None and hasattr(broker, "register_listener"):
            unsub = broker.register_listener(self._handle_broker_update)
            if callable(unsub):
                self._unsub = unsub

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        else:
            broker = getattr(self._hub, "broker", None)
            if broker is not None and hasattr(broker, "unregister_listener"):
                broker.unregister_listener(self._handle_broker_update)
        await super().async_will_remove_from_hass()

    async def _async_send_commands(self, commands: list[str]) -> None:
        await self._hub.broker.async_send_commands(self._serial, commands)
