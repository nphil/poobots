"""Entry setup, unload, actions, repair issues and card registration."""

from __future__ import annotations

import socket
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.poobots import async_remove_config_entry_device
from custom_components.poobots.acme import CertProvisionError
from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import CARD_RESOURCE_URL, DOMAIN
from tests.ha_helpers import (
    SERIAL,
    async_install_test_cert,
    async_setup_hub,
    connect_robot,
    entry_data,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")


async def test_busy_port_retries_setup_instead_of_failing(hass: HomeAssistant) -> None:
    await async_install_test_cert(hass)
    with socket.socket() as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen()
        entry = MockConfigEntry(domain=DOMAIN, data=entry_data(mqtt_port=busy.getsockname()[1]))
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert entry.error_reason_translation_key == "broker_start_failed"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_unload_keeps_the_broker_when_a_platform_refuses(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data
    with patch.object(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)):
        from custom_components.poobots import async_unload_entry

        assert await async_unload_entry(hass, entry) is False
    assert hub.broker.is_running
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not hub.broker.is_running


async def test_missing_certificate_raises_a_repair_issue(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass, cert=False)
    await hass.async_block_till_done()
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, "certificate_invalid")
    assert not entry.runtime_data.broker.is_running
    await hass.config_entries.async_remove(entry.entry_id)
    assert not registry.async_get_issue(DOMAIN, "certificate_invalid")


async def test_certificate_check_reports_renewal_failure_and_expiry(
    hass: HomeAssistant,
) -> None:
    await async_install_test_cert(hass, days_valid=5)
    entry = await async_setup_hub(hass, cert=False)
    hub = entry.runtime_data
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, "certificate_expiring")

    with patch.object(
        hub.cert_store, "async_renew_if_needed", AsyncMock(side_effect=RuntimeError("down"))
    ):
        await hub.async_check_certificate()
    assert registry.async_get_issue(DOMAIN, "certificate_renewal_failed")
    assert not registry.async_get_issue(DOMAIN, "certificate_expiring")

    with patch.object(hub.cert_store, "async_renew_if_needed", AsyncMock(return_value=True)):
        await hub.async_check_certificate()
        assert await hub.async_renew_certificate()
    assert hub.broker.is_running
    await hub.broker.async_stop()
    with patch.object(hub.cert_store, "async_renew_if_needed", AsyncMock(return_value=True)):
        assert await hub.async_renew_certificate()
    assert hub.broker.is_running
    await hub.broker.async_stop()
    with patch.object(hub.broker, "async_start", AsyncMock(side_effect=OSError("busy"))):
        await hub.async_check_certificate()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_refresh_state_reports_offline_robots(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data

    async def refresh(**data: str) -> None:
        await hass.services.async_call(DOMAIN, "refresh_state", data, blocking=True)

    with pytest.raises(ServiceValidationError) as err:
        await refresh()
    assert err.value.translation_key == "no_robots"
    _dev, session = connect_robot(hub)
    hub.broker.seed_device("LR4C000002")
    with pytest.raises(HomeAssistantError) as offline:
        await refresh()
    assert offline.value.translation_key == "robot_offline"
    assert offline.value.translation_placeholders == {"robots": "…0002"}
    assert "0x02A00000" in session.commands
    await refresh(serial=SERIAL.lower())
    with pytest.raises(ServiceValidationError) as unknown:
        await refresh(serial="LR4C999999")
    assert unknown.value.translation_key == "unknown_robot"

    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError) as unloaded:
        await refresh()
    assert unloaded.value.translation_key == "not_loaded"


async def test_renew_certificate_action(hass: HomeAssistant, hass_read_only_user) -> None:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data

    async def renew(**kwargs: object) -> None:
        await hass.services.async_call(DOMAIN, "renew_certificate", {}, blocking=True, **kwargs)

    with pytest.raises(ServiceValidationError) as manual:
        await renew()
    assert manual.value.translation_key == "manual_certificate"
    with patch.object(type(hub.cert_store), "mode", "relay"):
        with patch.object(hub, "async_renew_certificate", AsyncMock()) as ok:
            await renew()
        ok.assert_awaited_once()
        failing = AsyncMock(side_effect=CertProvisionError("relay down"))
        with (
            patch.object(hub, "async_renew_certificate", failing),
            pytest.raises(HomeAssistantError) as err,
        ):
            await renew()
        assert err.value.translation_key == "renewal_failed"
    from homeassistant.core import Context

    with pytest.raises(Unauthorized):
        await renew(context=Context(user_id=hass_read_only_user.id))
    await hass.config_entries.async_unload(entry.entry_id)


async def test_esphome_only_mode_runs_without_a_broker(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass, cert_mode="esphome_only")
    hub = entry.runtime_data
    assert not hub.broker.is_running
    assert hub.broker_host == ""
    assert hub.certificate_summary()["mode"] == "not_used"
    for service, key in (("refresh_state", "no_stock_robots"),
                         ("renew_certificate", "certificate_not_used")):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(DOMAIN, service, {}, blocking=True)
        assert err.value.translation_key == key
    report = await hass.services.async_call(
        DOMAIN, "generate_support_report", {}, blocking=True, return_response=True
    )
    assert "TLS certificate: not used" in report["markdown"]
    with pytest.raises(ServiceValidationError) as unknown:
        await hass.services.async_call(
            DOMAIN, "generate_support_report", {"device_id": "nope"},
            blocking=True, return_response=True,
        )
    assert unknown.value.translation_key == "unknown_device"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_offline_robot_can_be_removed_but_not_one_with_recovery_data(
    hass: HomeAssistant,
) -> None:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data
    dev, _session = connect_robot(hub)
    await hass.async_block_till_done()
    registry = dr.async_get(hass)
    [device] = registry.async_get_devices(identifiers={(DOMAIN, SERIAL)})

    assert not await async_remove_config_entry_device(hass, entry, device)  # connected
    dev.connected = False
    await hub.checkpoints.async_update(SERIAL, backup_verified=True)
    assert not await async_remove_config_entry_device(hass, entry, device)
    await hub.checkpoints.async_update(SERIAL, backup_verified=False)
    assert await async_remove_config_entry_device(hass, entry, device)
    assert SERIAL not in hub.broker.devices
    await hass.config_entries.async_unload(entry.entry_id)


async def test_robot_updates_are_persisted_once(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass)
    hub = entry.runtime_data
    dev, _session = connect_robot(hub)
    dev.state.esp_version = "1.4.4"
    hub.broker._notify_state(dev)
    await hass.async_block_till_done()
    checkpoint = hub.checkpoints.peek(SERIAL)
    assert checkpoint.mqtt_connected and checkpoint.esp_version == "1.4.4"
    assert hub.ota_preflight("LR4C999999") is None
    assert hub.ota_preflight(SERIAL) is not None
    with patch.object(hub.checkpoints, "async_update", AsyncMock()) as update:
        hub.broker._notify_state(dev)
        await hass.async_block_till_done()
    update.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_stored_robots_are_seeded_on_start(hass: HomeAssistant) -> None:
    entry = await async_setup_hub(hass)
    await entry.runtime_data.checkpoints.async_update(SERIAL, esp_version="1.4.4")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.broker.devices[SERIAL].state.esp_version == "1.4.4"
    await hass.config_entries.async_unload(entry.entry_id)


async def test_only_one_ota_server_at_a_time(hass: HomeAssistant) -> None:
    from custom_components.poobots.ota_manager import OtaSafetyAbortError

    entry = await async_setup_hub(hass)
    hub = entry.runtime_data
    first, second = AsyncMock(), AsyncMock()
    async with hub.async_serve_ota(first):
        assert hub.ota_in_progress
        with pytest.raises(OtaSafetyAbortError):
            async with hub.async_serve_ota(second):
                pass
    assert not hub.ota_in_progress
    first.async_stop.assert_awaited_once()
    second.async_start.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def _resources(hass: HomeAssistant, mode: str = "storage") -> object:
    config = {"lovelace": {"resource_mode": "yaml", "resources": []}} if mode == "yaml" else {}
    assert await async_setup_component(hass, "lovelace", config)
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    return hass.data[LOVELACE_DATA].resources


async def test_card_is_added_and_outdated_url_replaced(hass: HomeAssistant) -> None:
    resources = await _resources(hass)
    await resources.async_load()
    resources.loaded = True
    old = await resources.async_create_item(
        {"res_type": "module", "url": "/poobots_static/poobot-card.js?v=0.0.1"}
    )
    assert await async_setup_component(hass, DOMAIN, {})
    urls = {item["id"]: item["url"] for item in resources.async_items()}
    assert urls == {old["id"]: CARD_RESOURCE_URL}


async def test_card_is_created_when_missing(hass: HomeAssistant) -> None:
    resources = await _resources(hass)
    assert await async_setup_component(hass, DOMAIN, {})
    assert [item["url"] for item in resources.async_items()] == [CARD_RESOURCE_URL]


async def test_yaml_resources_raise_a_repair_issue(hass: HomeAssistant) -> None:
    await _resources(hass, "yaml")
    assert await async_setup_component(hass, DOMAIN, {})
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "card_yaml_mode")
    assert issue.translation_placeholders == {"url": CARD_RESOURCE_URL}


async def test_failed_card_registration_is_not_silent(hass: HomeAssistant) -> None:
    resources = await _resources(hass)
    with patch.object(resources, "async_create_item", AsyncMock(side_effect=RuntimeError)):
        assert await async_setup_component(hass, DOMAIN, {})
    assert ir.async_get(hass).async_get_issue(DOMAIN, "card_registration_failed")


async def test_damaged_robot_ca_stops_setup_and_is_kept(hass: HomeAssistant) -> None:
    await async_install_test_cert(hass)
    damaged = CertProvisionError("damaged", error_code="device_ca_corrupt")
    with patch.object(PoobotsCertStore, "async_load", AsyncMock(side_effect=damaged)):
        entry = MockConfigEntry(domain=DOMAIN, data=entry_data())
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.error_reason_translation_key == "device_ca_corrupt"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "device_ca_corrupt")
    await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert not ir.async_get(hass).async_get_issue(DOMAIN, "device_ca_corrupt")
    await hass.config_entries.async_unload(entry.entry_id)
