"""Home Assistant WebSocket API and authenticated backup download view for Poobots."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiohttp import web
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .ota_manager import (
    OtaSafetyAbortError,
    RobotCheckpoint,
    evaluate_ota_preflight,
    generate_stage2_yaml,
    verify_backup_gate,
)

_LOGGER = logging.getLogger(__name__)
_REGISTERED_KEY = f"{DOMAIN}_ws_registered"


def _iter_hubs(hass: HomeAssistant) -> list[Any]:
    hubs: list[Any] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        hub = getattr(entry, "runtime_data", None)
        if hub is not None:
            hubs.append(hub)
    return hubs


def _find_hub(hass: HomeAssistant, entry_id: str | None = None) -> Any | None:
    if entry_id:
        entry = hass.config_entries.async_get_entry(entry_id)
        return getattr(entry, "runtime_data", None) if entry is not None else None
    hubs = _iter_hubs(hass)
    return hubs[0] if hubs else None


class PoobotsBackupDownloadView(HomeAssistantView):
    """Authenticated admin-only endpoint to download a verified 8 MiB stock flash backup."""

    url = "/api/poobots/backup/{serial}"
    name = "api:poobots:backup"
    requires_auth = True

    async def get(self, request: web.Request, serial: str) -> web.StreamResponse:
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.Response(status=403, text="Admin privileges required.")

        clean_serial = "".join(ch for ch in serial if ch.isalnum() or ch in ("-", "_"))
        if not clean_serial or clean_serial != serial:
            return web.Response(status=400, text="Invalid serial parameter.")

        hass: HomeAssistant = request.app["hass"]
        for hub in _iter_hubs(hass):
            cp = hub.checkpoints.peek(clean_serial)
            if cp is None:
                continue
            try:
                path = await hass.async_add_executor_job(
                    verify_backup_gate, cp, hub.backup_dir
                )
            except OtaSafetyAbortError:
                continue
            headers = {
                "Content-Disposition": f'attachment; filename="{clean_serial}_esp144_8mb_verified.bin"',
                "X-Backup-SHA256": cp.backup_sha256 or "",
            }
            return web.FileResponse(path=path, headers=headers)

        return web.Response(
            status=404,
            text="No verified 8 MiB stock backup found for this serial.",
        )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/status",
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_status(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return Poobots hub health, cert status, connected robots, and checkpoints."""
    hub = _find_hub(hass, msg.get("entry_id"))
    if hub is None:
        connection.send_error(msg["id"], "not_loaded", "Poobots integration is not configured.")
        return

    cert = hub.cert_store.get_status()
    robots: list[dict[str, Any]] = []
    for serial, dev in hub.broker.devices.items():
        cp = hub.checkpoints.peek(serial)
        cp_obj = cp if cp is not None else RobotCheckpoint(serial=serial)
        try:
            await hass.async_add_executor_job(verify_backup_gate, cp_obj, hub.backup_dir)
            backup_ok = True
            backup_reason = ""
        except OtaSafetyAbortError as err:
            backup_ok = False
            backup_reason = str(err)
        cp_dict = cp_obj.to_dict()
        cp_dict.pop("stage1_token", None)
        robots.append(
            {
                "serial": serial,
                "connected": dev.connected,
                "reachable": dev.reachable,
                "esp_version": dev.state.esp_version,
                "mainboard_version": dev.state.mainboard_version,
                "status": dev.state.status,
                "checkpoints": cp_dict,
                "backup_ready": backup_ok,
                "backup_download_url": f"/api/poobots/backup/{serial}" if backup_ok else None,
                "backup_note": backup_reason,
            }
        )

    connection.send_result(
        msg["id"],
        {
            "broker_host": hub.broker_host,
            "mqtt_port": hub.broker.port,
            "ota_https_port": hub.ota_https_port,
            "cert": {
                "mode": cert.mode,
                "valid": cert.valid,
                "days_remaining": cert.days_remaining,
                "needs_renewal": cert.needs_renewal,
                "error": cert.error,
            },
            "robots": robots,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/support_report",
        vol.Optional("entry_id"): str,
        vol.Optional("note", default=""): str,
    }
)
@callback
def ws_support_report(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Build a privacy-redacted Markdown report ready to paste into a GitHub issue."""
    hub = _find_hub(hass, msg.get("entry_id"))
    if hub is None:
        connection.send_error(msg["id"], "not_loaded", "Poobots integration is not configured.")
        return
    report = hub.build_support_report(extra_note=str(msg.get("note", "")))
    connection.send_result(msg["id"], report)


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/ota_preflight",
        vol.Required("serial"): str,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.require_admin
@callback
def ws_ota_preflight(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Evaluate all Option B anti-brick preflight guards for one robot."""
    hub = _find_hub(hass, msg.get("entry_id"))
    if hub is None:
        connection.send_error(msg["id"], "not_loaded", "Poobots integration is not configured.")
        return

    serial = str(msg["serial"]).strip().upper()
    dev = hub.broker.devices.get(serial)
    if dev is None:
        connection.send_error(msg["id"], "unknown_robot", f"Robot {serial!r} is not known to the hub.")
        return

    res = evaluate_ota_preflight(
        serial=serial,
        esp_version=dev.state.esp_version,
        mainboard_version=dev.state.mainboard_version,
        status=dev.state.status,
        cat_detected=bool(dev.state.cat_detected),
        bonnet_removed=bool(dev.state.bonnet_removed),
        fault="motor_fault" if dev.state.motor_fault else None,
        connected=dev.connected,
    )
    connection.send_result(
        msg["id"],
        {
            "serial": serial,
            "allowed": res.allowed,
            "blockers": res.blockers,
            "warnings": res.warnings,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/stage2_yaml",
        vol.Required("serial"): str,
        vol.Optional("name", default="poobot"): str,
        vol.Optional("friendly_name", default="Poobot"): str,
        vol.Optional("enable_ble_proxy", default=False): bool,
        vol.Optional("enable_stm32_controls", default=True): bool,
        vol.Optional("entry_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_stage2_yaml(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Generate personalized Stage 2 ESPHome YAML (only after verified 8 MiB backup!)."""
    hub = _find_hub(hass, msg.get("entry_id"))
    if hub is None:
        connection.send_error(msg["id"], "not_loaded", "Poobots integration is not configured.")
        return

    serial = str(msg["serial"]).strip().upper()
    cp = hub.checkpoints.peek(serial)
    if cp is None:
        connection.send_error(
            msg["id"],
            "backup_required",
            "Stage 2 is blocked until a double-read 8 MiB stock flash backup has been completed and verified.",
        )
        return
    try:
        await hass.async_add_executor_job(verify_backup_gate, cp, hub.backup_dir)
    except OtaSafetyAbortError as err:
        connection.send_error(msg["id"], "backup_required", str(err))
        return

    yaml_text = generate_stage2_yaml(
        name=str(msg["name"]),
        friendly_name=str(msg["friendly_name"]),
        enable_ble_proxy=bool(msg["enable_ble_proxy"]),
        enable_stm32_controls=bool(msg["enable_stm32_controls"]),
    )
    connection.send_result(
        msg["id"],
        {
            "serial": serial,
            "backup_sha256": cp.backup_sha256,
            "yaml": yaml_text,
        },
    )


def async_register(hass: HomeAssistant) -> None:
    """Register Poobots WebSocket commands and authenticated HTTP views once."""
    if hass.data.get(_REGISTERED_KEY):
        return
    hass.data[_REGISTERED_KEY] = True

    websocket_api.async_register_command(hass, ws_status)
    websocket_api.async_register_command(hass, ws_support_report)
    websocket_api.async_register_command(hass, ws_ota_preflight)
    websocket_api.async_register_command(hass, ws_stage2_yaml)
    hass.http.register_view(PoobotsBackupDownloadView())
