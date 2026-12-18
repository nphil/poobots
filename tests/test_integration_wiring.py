"""Integration wiring, manifest, translation, asset parity, and HA entity tests."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

from homeassistant.exceptions import Unauthorized
import pytest
import yaml

from custom_components.poobots.const import DOMAIN, LR4_PROV_SERVICE_UUID, VERSION
from custom_components.poobots.mqtt_server import PoobotsDevice
from custom_components.poobots.protocol import apply_lr4_state_payload

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = REPO_ROOT / "custom_components" / "poobots"

ALL_INTEGRATION_MODULES = (
    "custom_components.poobots",
    "custom_components.poobots.const",
    "custom_components.poobots.acme",
    "custom_components.poobots.certs",
    "custom_components.poobots.protocol",
    "custom_components.poobots.mqtt_server",
    "custom_components.poobots.ble_provisioning",
    "custom_components.poobots.ota_manager",
    "custom_components.poobots.support_report",
    "custom_components.poobots.hub",
    "custom_components.poobots.config_flow",
    "custom_components.poobots.websocket_api",
    "custom_components.poobots.diagnostics",
    "custom_components.poobots.entity",
    "custom_components.poobots.sensor",
    "custom_components.poobots.binary_sensor",
    "custom_components.poobots.button",
    "custom_components.poobots.switch",
    "custom_components.poobots.select",
    "custom_components.poobots.number",
)


@pytest.mark.parametrize("module_name", ALL_INTEGRATION_MODULES)
def test_every_integration_module_imports_cleanly_under_ha(module_name: str) -> None:
    """Every module in custom_components.poobots imports cleanly under real Home Assistant."""
    mod = importlib.import_module(module_name)
    assert mod is not None


def test_manifest_hacs_translations_services_icons_valid() -> None:
    """Verify manifest.json, hacs.json, strings==en.json, services.yaml, and icons.json."""
    manifest = json.loads((INTEGRATION_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["domain"] == DOMAIN
    assert manifest["version"] == VERSION
    assert manifest["config_flow"] is True
    assert manifest["iot_class"] == "local_push"
    assert any(
        b.get("service_uuid", "").lower() == LR4_PROV_SERVICE_UUID.lower()
        for b in manifest.get("bluetooth", [])
    )

    hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"]
    assert hacs["homeassistant"]

    strings_path = INTEGRATION_DIR / "strings.json"
    en_path = INTEGRATION_DIR / "translations" / "en.json"
    assert strings_path.read_text(encoding="utf-8") == en_path.read_text(encoding="utf-8")
    strings_data = json.loads(strings_path.read_text(encoding="utf-8"))
    assert "config" in strings_data and "options" in strings_data

    services = yaml.safe_load((INTEGRATION_DIR / "services.yaml").read_text(encoding="utf-8"))
    assert isinstance(services, dict)
    for svc in ("refresh_state", "renew_certificate", "generate_support_report"):
        assert svc in services

    icons = json.loads((INTEGRATION_DIR / "icons.json").read_text(encoding="utf-8"))
    assert isinstance(icons, dict) and icons


def test_lovelace_card_assets_byte_identical() -> None:
    """www/poobot-card.js == dist/poobot-card.js == custom_components/poobots/www/poobot-card.js."""
    www_card = (REPO_ROOT / "www" / "poobot-card.js").read_bytes()
    dist_card = (REPO_ROOT / "dist" / "poobot-card.js").read_bytes()
    bundled_card = (INTEGRATION_DIR / "www" / "poobot-card.js").read_bytes()

    assert len(www_card) > 0
    assert www_card == dist_card
    assert www_card == bundled_card


def test_entity_platforms_decode_robot_state_cleanly() -> None:
    """Sensor, binary sensor, switch, select, number, and button entities read live state cleanly."""
    from custom_components.poobots.binary_sensor import BINARY_SENSORS, PoobotsBinarySensor
    from custom_components.poobots.button import BUTTONS, PoobotsButton
    from custom_components.poobots.number import NUMBERS, PoobotsNumber
    from custom_components.poobots.select import PoobotsNightLightModeSelect
    from custom_components.poobots.sensor import SENSORS, PoobotsSensor
    from custom_components.poobots.switch import SWITCHES, PoobotsSwitch

    serial = "LR4S000001"
    dev = PoobotsDevice(serial=serial, connected=True)
    apply_lr4_state_payload(
        dev.state,
        {
            "serial": serial,
            "espFirmware": "1.4.4",
            "picFirmware": "1.1.2",
            "robotStatus": "Ready",
            "DFILevelPercent": 55,
            "litterLevel": 80,
            "catWeight": 10.25,
            "cycleCount": 120,
            "wifiRssi": -61,
            "isBonnetRemoved": False,
            "isCatDetected": False,
            "isDFIFull": False,
            "isMotorFault": False,
            "isLaserDirty": False,
            "sleepModeActive": False,
            "isKeypadLockout": True,
            "nightLightMode": "auto",
            "nightLightLevel": 60,
            "panelBrightness": 50,
            "cleanCycleWaitTimeMinutes": 15,
            "isHopperConnected": True,
            "isHopperEmpty": False,
            "hopperStatus": "ENABLED",
            "hopperLevel": 75,
            "data": ["0x380001"],
        },
    )
    fake_hub = SimpleNamespace(broker=SimpleNamespace(devices={serial: dev}))

    sensors = {d.key: PoobotsSensor(fake_hub, serial, d) for d in SENSORS}
    assert sensors["status"].native_value == "Ready"
    assert sensors["waste_drawer_level"].native_value == 55
    assert sensors["litter_level"].native_value == 80
    assert sensors["last_cat_weight"].native_value == 10.25
    assert sensors["clean_cycles"].native_value == 120
    assert sensors["wifi_signal"].native_value == -61
    assert sensors["esp_firmware"].native_value == "1.4.4"
    assert sensors["mainboard_firmware"].native_value == "1.1.2"
    assert sensors["status"].available is True
    assert sensors["status"].device_info["serial_number"] == serial

    bins = {d.key: PoobotsBinarySensor(fake_hub, serial, d) for d in BINARY_SENSORS}
    assert bins["waste_drawer_full"].is_on is False
    assert bins["cat_detected"].is_on is False
    assert bins["hopper_connected"].is_on is True

    switches = {d.key: PoobotsSwitch(fake_hub, serial, d) for d in SWITCHES}
    assert switches["control_lock"].is_on is True
    assert switches["usb_port_power"].is_on is True
    assert switches["litter_hopper"].is_on is True

    sel = PoobotsNightLightModeSelect(fake_hub, serial)
    assert sel.current_option == "Auto"

    nums = {d.key: PoobotsNumber(fake_hub, serial, d) for d in NUMBERS}
    assert nums["night_light_brightness"].native_value == 60.0
    assert nums["panel_brightness"].native_value == 50.0
    assert nums["clean_cycle_wait_time"].native_value == 15.0

    buttons = [PoobotsButton(fake_hub, serial, d) for d in BUTTONS]
    assert len(buttons) == len(BUTTONS)


@pytest.mark.asyncio
async def test_websocket_handlers_and_diagnostics_wiring(tmp_path: Path) -> None:
    """Exercise websocket_api auth/async/redaction and diagnostics against a live-shaped hub."""
    from custom_components.poobots.certs import PoobotsCertStore
    from custom_components.poobots.diagnostics import async_get_config_entry_diagnostics
    from custom_components.poobots.mqtt_server import PoobotsMqttBroker
    from custom_components.poobots.ota_manager import CheckpointStore
    from custom_components.poobots.websocket_api import (
        ws_ota_preflight,
        ws_stage2_yaml,
        ws_status,
        ws_support_report,
    )
    from tests.conftest import InMemoryHAStore, generate_test_amazon_chain

    serial = "LR4S000001"
    fullchain_pem, key_pem, _ = generate_test_amazon_chain("broker.example.com")
    cert_store = PoobotsCertStore(InMemoryHAStore())
    await cert_store.async_load()
    await cert_store.async_install_manual_cert("broker.example.com", fullchain_pem, key_pem)

    checkpoints = CheckpointStore(store=InMemoryHAStore())
    await checkpoints.async_load()
    await checkpoints.async_update(
        serial,
        hub_ready=True,
        mqtt_connected=True,
        stage1_token="super-secret-stage1-token-1234",
    )

    broker = PoobotsMqttBroker(cert_store, bind_host="127.0.0.1", port=8883)
    dev = broker.seed_device(serial, esp_version="1.4.4", mainboard_version="1.1.2")
    dev.connected = True
    dev.state.status = "Ready"
    dev.state.motor_fault = False

    fake_hub = SimpleNamespace(
        broker_host="broker.example.com",
        broker=broker,
        cert_store=cert_store,
        checkpoints=checkpoints,
        backup_dir=tmp_path,
        ota_https_port=8443,
        build_support_report=lambda extra_note="": {
            "markdown": "redacted report",
            "issue_url": "https://github.com/nphil/poobots/issues",
            "redacted": True,
        },
    )
    fake_entry = SimpleNamespace(
        entry_id="entry-1",
        title="Poobots (broker.example.com)",
        data={"broker_host": "broker.example.com", "cert_mode": "manual"},
        options={},
        runtime_data=fake_hub,
    )

    bg_tasks: list[asyncio.Task] = []

    def _create_bg(coro, name=None, eager_start=True):
        task = asyncio.create_task(coro)
        bg_tasks.append(task)
        return task

    async def _exec_job(fn, *args):
        return fn(*args)

    fake_hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [fake_entry],
            async_get_entry=lambda eid: fake_entry if eid == "entry-1" else None,
        ),
        async_create_background_task=_create_bg,
        async_add_executor_job=_exec_job,
    )

    results: list[tuple[int, dict]] = []
    errors: list[tuple[int, str, str]] = []
    admin_conn = SimpleNamespace(
        user=SimpleNamespace(is_admin=True),
        send_result=lambda msg_id, payload: results.append((msg_id, payload)),
        send_error=lambda msg_id, code, msg: errors.append((msg_id, code, msg)),
    )
    non_admin_conn = SimpleNamespace(
        user=SimpleNamespace(is_admin=False),
        send_result=lambda msg_id, payload: results.append((msg_id, payload)),
        send_error=lambda msg_id, code, msg: errors.append((msg_id, code, msg)),
    )

    # Non-admin users are rejected on ws_status, ws_ota_preflight, and ws_stage2_yaml
    with pytest.raises(Unauthorized):
        ws_status(fake_hass, non_admin_conn, {"id": 90, "type": "poobots/status"})
    with pytest.raises(Unauthorized):
        ws_ota_preflight(
            fake_hass,
            non_admin_conn,
            {"id": 91, "type": "poobots/ota_preflight", "serial": serial},
        )
    with pytest.raises(Unauthorized):
        ws_stage2_yaml(
            fake_hass,
            non_admin_conn,
            {
                "id": 92,
                "type": "poobots/stage2_yaml",
                "serial": serial,
                "name": "poobot",
                "friendly_name": "Poobot",
                "enable_ble_proxy": False,
                "enable_stm32_controls": True,
            },
        )

    # ws_support_report remains accessible to non-admin users (redacted output)
    ws_support_report(
        fake_hass, non_admin_conn, {"id": 93, "type": "poobots/support_report", "note": ""}
    )
    assert results[-1] == (
        93,
        {
            "markdown": "redacted report",
            "issue_url": "https://github.com/nphil/poobots/issues",
            "redacted": True,
        },
    )
    results.clear()

    # Admin ws_status runs async, strips stage1_token, and reports backup_ready=False
    ws_status(fake_hass, admin_conn, {"id": 1, "type": "poobots/status"})
    await asyncio.gather(*bg_tasks)
    bg_tasks.clear()
    assert len(results) == 1
    robot_payload = results[0][1]["robots"][0]
    assert robot_payload["backup_ready"] is False
    assert "stage1_token" not in robot_payload["checkpoints"]
    assert "super-secret-stage1-token-1234" not in json.dumps(results[0][1])

    # ws_ota_preflight normalizes lowercase serial and works cleanly with bool motor_fault
    ws_ota_preflight(
        fake_hass, admin_conn, {"id": 2, "type": "poobots/ota_preflight", "serial": serial.lower()}
    )
    assert results[1][1]["serial"] == serial
    assert results[1][1]["allowed"] is True

    # ws_stage2_yaml normalizes serial, blocks when backup is missing, and does not mutate unknown serials
    ws_stage2_yaml(
        fake_hass,
        admin_conn,
        {
            "id": 3,
            "type": "poobots/stage2_yaml",
            "serial": "lr4s999999",
            "name": "poobot",
            "friendly_name": "Poobot",
            "enable_ble_proxy": False,
            "enable_stm32_controls": True,
        },
    )
    await asyncio.gather(*bg_tasks)
    bg_tasks.clear()
    assert errors and errors[0][1] == "backup_required"
    assert "LR4S999999" not in checkpoints.all()

    # diagnostics redacts broker_host & serial cleanly and serializes cert_status + checkpoints
    diag = await async_get_config_entry_diagnostics(fake_hass, fake_entry)
    diag_json = json.dumps(diag)
    assert serial not in diag_json
    assert "broker.example.com" not in diag_json
    assert diag["hub"]["cert_status"]["valid"] is True
    assert diag["hub"]["device_count"] == 1


@pytest.mark.asyncio
async def test_ota_stage1_rejects_bad_sha256_and_live_preflight_change_and_stops_on_cancel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """async_step_ota_stage1 enforces 64-hex SHA-256, live preflight re-check, and CancelledError cleanup."""
    from custom_components.poobots import config_flow as cf
    from custom_components.poobots.const import ESP32_IMAGE_MAGIC
    from custom_components.poobots.ota_manager import CheckpointStore
    from tests.conftest import InMemoryHAStore

    serial = "LR4S000001"
    fw_bytes = bytes([ESP32_IMAGE_MAGIC]) + (b"\xAB" * 4095)
    fw_path = tmp_path / "stage1.bin"
    fw_path.write_bytes(fw_bytes)
    good_sha = hashlib.sha256(fw_bytes).hexdigest()

    checkpoints = CheckpointStore(store=InMemoryHAStore())
    await checkpoints.async_load()

    dev = PoobotsDevice(serial=serial, connected=True)
    dev.state.esp_version = "1.4.4"
    dev.state.mainboard_version = "1.1.2"
    dev.state.status = "Ready"
    dev.state.cat_detected = False
    dev.state.bonnet_removed = False
    dev.state.motor_fault = False

    ota_jobs_published: list[tuple[str, str, str]] = []
    stop_calls = {"n": 0}

    async def _publish_ota(s: str, j: str, url: str) -> None:
        ota_jobs_published.append((s, j, url))

    async def _stop_ota() -> None:
        stop_calls["n"] += 1
        fake_hub._active_ota_server = None

    async def _build_ctx():
        return object()

    fake_hub = SimpleNamespace(
        broker_host="broker.example.com",
        ota_https_port=8443,
        backup_dir=tmp_path,
        checkpoints=checkpoints,
        broker=SimpleNamespace(
            devices={serial: dev},
            async_publish_ota_job=_publish_ota,
        ),
        cert_store=SimpleNamespace(async_build_ota_https_ssl_context=_build_ctx),
        _active_ota_server=None,
        async_stop_ota_server=_stop_ota,
    )
    fake_entry = SimpleNamespace(runtime_data=fake_hub, options={})
    flow = cf.PoobotsOptionsFlow(fake_entry)
    flow._ota_serial = serial

    async def _exec_job(fn, *args):
        return fn(*args)

    flow.hass = SimpleNamespace(async_add_executor_job=_exec_job)

    # 1. Blank, short, and non-hex SHA-256 values are rejected immediately with invalid_sha256
    for bad_sha in ("", "   ", "deadbeef", "g" * 64):
        res = await flow.async_step_ota_stage1(
            {"stage1_bin_path": str(fw_path), "stage1_sha256": bad_sha}
        )
        assert res["type"] == "form"
        assert res["errors"]["base"] == "ota_safety_abort"
        assert "[invalid_sha256]" in flow._last_error_text
    assert ota_jobs_published == []

    # 2. Cat enters between Step B1 and Step B2 -> live preflight re-check aborts with preflight_changed
    dev.state.cat_detected = True
    res = await flow.async_step_ota_stage1(
        {"stage1_bin_path": str(fw_path), "stage1_sha256": good_sha.upper()}
    )
    assert res["type"] == "form"
    assert res["errors"]["base"] == "ota_safety_abort"
    assert "[preflight_changed]" in flow._last_error_text
    assert ota_jobs_published == []

    # 3. CancelledError while awaiting download still stops the LocalOtaHttpsServer in finally
    dev.state.cat_detected = False

    class _CancellingOtaServer:
        def __init__(self, **kwargs):
            self.port = 8443
            self.path = "/ota/0123456789abcdef0123456789abcdef/firmware.bin"
            self.download_complete = SimpleNamespace(wait=self._cancel_wait)

        async def _cancel_wait(self):
            raise asyncio.CancelledError()

        async def async_start(self):
            pass

    monkeypatch.setattr(cf, "LocalOtaHttpsServer", _CancellingOtaServer)
    stop_before = stop_calls["n"]
    with pytest.raises(asyncio.CancelledError):
        await flow.async_step_ota_stage1(
            {"stage1_bin_path": str(fw_path), "stage1_sha256": good_sha}
        )
    # Called once before start and once in finally on CancelledError
    assert stop_calls["n"] == stop_before + 2
    assert fake_hub._active_ota_server is None


@pytest.mark.asyncio
async def test_ota_revert_and_return_to_stock_reset_checkpoints_and_use_stage1_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auto-revert and manual return_to_stock clear Stage 1 checkpoints and honor stage1_port."""
    from custom_components.poobots import config_flow as cf
    from custom_components.poobots.const import (
        ESP32_IMAGE_MAGIC,
        ESP32_PART_ENTRY_MAGIC,
        ESP32_PART_TABLE_OFFSET,
        OTA_REQUIRED_FLASH_SIZE_BYTES,
    )
    from custom_components.poobots.ota_manager import CheckpointStore, OtaSafetyAbortError
    from tests.conftest import InMemoryHAStore

    serial = "LR4S000001"
    checkpoints = CheckpointStore(store=InMemoryHAStore())
    await checkpoints.async_load()
    await checkpoints.async_update(
        serial,
        stage1_flashed=True,
        stage1_ip="192.0.2.20",
        stage1_port=8123,
        stage1_token="token-secret-123456",
        backup_verified=True,
    )

    fake_hub = SimpleNamespace(
        backup_dir=tmp_path,
        checkpoints=checkpoints,
    )
    fake_entry = SimpleNamespace(runtime_data=fake_hub, options={})
    flow = cf.PoobotsOptionsFlow(fake_entry)
    flow._ota_serial = serial

    async def _exec_job(fn, *args):
        return fn(*args)

    flow.hass = SimpleNamespace(async_add_executor_job=_exec_job)
    monkeypatch.setattr(cf, "async_get_clientsession", lambda hass: object())

    # 1. Auto-revert in async_step_ota_backup resets stage1_flashed/ip/token/backup_verified
    async def _fail_reverted(*args, **kwargs):
        raise OtaSafetyAbortError(
            "invalid_partition_table",
            "Missing magic; reverted.",
            reverted_to_stock=True,
        )

    monkeypatch.setattr(cf, "async_backup_and_verify_stage1", _fail_reverted)
    res = await flow.async_step_ota_backup(
        {
            "stage1_host": "192.0.2.20",
            "stage1_port": 8123,
            "stage1_token": "token-secret-123456",
        }
    )
    assert res["errors"]["base"] == "backup_safety_abort"
    cp = checkpoints.peek(serial)
    assert cp is not None
    assert cp.stage1_flashed is False
    assert cp.stage1_ip == ""
    assert cp.stage1_token == ""
    assert cp.backup_verified is False

    # 2. Manual return_to_stock in async_step_ota_stage2 uses persisted stage1_port and resets checkpoint
    buf = bytearray(OTA_REQUIRED_FLASH_SIZE_BYTES)
    buf[0] = ESP32_IMAGE_MAGIC
    buf[ESP32_PART_TABLE_OFFSET : ESP32_PART_TABLE_OFFSET + 2] = ESP32_PART_ENTRY_MAGIC
    backup_file = tmp_path / f"{serial}_esp144_8mb.bin"
    backup_file.write_bytes(bytes(buf))
    backup_sha = hashlib.sha256(bytes(buf)).hexdigest()

    await checkpoints.async_update(
        serial,
        stage1_flashed=True,
        stage1_ip="192.0.2.20",
        stage1_port=8123,
        stage1_token="token-secret-123456",
        backup_verified=True,
        backup_path=str(backup_file),
        backup_sha256=backup_sha,
    )

    boot_calls: list[tuple[str, int, str]] = []

    async def _mock_boot_stock(session, *, host, port, token):
        boot_calls.append((host, port, token))
        return {"status": "ok"}

    monkeypatch.setattr(cf, "async_trigger_boot_stock", _mock_boot_stock)
    res2 = await flow.async_step_ota_stage2({"stage2_action": "return_to_stock"})
    assert res2["type"] == "create_entry"
    assert boot_calls == [("192.0.2.20", 8123, "token-secret-123456")]
    cp2 = checkpoints.peek(serial)
    assert cp2 is not None
    assert cp2.stage1_flashed is False
    assert cp2.stage1_ip == ""
    assert cp2.stage1_token == ""
    assert cp2.backup_verified is False


@pytest.mark.asyncio
async def test_register_card_prevents_concurrent_duplicate_registration() -> None:
    """_async_register_card sets guard before first await so concurrent calls do not race."""
    from custom_components.poobots import _CARD_REGISTERED_KEY, _async_register_card

    static_calls = {"n": 0}
    created_items: list[dict] = []

    async def _reg_static(configs):
        static_calls["n"] += 1
        await asyncio.sleep(0.01)

    class _FakeResources:
        loaded = True

        def async_items(self):
            return list(created_items)

        async def async_create_item(self, item):
            await asyncio.sleep(0.01)
            created_items.append(item)

    fake_hass = SimpleNamespace(
        data={"lovelace": SimpleNamespace(resources=_FakeResources())},
        http=SimpleNamespace(async_register_static_paths=_reg_static),
    )

    await asyncio.gather(_async_register_card(fake_hass), _async_register_card(fake_hass))
    assert fake_hass.data[_CARD_REGISTERED_KEY] is True
    assert static_calls["n"] == 1
    assert len(created_items) == 1

    # Exception resets _CARD_REGISTERED_KEY back to False so retry is possible
    async def _failing_static(configs):
        raise RuntimeError("boom")

    failing_hass = SimpleNamespace(
        data={},
        http=SimpleNamespace(async_register_static_paths=_failing_static),
    )
    await _async_register_card(failing_hass)
    assert failing_hass.data[_CARD_REGISTERED_KEY] is False

