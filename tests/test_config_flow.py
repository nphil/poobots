"""Config, reconfigure and options flows against a real Home Assistant instance."""

from __future__ import annotations

from collections.abc import AsyncIterator
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.poobots import config_flow as cf
from custom_components.poobots.acme import AMAZON_ROOT_CA_1_PEM, CertProvisionError
from custom_components.poobots.ble_provisioning import DiscoveredLR4, LR4BleProvisionError
from custom_components.poobots.const import DOMAIN
from custom_components.poobots.ota_manager import OtaSafetyAbortError
from tests.conftest import generate_test_amazon_chain
from tests.ha_helpers import BROKER_HOST, SERIAL, async_setup_hub, connect_robot, entry_data

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

PORTS = {"mqtt_port": 18883, "ota_https_port": 18443}


@pytest.fixture(autouse=True)
def _no_real_setup() -> Any:
    with patch.object(cf, "async_verify_dns", AsyncMock(return_value=(True, ["192.0.2.10"], None))):
        yield


@pytest.fixture
def no_setup() -> Any:
    with patch("custom_components.poobots.async_setup_entry", AsyncMock(return_value=True)):
        yield


async def start(hass: HomeAssistant, mode: str) -> Any:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"cert_mode": mode, **PORTS}
    )


async def step(hass: HomeAssistant, result: Any, data: dict[str, Any]) -> Any:
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def test_esphome_only_finishes_at_once(hass: HomeAssistant, no_setup: None) -> None:
    result = await start(hass, "esphome_only")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["broker_host"] == ""
    assert "relay_url" not in result["data"]
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert again["type"] is FlowResultType.ABORT


async def test_manual_certificate_flow(hass: HomeAssistant, no_setup: None) -> None:
    fullchain, key, _ = generate_test_amazon_chain(BROKER_HOST)
    result = await start(hass, "manual")
    result = await step(
        hass, result, {"broker_host": BROKER_HOST, "cert_pem": "junk", "key_pem": key}
    )
    assert result["errors"] == {"base": "invalid_cert_pem"}
    result = await step(
        hass, result, {"broker_host": BROKER_HOST.upper(), "cert_pem": fullchain, "key_pem": key}
    )
    assert result["step_id"] == "dns_check"
    result = await step(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["broker_host"] == BROKER_HOST
    assert result["data"]["mqtt_port"] == 18883


async def test_dns_must_resolve_unless_skipped(hass: HomeAssistant, no_setup: None) -> None:
    fullchain, key, _ = generate_test_amazon_chain(BROKER_HOST)
    with patch.object(cf, "async_verify_dns", AsyncMock(return_value=(False, [], "NXDOMAIN"))):
        result = await start(hass, "manual")
        result = await step(
            hass, result, {"broker_host": BROKER_HOST, "cert_pem": fullchain, "key_pem": key}
        )
        assert result["description_placeholders"]["dns_status"] == "NXDOMAIN"
        result = await step(hass, result, {})
        assert result["errors"] == {"base": "dns_not_resolved"}
        result = await step(hass, result, {"skip_dns_check": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (CertProvisionError("no", error_code="relay_rate_limited"), "relay_rate_limited"),
        (CertProvisionError("no"), "cert_error"),
        (TimeoutError(), "cert_error"),
        (ValueError("bug"), "cert_error"),
    ],
)
async def test_relay_errors_are_shown_and_recoverable(
    hass: HomeAssistant, no_setup: None, failure: Exception, error: str
) -> None:
    result = await start(hass, "relay")
    assert result["step_id"] == "relay"
    provision = AsyncMock(side_effect=[failure, SimpleNamespace(hostname=BROKER_HOST)])
    with patch.object(cf.PoobotsCertStore, "async_provision_relay", provision):
        result = await step(hass, result, {"relay_url": "https://relay.example.com/"})
        assert result["errors"] == {"base": error}
        result = await step(hass, result, {"relay_url": "https://relay.example.com/"})
    assert result["step_id"] == "dns_check"
    assert provision.await_args.args[-1] == "https://relay.example.com"


async def test_aws_acme_flow(hass: HomeAssistant, no_setup: None) -> None:
    result = await start(hass, "aws_acme")
    assert result["step_id"] == "aws_acme"
    provision = AsyncMock(return_value=SimpleNamespace(hostname=BROKER_HOST))
    with patch.object(cf.PoobotsCertStore, "async_provision_aws_acme", provision):
        result = await step(
            hass,
            result,
            {"broker_host": BROKER_HOST, "acme_directory": "https://acme.example.com",
             "eab_kid": "kid", "eab_hmac": "hmac"},
        )
    assert result["step_id"] == "dns_check"


async def test_reconfigure_keeps_the_entry_and_shows_current_values(
    hass: HomeAssistant, no_setup: None
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data=entry_data("esphome_only"))
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await step(hass, result, {"cert_mode": "esphome_only", **PORTS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["mqtt_port"] == 18883


async def test_bluetooth_discovery_offers_setup_once(hass: HomeAssistant) -> None:
    info = MagicMock(spec=BluetoothServiceInfoBleak)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "user"
    MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info
    )
    assert result["type"] is FlowResultType.ABORT


# --- Options flow ------------------------------------------------------------


@pytest.fixture
async def entry(hass: HomeAssistant) -> AsyncIterator[MockConfigEntry]:
    loaded = await async_setup_hub(hass)
    yield loaded
    await hass.config_entries.async_unload(loaded.entry_id)


async def menu(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> Any:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


async def opt(hass: HomeAssistant, result: Any, data: dict[str, Any]) -> Any:
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


ROBOT = DiscoveredLR4("AA:BB:CC:00:00:01", "LR4-test", -60, MagicMock(), "proxy")
CREDENTIALS = {"serial": SERIAL, "wifi_ssid": " net ", "wifi_password": "secret-pass"}


async def test_esphome_only_menu_offers_only_the_report(hass: HomeAssistant) -> None:
    loaded = await async_setup_hub(hass, cert_mode="esphome_only")
    result = await hass.config_entries.options.async_init(loaded.entry_id)
    assert result["menu_options"] == ["support_report"]
    await hass.config_entries.async_unload(loaded.entry_id)


@pytest.mark.parametrize(
    "choice", ["pair_robot", "upgrade_esphome", "support_report", "cert_status"]
)
async def test_every_option_aborts_when_not_loaded(
    hass: HomeAssistant, entry: MockConfigEntry, choice: str
) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    result = await menu(hass, entry, choice)
    assert result["reason"] == "hub_not_loaded"


async def test_pairing_writes_the_ca_that_validates_the_broker(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    provision = AsyncMock()
    with (
        patch.object(cf, "async_discover_lr4", AsyncMock(return_value=[ROBOT])),
        patch.object(
            cf, "async_scan_robot_wifi",
            AsyncMock(return_value=[SimpleNamespace(ssid="net")]),
        ),
        patch.object(cf, "async_provision_lr4", provision),
    ):
        result = await menu(hass, entry, "pair_robot")
        result = await opt(hass, result, {"rescan": True})
        assert result["step_id"] == "pair_robot"
        result = await opt(hass, result, {})
        assert result["errors"] == {"base": "no_robot_selected"}
        result = await opt(hass, result, {"ble_address": ROBOT.address, "scan_wifi": True})
        assert result["step_id"] == "pair_credentials"
        result = await opt(hass, result, {**CREDENTIALS, "serial": "nonsense"})
        assert result["errors"] == {"serial": "invalid_serial"}
        result = await opt(hass, result, CREDENTIALS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    hub = entry.runtime_data
    sent_ca = provision.await_args.kwargs["ca_cert_pem"]
    assert sent_ca != hub.cert_store.device_ca_cert_pem
    assert sent_ca == AMAZON_ROOT_CA_1_PEM
    assert hub.checkpoints.peek(SERIAL).ble_paired
    assert provision.await_args.kwargs["wifi_ssid"] == " net "


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (LR4BleProvisionError("wifi_auth_failed", "bad"), "wifi_auth_failed"),
        (CertProvisionError("x", error_code="device_ca_corrupt"), "device_ca_corrupt"),
        (RuntimeError("boom"), "provision_failed"),
    ],
)
async def test_pairing_failures_keep_the_form(
    hass: HomeAssistant, entry: MockConfigEntry, failure: Exception, error: str
) -> None:
    with (
        patch.object(cf, "async_discover_lr4", AsyncMock(return_value=[ROBOT])),
        patch.object(
            cf, "async_scan_robot_wifi", AsyncMock(side_effect=OSError("no scan"))
        ),
        patch.object(cf, "async_provision_lr4", AsyncMock(side_effect=failure)),
    ):
        result = await menu(hass, entry, "pair_robot")
        result = await opt(hass, result, {"ble_address": ROBOT.address, "scan_wifi": True})
        result = await opt(hass, result, CREDENTIALS)
    assert result["errors"] == {"base": error}


async def test_pairing_discovery_problems(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with patch.object(cf, "async_discover_lr4", AsyncMock(return_value=[])):
        result = await menu(hass, entry, "pair_robot")
    assert result["errors"] == {"base": "no_lr4_found"}
    with patch.object(cf, "async_discover_lr4", AsyncMock(side_effect=OSError)):
        result = await menu(hass, entry, "pair_robot")
    assert result["errors"] == {"base": "bluetooth_unavailable"}
    with patch.object(cf, "async_discover_lr4", AsyncMock(return_value=[ROBOT])):
        result = await menu(hass, entry, "pair_robot")
        result = await opt(hass, result, {"ble_address": ROBOT.address, "scan_wifi": False})
    flow = hass.config_entries.options._progress[result["flow_id"]]
    flow._discovered_ble = []
    result = await opt(hass, result, CREDENTIALS)
    assert result["errors"] == {"base": "device_disappeared"}


async def test_pairing_needs_a_usable_certificate(hass: HomeAssistant) -> None:
    loaded = await async_setup_hub(hass, cert=False)
    result = await menu(hass, loaded, "pair_robot")
    assert result["reason"] == "certificate_not_ready"
    await hass.config_entries.async_unload(loaded.entry_id)


def ready_robot(hub: Any) -> None:
    dev, _ = connect_robot(hub)
    dev.state.esp_version = "1.4.4"
    dev.state.mainboard_version = "1.1.2"
    dev.state.status = "ready"
    dev.state.cat_detected = False
    dev.state.bonnet_removed = False
    dev.state.fault_code_document = 0


async def test_upgrade_blocks_and_needs_a_known_robot(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await menu(hass, entry, "upgrade_esphome")
    assert result["reason"] == "no_paired_robots"
    hub = entry.runtime_data
    await hub.checkpoints.async_update(SERIAL, ble_paired=True)
    result = await menu(hass, entry, "upgrade_esphome")
    result = await opt(hass, result, {"serial": SERIAL})
    assert result["errors"] == {"base": "robot_not_connected"}
    ready_robot(hub)
    hub.broker.devices[SERIAL].state.cat_detected = True
    result = await opt(hass, result, {"serial": SERIAL})
    assert result["errors"] == {"base": "preflight_blocked"}
    assert result["description_placeholders"]["blockers"]
    result = await opt(hass, result, {"serial": SERIAL, "resume_backup": True})
    assert result["step_id"] == "ota_backup"


async def to_stage1(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    ready_robot(entry.runtime_data)
    result = await menu(hass, entry, "upgrade_esphome")
    result = await opt(hass, result, {"serial": SERIAL})
    assert result["step_id"] == "ota_stage1", result
    return result


async def test_stage1_errors_and_success(
    hass: HomeAssistant, entry: MockConfigEntry, tmp_path: Path
) -> None:
    image = tmp_path / "stage1.bin"
    image.write_bytes(b"firmware")
    digest = hashlib.sha256(b"firmware").hexdigest()
    result = await to_stage1(hass, entry)
    good = {"stage1_bin_path": str(image), "stage1_sha256": digest}
    for bad in (
        {**good, "stage1_sha256": "abc"},
        {**good, "stage1_bin_path": str(tmp_path / "none.bin")},
    ):
        result = await opt(hass, result, bad)
        assert result["errors"] == {"base": "ota_safety_abort"}
    with patch.object(cf, "OTA_MAX_IMAGE_SIZE_BYTES", 2):
        result = await opt(hass, result, good)
        assert result["errors"] == {"base": "ota_safety_abort"}
    with patch.object(cf, "async_run_stage1_ota", AsyncMock(side_effect=RuntimeError)):
        result = await opt(hass, result, good)
        assert result["errors"] == {"base": "ota_failed"}
    hub = entry.runtime_data
    with patch.object(type(hub), "ota_in_progress", True):
        result = await opt(hass, result, good)
        assert result["errors"] == {"base": "ota_in_progress"}
    run = AsyncMock()
    with patch.object(cf, "async_run_stage1_ota", run):
        result = await opt(hass, result, good)
    assert result["step_id"] == "ota_backup"
    assert run.await_args.kwargs["hostname"] == BROKER_HOST


BACKUP = {"stage1_host": "192.0.2.20", "stage1_port": 80, "stage1_token": "token-1"}


async def to_backup(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    ready_robot(entry.runtime_data)
    await entry.runtime_data.checkpoints.async_update(SERIAL, ble_paired=True)
    result = await menu(hass, entry, "upgrade_esphome")
    return await opt(hass, result, {"serial": SERIAL, "resume_backup": True})


async def test_backup_errors_then_stage2_and_return_to_stock(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    hub = entry.runtime_data
    result = await to_backup(hass, entry)
    reverted = OtaSafetyAbortError("partition_mismatch", "bad", reverted_to_stock=True)
    with patch.object(cf, "async_backup_and_verify_stage1", AsyncMock(side_effect=reverted)):
        result = await opt(hass, result, BACKUP)
    assert result["errors"] == {"base": "backup_safety_abort"}
    assert not hub.checkpoints.peek(SERIAL).stage1_flashed
    with patch.object(cf, "async_backup_and_verify_stage1", AsyncMock(side_effect=RuntimeError)):
        result = await opt(hass, result, BACKUP)
    assert result["errors"] == {"base": "backup_failed"}

    backup = AsyncMock(return_value=SimpleNamespace(path=hub.backup_dir / "b.bin", sha256="ab"))
    with (
        patch.object(cf, "async_backup_and_verify_stage1", backup),
        patch.object(cf, "verify_backup_gate", MagicMock()),
    ):
        result = await opt(hass, result, BACKUP)
        assert result["step_id"] == "ota_stage2"
        result = await opt(
            hass, result,
            {"stage2_action": "yaml", "device_name": "poobot", "friendly_name": "Poobot",
             "enable_ble_proxy": False},
        )
        assert "substitutions:" in result["description_placeholders"]["generated_yaml"]
        with patch.object(
            cf, "async_trigger_boot_stock", AsyncMock(side_effect=OSError("down"))
        ):
            result = await opt(hass, result, {"stage2_action": "return_to_stock"})
        assert result["errors"] == {"base": "boot_stock_failed"}
        boot = AsyncMock()
        with patch.object(cf, "async_trigger_boot_stock", boot):
            result = await opt(hass, result, {"stage2_action": "return_to_stock"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert boot.await_args.kwargs["host"] == BACKUP["stage1_host"]
    checkpoint = hub.checkpoints.peek(SERIAL)
    assert not checkpoint.backup_verified and checkpoint.stage1_token == ""


async def test_stage2_requires_the_backup_on_disk(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    hub = entry.runtime_data
    await hub.checkpoints.async_update(SERIAL, backup_verified=True)
    result = await menu(hass, entry, "upgrade_esphome")
    with patch.object(cf, "verify_backup_gate", MagicMock()):
        result = await opt(hass, result, {"serial": SERIAL})
    assert result["step_id"] == "ota_stage2"
    result = await opt(hass, result, {"stage2_action": "yaml"})
    assert result["step_id"] == "ota_backup"
    flow = hass.config_entries.options._progress[result["flow_id"]]
    await hub.checkpoints.async_reset(SERIAL)
    result = await flow.async_step_ota_stage2()
    assert result["step_id"] == "ota_backup"


@pytest.mark.parametrize("step_id", ["pair_credentials", "ota_stage1", "ota_backup", "ota_stage2"])
async def test_later_steps_abort_if_the_hub_unloads_midway(
    hass: HomeAssistant, entry: MockConfigEntry, step_id: str
) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    flow = hass.config_entries.options._progress[result["flow_id"]]
    await hass.config_entries.async_unload(entry.entry_id)
    result = await getattr(flow, f"async_step_{step_id}")()
    assert result["reason"] == "hub_not_loaded"


async def test_support_report_step(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    result = await menu(hass, entry, "support_report")
    result = await opt(hass, result, {"note": "it broke", "done": False})
    report = result["data_schema"]({})["report_text"]
    assert "it broke" in report
    result = await opt(hass, result, {"done": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_certificate_status_step(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hub = entry.runtime_data
    result = await menu(hass, entry, "cert_status")
    assert result["description_placeholders"]["hostname"] == BROKER_HOST
    with patch.object(hub, "async_renew_certificate", AsyncMock(side_effect=OSError("x"))):
        result = await opt(hass, result, {"renew_now": True})
    assert result["errors"] == {"base": "cert_renew_failed"}
    result = await opt(hass, result, {"renew_now": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
