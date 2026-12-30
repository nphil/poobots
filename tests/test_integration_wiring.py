"""Integration wiring, manifest, translation, asset parity, and HA entity tests."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import re

import pytest
import yaml

from custom_components.poobots import ble_provisioning
from custom_components.poobots.const import DOMAIN, LR4_PROV_SERVICE_UUID, VERSION

REPO_ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_DIR = REPO_ROOT / "custom_components" / "poobots"

ALL_INTEGRATION_MODULES = (
    "custom_components.poobots",
    "custom_components.poobots.cleans",
    "custom_components.poobots.habits",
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
    "custom_components.poobots.event",
    "custom_components.poobots.diary",
    "custom_components.poobots.visits",
    "custom_components.poobots.watcher",
    "custom_components.poobots.roles",
    "custom_components.poobots.recognition",
    "custom_components.poobots.pictures",
    "custom_components.poobots.shelf",
    "custom_components.poobots.videos",
    "custom_components.poobots.media_source",
    "custom_components.poobots.subentry_flows",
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


@pytest.mark.parametrize("name", ["poobot-card.js", "poobot-scrypted.js"])
def test_the_built_files_are_the_same_in_all_three_places(name: str) -> None:
    built = (REPO_ROOT / "www" / name).read_bytes()
    assert built
    assert built == (REPO_ROOT / "dist" / name).read_bytes()
    assert built == (INTEGRATION_DIR / "www" / name).read_bytes()


def test_manifest_version_matches_the_card() -> None:
    package = json.loads((REPO_ROOT / "card" / "package.json").read_text(encoding="utf-8"))
    assert package["version"] == VERSION
    # And the built file is not an older one.
    assert VERSION in (REPO_ROOT / "www" / "poobot-card.js").read_text(encoding="utf-8")


def test_every_error_code_the_flows_can_show_is_translated() -> None:
    strings = json.loads((INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8"))
    reasons = {v for k, v in vars(ble_provisioning).items() if k.startswith("REASON_")}
    codes = set()
    for name in ("acme.py", "certs.py"):
        source = (INTEGRATION_DIR / name).read_text(encoding="utf-8")
        codes |= set(re.findall(r'error_code\s*=\s*"([a-z_]+)"', source))
    assert reasons and codes
    assert not reasons - strings["options"]["error"].keys()
    assert not codes - strings["config"]["error"].keys()
    assert not codes - strings["options"]["error"].keys()


def test_translation_placeholders_have_no_urls() -> None:
    text = (INTEGRATION_DIR / "strings.json").read_text(encoding="utf-8")
    assert "http://" not in text and "https://" not in text
