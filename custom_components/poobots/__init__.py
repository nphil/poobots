"""The Poobots (Litter-Robot 4) Home Assistant integration."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from . import websocket_api
from .const import (
    CARD_FILENAME,
    CARD_RESOURCE_URL,
    CARD_STATIC_URL_PATH,
    DOMAIN,
    MACRO_REQUEST_RSSI,
    MACRO_REQUEST_STATE,
    MACRO_REQUEST_VERSIONS,
)
from .hub import PoobotsHub
from .support_report import install_report_log

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.NUMBER,
]

_WWW_DIR = Path(__file__).parent / "www"
_CARD_REGISTERED_KEY = f"{DOMAIN}_card_registered"
_SERVICES_REGISTERED_KEY = f"{DOMAIN}_services_registered"


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve bundled `www/` and register `poobot-card.js` as a Lovelace resource."""
    if hass.data.get(_CARD_REGISTERED_KEY):
        return
    card_path = _WWW_DIR / CARD_FILENAME
    if not card_path.exists():
        _LOGGER.debug("Bundled card not found at %s; skipping auto-registration", card_path)
        return

    # Set guard before first await so concurrent async_setup + async_setup_entry
    # calls cannot race and register duplicate Lovelace resources.
    hass.data[_CARD_REGISTERED_KEY] = True

    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_STATIC_URL_PATH, str(_WWW_DIR), cache_headers=False)]
        )
    except Exception:  # noqa: BLE001
        hass.data[_CARD_REGISTERED_KEY] = False
        _LOGGER.exception("Could not register Poobots static card path")
        return

    try:
        lovelace = hass.data.get("lovelace")
        resources = getattr(lovelace, "resources", None)
        if resources is None:
            return
        if not resources.loaded:
            await resources.async_load()
        existing = list(resources.async_items())
        for item in existing:
            url = str(item.get("url", ""))
            if CARD_STATIC_URL_PATH in url and CARD_FILENAME in url:
                if url != CARD_RESOURCE_URL:
                    await resources.async_update_item(
                        item["id"], {"res_type": "module", "url": CARD_RESOURCE_URL}
                    )
                return
        await resources.async_create_item({"res_type": "module", "url": CARD_RESOURCE_URL})
        _LOGGER.info("Registered bundled Poobots Lovelace card at %s", CARD_RESOURCE_URL)
    except Exception:  # noqa: BLE001
        hass.data[_CARD_REGISTERED_KEY] = False
        _LOGGER.debug("Could not auto-register Poobots Lovelace resource", exc_info=True)


def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain-level services once."""
    if hass.data.get(_SERVICES_REGISTERED_KEY):
        return
    hass.data[_SERVICES_REGISTERED_KEY] = True

    async def _handle_refresh(call: ServiceCall) -> None:
        target_serial = str(call.data.get("serial", "")).strip()
        for entry in hass.config_entries.async_entries(DOMAIN):
            hub: PoobotsHub | None = getattr(entry, "runtime_data", None)
            if hub is None:
                continue
            serials = [target_serial] if target_serial else list(hub.broker.devices.keys())
            for serial in serials:
                if serial in hub.broker.devices:
                    await hub.broker.async_send_commands(
                        serial,
                        [MACRO_REQUEST_STATE, MACRO_REQUEST_VERSIONS, MACRO_REQUEST_RSSI],
                    )

    async def _handle_renew_cert(_call: ServiceCall) -> None:
        for entry in hass.config_entries.async_entries(DOMAIN):
            hub: PoobotsHub | None = getattr(entry, "runtime_data", None)
            if hub is not None:
                await hub.async_renew_cert_now()

    async def _handle_support_report(call: ServiceCall) -> ServiceResponse:
        note = str(call.data.get("note", ""))
        for entry in hass.config_entries.async_entries(DOMAIN):
            hub: PoobotsHub | None = getattr(entry, "runtime_data", None)
            if hub is not None:
                return hub.build_support_report(extra_note=note)
        return {"markdown": "Poobots hub not configured.", "issue_url": "", "redacted": True}

    hass.services.async_register(
        DOMAIN,
        "refresh_state",
        _handle_refresh,
        schema=vol.Schema({vol.Optional("serial"): str}),
    )
    hass.services.async_register(DOMAIN, "renew_certificate", _handle_renew_cert)
    hass.services.async_register(
        DOMAIN,
        "generate_support_report",
        _handle_support_report,
        schema=vol.Schema({vol.Optional("note", default=""): str}),
        supports_response=SupportsResponse.ONLY,
    )


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Set up the Poobots integration domain."""
    install_report_log()
    websocket_api.async_register(hass)
    _async_register_services(hass)
    hass.async_create_background_task(_async_register_card(hass), "poobots register card")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one Poobots hub config entry."""
    install_report_log()
    websocket_api.async_register(hass)
    _async_register_services(hass)
    hass.async_create_background_task(_async_register_card(hass), "poobots register card")

    hub = PoobotsHub(hass, entry)
    await hub.async_start()
    entry.runtime_data = hub

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Poobots hub config entry cleanly."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    hub: PoobotsHub | None = getattr(entry, "runtime_data", None)
    if hub is not None:
        await hub.async_stop()
    return unload_ok
