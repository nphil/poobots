"""Set up a real Poobots hub inside the test Home Assistant instance."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import DOMAIN
from custom_components.poobots.hub import PoobotsHub
from custom_components.poobots.mqtt_server import PoobotsDevice
from custom_components.poobots.protocol import parse_mqtt_publish
from tests.conftest import generate_test_amazon_chain

BROKER_HOST = "broker.example.com"
SERIAL = "LR4S000001"


async def async_install_test_cert(hass: HomeAssistant, days_valid: int = 90) -> None:
    fullchain, key, _ = generate_test_amazon_chain(BROKER_HOST, days_valid=days_valid)
    store = PoobotsCertStore.from_hass(hass)
    await store.async_load()
    await store.async_install_manual_cert(BROKER_HOST, fullchain, key)


def entry_data(cert_mode: str = "manual", mqtt_port: int = 0) -> dict[str, Any]:
    return {
        "cert_mode": cert_mode,
        "broker_host": "" if cert_mode == "esphome_only" else BROKER_HOST,
        "mqtt_port": mqtt_port,
        "ota_https_port": 8443,
        "hub_ready": True,
    }


async def async_setup_hub(
    hass: HomeAssistant, *, cert_mode: str = "manual", cert: bool = True
) -> MockConfigEntry:
    if cert and cert_mode != "esphome_only":
        await async_install_test_cert(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, title="Poobots", data=entry_data(cert_mode)
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


class FakeSession:
    """Stands in for a robot's MQTT connection and records what would be sent."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.writer = MagicMock()

    async def send(self, packet: bytes) -> None:
        length_bytes = 1
        while packet[length_bytes] & 0x80:
            length_bytes += 1
        topic, _qos, _pid, payload = parse_mqtt_publish(
            packet[0] & 0x0F, packet[1 + length_bytes :]
        )
        self.published.append((topic, json.loads(payload)))

    @property
    def commands(self) -> list[str]:
        return [cmd for _topic, body in self.published for cmd in body.get("data", [])]


def connect_robot(hub: PoobotsHub, serial: str = SERIAL) -> tuple[PoobotsDevice, FakeSession]:
    dev = hub.broker.seed_device(serial)
    session = FakeSession()
    dev.session = session  # type: ignore[assignment]
    dev.connected = True
    hub.broker._notify_state(dev)
    return dev, session
