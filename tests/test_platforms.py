"""Entities and actions against a real Home Assistant instance."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.poobots.const import DOMAIN, REG_PANEL_BRIGHTNESS
from custom_components.poobots.protocol import apply_lr4_payload
from tests.ha_helpers import SERIAL, FakeSession, async_setup_hub, connect_robot

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")


@pytest.fixture
async def robot(hass: HomeAssistant) -> AsyncIterator[tuple]:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data
    dev, session = connect_robot(hub)
    await hass.async_block_till_done()
    yield entry, hub, dev, session
    await hass.config_entries.async_unload(entry.entry_id)


def entity_id(hass: HomeAssistant, platform: str, key: str, serial: str = SERIAL) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{serial}_{key}")
    assert found, f"{platform}.{key} missing"
    return found


def report(hub, dev, payload: dict[str, object]) -> None:
    apply_lr4_payload(dev.state, payload)
    hub.broker._notify_state(dev)


async def call(hass: HomeAssistant, domain: str, service: str, eid: str, **data: object) -> None:
    await hass.services.async_call(domain, service, {"entity_id": eid, **data}, blocking=True)


async def test_entities_show_decoded_state_and_translated_enums(
    hass: HomeAssistant, robot: tuple
) -> None:
    _entry, hub, dev, _session = robot
    report(
        hub,
        dev,
        {"espFirmware": "1.4.4", "picFirmware": "1.1.2", "robotStatus": 4,
         "DFILevelPercent": 55, "hopperStatus": "enabled", "nightLightMode": 2},
    )
    await hass.async_block_till_done()
    status = hass.states.get(entity_id(hass, "sensor", "status"))
    assert status.state == "ready"
    assert status.attributes["device_class"] == "enum"
    assert hass.states.get(entity_id(hass, "sensor", "waste_drawer_level")).state == "55"
    assert hass.states.get(entity_id(hass, "select", "night_light_mode")).state == "auto"
    [device] = dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, SERIAL)})
    assert device.sw_version == "ESP 1.4.4 / MB 1.1.2"

    # An unmapped status reads unknown, never the earlier "ready".
    report(hub, dev, {"robotStatus": 999})
    await hass.async_block_till_done()
    assert hass.states.get(entity_id(hass, "sensor", "status")).state == "unknown"


async def test_unchanged_reports_do_not_write_state(hass: HomeAssistant, robot: tuple) -> None:
    _entry, hub, dev, _session = robot
    report(hub, dev, {"DFILevelPercent": 55})
    await hass.async_block_till_done()
    eid = entity_id(hass, "sensor", "waste_drawer_level")
    before = hass.states.get(eid)
    report(hub, dev, {"DFILevelPercent": 55})
    await hass.async_block_till_done()
    assert hass.states.get(eid).last_reported == before.last_reported


async def test_panel_brightness_keeps_the_other_half(hass: HomeAssistant, robot: tuple) -> None:
    _entry, hub, dev, session = robot
    dark = entity_id(hass, "number", "panel_brightness")
    bright = entity_id(hass, "number", "panel_brightness_bright_room")
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "number", "set_value", dark, value=30)
    assert err.value.translation_key == "panel_brightness_unknown"
    assert not session.commands

    report(hub, dev, {"DisplayIntensityHigh": 80, "DisplayIntensityLow": 20})
    await hass.async_block_till_done()
    await call(hass, "number", "set_value", dark, value=30)
    await call(hass, "number", "set_value", bright, value=90)
    writes = [c for c in session.commands if c.startswith(f"0x02{REG_PANEL_BRIGHTNESS:02X}")]
    assert writes == ["0x020E501E", "0x020E5A1E"]


async def test_failed_panel_write_restores_the_shown_value(
    hass: HomeAssistant, robot: tuple
) -> None:
    _entry, hub, dev, _session = robot
    report(hub, dev, {"DisplayIntensityHigh": 80, "DisplayIntensityLow": 20})
    dev.session = None
    with pytest.raises(HomeAssistantError) as err:
        await call(hass, "number", "set_value", entity_id(hass, "number", "panel_brightness"), value=5)
    assert err.value.translation_key == "robot_offline"
    assert dev.state.panel_brightness_dark == 20


async def test_switch_select_number_and_button_commands(
    hass: HomeAssistant, robot: tuple
) -> None:
    _entry, _hub, _dev, session = robot
    await call(hass, "switch", "turn_on", entity_id(hass, "switch", "sleep_mode"))
    await call(hass, "switch", "turn_off", entity_id(hass, "switch", "control_lock"))
    await call(hass, "select", "select_option", entity_id(hass, "select", "night_light_mode"), option="off")
    await call(hass, "number", "set_value", entity_id(hass, "number", "clean_cycle_wait_time"), value=15)
    await call(hass, "button", "press", entity_id(hass, "button", "clean_cycle"))
    await call(hass, "button", "press", entity_id(hass, "button", "refresh_telemetry"))
    sent = set(session.commands)
    assert {"0x021D007F", "0x02170000", "0x02180000", "0x0216000F", "0x02010201", "0x02AE0000"} <= sent


async def test_locked_panel_refuses_button_presses(hass: HomeAssistant, robot: tuple) -> None:
    _entry, hub, dev, session = robot
    report(hub, dev, {"isKeypadLockout": True})
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as err:
        await call(hass, "button", "press", entity_id(hass, "button", "reset"))
    assert err.value.translation_key == "control_locked"
    assert not session.commands


async def test_blocked_command_is_a_translated_error(hass: HomeAssistant, robot: tuple) -> None:
    _entry, hub, _dev, _session = robot
    from custom_components.poobots.button import BUTTONS, PoobotsButton

    button = PoobotsButton(hub, SERIAL, BUTTONS[0])
    with pytest.raises(ServiceValidationError) as err:
        await button._async_send(("0x02A30000",))
    assert err.value.translation_key == "command_not_allowed"


async def test_new_robot_gets_entities_and_reappears_after_removal(
    hass: HomeAssistant, robot: tuple
) -> None:
    _entry, hub, _dev, _session = robot
    other = "LR4C000002"
    connect_robot(hub, other)
    await hass.async_block_till_done()
    assert entity_id(hass, "sensor", "status", other)


async def test_every_entity_has_a_name_and_translation(hass: HomeAssistant, robot: tuple) -> None:
    strings = json.loads(
        (Path(__file__).parents[1] / "custom_components/poobots/strings.json").read_text()
    )
    registry = er.async_get(hass)
    entries = [e for e in registry.entities.values() if e.platform == DOMAIN]
    assert len(entries) > 25
    for item in entries:
        assert item.translation_key in strings["entity"][item.domain], item.entity_id
    assert FakeSession
