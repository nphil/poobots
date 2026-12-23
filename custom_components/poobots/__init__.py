"""The Poobots (Litter-Robot 4) Home Assistant integration."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import aiohttp
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

from . import websocket_api
from .acme import CertProvisionError
from .const import (
    CARD_FILENAME,
    CARD_RESOURCE_URL,
    CARD_STATIC_URL_PATH,
    CERT_MODE_MANUAL,
    DOMAIN,
    REFRESH_COMMANDS,
)
from .hub import CERT_ISSUES, ISSUE_CA_CORRUPT, PoobotsConfigEntry, PoobotsHub
from .support_report import async_esphome_device_facts, install_report_log

if TYPE_CHECKING:  # Home Assistant 2026.12 types its schemas with probatio,
    import probatio as vol  # which serves `voluptuous` at runtime.
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_WWW_DIR = Path(__file__).parent / "www"
ISSUE_CARD_YAML = "card_yaml_mode"
ISSUE_CARD_FAILED = "card_registration_failed"


def _card_issue(hass: HomeAssistant, issue_id: str) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=issue_id,
        translation_placeholders={"url": CARD_RESOURCE_URL},
    )


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the bundled card and add it to the Lovelace resources."""
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_STATIC_URL_PATH, str(_WWW_DIR), cache_headers=False)]
        )
        if (lovelace := hass.data.get(LOVELACE_DATA)) is None:
            _LOGGER.info("Lovelace is not set up; the bundled card was not registered")
            return
        resources = lovelace.resources
        if isinstance(resources, ResourceStorageCollection) and not resources.loaded:
            await resources.async_load()
            resources.loaded = True
        ours = [
            item
            for item in resources.async_items()
            if f"{CARD_STATIC_URL_PATH}/{CARD_FILENAME}" in str(item.get("url", ""))
        ]
        current = any(item.get("url") == CARD_RESOURCE_URL for item in ours)
        if not current:
            if not isinstance(resources, ResourceStorageCollection):
                _card_issue(hass, ISSUE_CARD_YAML)
                return
            data = {"res_type": "module", "url": CARD_RESOURCE_URL}
            if ours:
                await resources.async_update_item(ours[0]["id"], data)
            else:
                await resources.async_create_item(data)
                _LOGGER.info("Registered the Poobots card at %s", CARD_RESOURCE_URL)
    except Exception:  # the card must never stop the integration from loading
        _LOGGER.exception("Could not register the Poobots dashboard card")
        _card_issue(hass, ISSUE_CARD_FAILED)
        return
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CARD_YAML)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CARD_FAILED)


def _error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


def _loaded_hub(hass: HomeAssistant) -> PoobotsHub:
    entries: list[PoobotsConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise _error("not_loaded")
    return entries[0].runtime_data


def _async_register_services(hass: HomeAssistant) -> None:
    """Register the integration's actions; they stay registered without an entry."""

    async def _refresh_state(call: ServiceCall) -> None:
        hub = _loaded_hub(hass)
        if hub.is_esphome_only:
            raise _error("no_stock_robots")
        serial = call.data.get("serial", "").strip().upper()
        if serial and serial not in hub.broker.devices:
            raise _error("unknown_robot")
        serials = [serial] if serial else list(hub.broker.devices)
        if not serials:
            raise _error("no_robots")
        offline: list[str] = []
        for target in serials:
            try:
                await hub.broker.async_send_commands(target, REFRESH_COMMANDS)
            except ConnectionError:
                offline.append(target[-4:])
        if offline:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="robot_offline",
                translation_placeholders={"robots": ", ".join(f"…{tail}" for tail in offline)},
            )

    async def _renew_certificate(_call: ServiceCall) -> None:
        hub = _loaded_hub(hass)
        if hub.is_esphome_only:
            raise _error("certificate_not_used")
        if hub.cert_store.mode == CERT_MODE_MANUAL:
            raise _error("manual_certificate")
        try:
            await hub.async_renew_certificate()
        except (CertProvisionError, aiohttp.ClientError, OSError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="renewal_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _support_report(call: ServiceCall) -> ServiceResponse:
        hub = _loaded_hub(hass)
        device = None
        if device_id := call.data.get("device_id"):
            try:
                device = async_esphome_device_facts(hass, device_id)
            except LookupError as err:
                raise _error("unknown_device") from err
        return hub.build_support_report(extra_note=call.data["note"], device=device)

    hass.services.async_register(
        DOMAIN, "refresh_state", _refresh_state, schema=vol.Schema({vol.Optional("serial"): str})
    )
    async_register_admin_service(
        hass, DOMAIN, "renew_certificate", _renew_certificate, schema=vol.Schema({})
    )
    hass.services.async_register(
        DOMAIN,
        "generate_support_report",
        _support_report,
        schema=vol.Schema({vol.Optional("note", default=""): str, vol.Optional("device_id"): str}),
        supports_response=SupportsResponse.ONLY,
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the domain: card, websocket commands and actions."""
    install_report_log()
    websocket_api.async_register(hass)
    _async_register_services(hass)
    await _async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: PoobotsConfigEntry) -> bool:
    """Set up the hub entry."""
    hub = PoobotsHub(hass, entry)
    await hub.async_start()
    entry.runtime_data = hub
    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, hub.async_stop)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PoobotsConfigEntry) -> bool:
    """Unload the hub; the broker keeps running if a platform refuses to unload."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_stop()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: PoobotsConfigEntry) -> None:
    """Drop repair issues that no longer apply."""
    for issue_id in (*CERT_ISSUES, ISSUE_CA_CORRUPT):
        ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: PoobotsConfigEntry, device: DeviceEntry
) -> bool:
    """Allow removing a robot that is offline and holds no recovery data."""
    for domain, serial in device.identifiers:
        if domain == DOMAIN and not await entry.runtime_data.async_forget_robot(serial):
            return False
    return True
