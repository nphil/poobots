"""WebSocket API, backup download, diagnostics and redacted support report."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
import logging
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.poobots.diagnostics import async_get_config_entry_diagnostics
from custom_components.poobots.support_report import (
    REPORT_LOG,
    REPORT_MAX,
    Redactor,
    async_esphome_device_facts,
    build_support_report,
    install_report_log,
)
from tests.ha_helpers import BROKER_HOST, SERIAL, async_setup_hub, connect_robot

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")


@pytest.fixture
async def entry(hass: HomeAssistant) -> AsyncIterator[MockConfigEntry]:
    assert await async_setup_component(hass, "http", {})
    loaded = await async_setup_hub(hass)
    yield loaded
    await hass.config_entries.async_unload(loaded.entry_id)


def esphome_device(hass: HomeAssistant) -> str:
    source = MockConfigEntry(domain="esphome")
    source.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("esphome", "box")},
        name="Whiskers Box",
        model="litter-robot",
        sw_version="2026.12.0",
    )
    registry = er.async_get(hass)
    for key, value in (
        ("uptime", "12"),
        ("free_heap", "99000"),
        ("reset_reason", "Power on"),
        ("ip_address", "192.0.2.5"),
        ("wifi_ssid_status", "HomeNet"),
        ("litter_level", "50"),
    ):
        item = registry.async_get_or_create(
            "sensor", "esphome", key, device_id=device.id, suggested_object_id=f"box_{key}",
            original_name=key.replace("_", " "),
        )
        hass.states.async_set(item.entity_id, value)
    registry.async_get_or_create("sensor", "other", "x", device_id=device.id)
    return device.id


async def test_device_facts_only_copy_allowed_diagnostics(hass: HomeAssistant) -> None:
    device_id = esphome_device(hass)
    facts = async_esphome_device_facts(hass, device_id)
    assert facts is not None
    assert [label for label, _ in facts.states] == ["free heap", "reset reason", "uptime"]
    report = build_support_report("x", "y", {"mode": "not_used"}, {}, {}, device=facts,
                                  extra_note="Whiskers Box at 192.0.2.5")
    assert "litter-robot" in report["markdown"]
    for secret in ("192.0.2.5", "HomeNet", "Whiskers Box"):
        assert secret not in report["markdown"]
    with pytest.raises(LookupError):
        async_esphome_device_facts(hass, "nope")
    other = MockConfigEntry(domain="hue")
    other.add_to_hass(hass)
    foreign = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("hue", "1")}
    )
    assert async_esphome_device_facts(hass, foreign.id) is None


def test_serials_inside_file_names_are_redacted() -> None:
    redact = Redactor()
    assert SERIAL not in redact(f"/config/.storage/poobots/backups/{SERIAL}_20260101.bin")


async def test_diagnostics_show_real_values_and_no_secrets(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    hub = entry.runtime_data
    connect_robot(hub)
    await hub.checkpoints.async_update(
        SERIAL, stage1_token="super-secret-token", stage1_ip="192.0.2.20"
    )
    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result)
    for secret in (SERIAL, BROKER_HOST, "super-secret-token", "192.0.2.20", "PRIVATE KEY"):
        assert secret not in text
    assert result["hub"]["mqtt_port"] == hub.broker.port
    assert result["hub"]["certificate"]["mode"] == "manual"
    assert result["hub"]["certificate"]["valid"] is True


async def test_status_and_preflight_commands(
    hass: HomeAssistant, entry: MockConfigEntry, hass_ws_client: Any
) -> None:
    hub = entry.runtime_data
    connect_robot(hub)
    await hub.checkpoints.async_update(SERIAL, stage1_token="super-secret-token")
    client = await hass_ws_client(hass)

    async def ask(**message: object) -> dict[str, Any]:
        await client.send_json_auto_id(message)
        return await client.receive_json()

    status = await ask(type="poobots/status")
    assert status["result"]["cert"]["mode"] == "manual"
    assert "super-secret-token" not in json.dumps(status)

    preflight = await ask(type="poobots/ota_preflight", serial=SERIAL.lower())
    assert preflight["success"] and preflight["result"]["serial"] == SERIAL
    unknown = await ask(type="poobots/ota_preflight", serial="LR4C999999")
    assert unknown["error"]["code"] == "unknown_robot"

    report = await ask(type="poobots/support_report", note="hi", device_id=esphome_device(hass))
    assert "litter-robot" in report["result"]["markdown"]
    missing = await ask(type="poobots/support_report", device_id="nope")
    assert missing["error"]["code"] == "unknown_device"

    stage2 = {"type": "poobots/stage2_yaml", "serial": SERIAL, "name": "poobot",
              "friendly_name": "Poobot"}
    locked = await ask(**stage2)
    assert not locked["success"]
    with patch("custom_components.poobots.websocket_api.verify_backup_gate"):
        opened = await ask(**stage2)
    assert "substitutions:" in opened["result"]["yaml"]

    await hass.config_entries.async_unload(entry.entry_id)
    for message in ({"type": "poobots/status"}, {"type": "poobots/support_report"}, stage2,
                    {"type": "poobots/ota_preflight", "serial": SERIAL}):
        gone = await ask(**message)
        assert gone["error"]["code"] == "not_loaded"


async def test_admin_only_commands_refuse_other_users(
    hass: HomeAssistant, entry: MockConfigEntry, hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "poobots/status"})
    assert (await client.receive_json())["error"]["code"] == "unauthorized"
    await client.send_json_auto_id({"type": "poobots/support_report"})
    assert (await client.receive_json())["success"]


async def test_backup_download_is_admin_only_and_gated(
    hass: HomeAssistant, entry: MockConfigEntry, hass_client: Any,
    hass_read_only_access_token: str,
) -> None:
    hub = entry.runtime_data
    admin = await hass_client()
    other = await hass_client(hass_read_only_access_token)
    url = f"/api/poobots/backup/{SERIAL}"
    assert (await other.get(url)).status == 403
    assert (await admin.get(url)).status == 404
    path = hub.backup_dir / "backup.bin"
    hub.backup_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"flash")
    await hub.checkpoints.async_update(SERIAL, backup_verified=True, backup_path=str(path))
    with patch(
        "custom_components.poobots.websocket_api.verify_backup_gate", return_value=path
    ):
        response = await admin.get(url)
        assert await response.read() == b"flash"
    path.unlink()


def test_redactor_covers_known_identities_and_look_alike_secrets() -> None:
    redact = Redactor(
        serials=[SERIAL, ""], macs=["aa:bb:cc:00:00:01", ""], names=["Whiskers", "ab", None]
    )
    text = redact(
        "Whiskers LR4S000001 aa:bb:cc:00:00:01 aabbcc000002 0x020100000000 "
        "Zm9vYmFyMTIzNDU2Nzg5MEFCQ0RFRkdISUo= snake_case_identifier_that_is_long_enough_here"
    )
    for secret in ("Whiskers", SERIAL, "aa:bb:cc:00:00:01", "aabbcc000002", "Zm9vYmFy"):
        assert secret not in text
    assert "snake_case_identifier_that_is_long_enough_here" in text
    mapped = Redactor(names={"Living Room": "[room]"}, macs={"aa:bb:cc:00:00:01": "[box]"})
    assert mapped("Living Room aa:bb:cc:00:00:01") == "[room] [box]"
    assert redact.redact_obj(({SERIAL}, (SERIAL,), 3))[2] == 3
    assert SERIAL not in str(redact.redact_obj([{SERIAL}, (SERIAL,)]))


def test_report_describes_certificate_robots_and_checkpoints() -> None:
    now = 1_000_000.0
    cert = {
        "configured": True, "mode": "relay", "valid": False, "days_remaining": 3,
        "issuer": "Amazon", "error": "expired",
    }
    robots = [
        {"serial": SERIAL, "connected": False, "mode": "stock", "last_seen": now - age}
        for age in (30, 600, 7200, 400_000)
    ]
    report = build_support_report(
        "h", "i", cert, robots, {SERIAL: {"ble_paired": True, "backup_verified": False}},
        now=now,
    )["markdown"]
    assert "3 days remaining" in report and "error: expired" in report
    assert SERIAL not in report
    for age in ("30s ago", "10 min ago", "2 h ago", "4 days ago"):
        assert age in report
    assert "not configured" in build_support_report("h", "i", {}, [], [])["markdown"]
    assert "ble_paired" in build_support_report("h", "i", {}, [], ["ble_paired"])["markdown"]


def test_long_logs_are_trimmed_to_the_report_limit() -> None:
    logger = logging.getLogger("custom_components.poobots.test_report")
    install_report_log()
    REPORT_LOG.entries.clear()
    try:
        for index in range(2000):
            logger.warning("entry %s %s", index, "x" * 200)
        try:
            raise ValueError("kept traceback")
        except ValueError:
            logger.exception("failed")
        # A record that cannot be formatted must not raise out of the handler.
        REPORT_LOG.handle(
            logging.LogRecord("x", logging.WARNING, __file__, 1, "%d", ("x",), None)
        )
        result = build_support_report("h", "i", {}, [], {})
    finally:
        REPORT_LOG.entries.clear()
    assert len(result["markdown"]) <= REPORT_MAX
    assert "kept traceback" in result["markdown"]
    assert "entry 0 " not in result["markdown"]


async def test_backup_download_rejects_bad_serials_and_unverified_files(
    hass: HomeAssistant, entry: MockConfigEntry, hass_client: Any
) -> None:
    admin = await hass_client()
    assert (await admin.get("/api/poobots/backup/LR4%2e%2e")).status == 400
    await entry.runtime_data.checkpoints.async_update(SERIAL, ble_paired=True)
    assert (await admin.get(f"/api/poobots/backup/{SERIAL}")).status == 404


async def test_status_reports_a_robot_without_checkpoint_and_a_passing_backup(
    hass: HomeAssistant, entry: MockConfigEntry, hass_ws_client: Any
) -> None:
    connect_robot(entry.runtime_data)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    with patch("custom_components.poobots.websocket_api.verify_backup_gate"):
        await client.send_json_auto_id({"type": "poobots/status"})
        status = await client.receive_json()
    assert status["result"]["robots"][0]["backup_ready"] is True
