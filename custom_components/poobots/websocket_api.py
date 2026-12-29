"""Home Assistant WebSocket API and authenticated backup download view for Poobots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import KEY_HASS, KEY_HASS_USER, HomeAssistantView
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN, NOBODY
from .diary import SUBSCRIBERS, Diary, Subscriber
from .hub import PoobotsHub
from .ota_manager import (
    OtaSafetyAbortError,
    RobotCheckpoint,
    generate_stage2_yaml,
    verify_backup_gate,
)
from .pictures import PreviewView, VisitPictureView, VisitVideoView
from .support_report import async_esphome_device_facts
from .visits import Box

if TYPE_CHECKING:  # Home Assistant 2026.12 types its schemas with probatio,
    import probatio as vol  # which serves `voluptuous` at runtime.
else:
    import voluptuous as vol


def _loaded_hubs(hass: HomeAssistant) -> list[PoobotsHub]:
    return [entry.runtime_data for entry in hass.config_entries.async_loaded_entries(DOMAIN)]


def _require_hub(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> PoobotsHub | None:
    """The requested (or only) loaded hub; sends the error when there is none."""
    entry_id = msg.get("entry_id")
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        if not entry_id or entry.entry_id == entry_id:
            hub: PoobotsHub = entry.runtime_data
            return hub
    connection.send_error(msg["id"], "not_loaded", "Poobots integration is not loaded.")
    return None


class PoobotsBackupDownloadView(HomeAssistantView):
    """Authenticated admin-only endpoint to download a verified 8 MiB stock flash backup."""

    url = "/api/poobots/backup/{serial}"
    name = "api:poobots:backup"
    requires_auth = True

    async def get(self, request: web.Request, serial: str) -> web.StreamResponse:
        user = request.get(KEY_HASS_USER)
        if user is None or not user.is_admin:
            return web.Response(status=403, text="Admin privileges required.")

        clean_serial = "".join(ch for ch in serial if ch.isalnum() or ch in ("-", "_"))
        if not clean_serial or clean_serial != serial:
            return web.Response(status=400, text="Invalid serial parameter.")

        hass = request.app[KEY_HASS]
        for hub in _loaded_hubs(hass):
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
    if (hub := _require_hub(hass, connection, msg)) is None:
        return

    cert = hub.certificate_summary()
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
            "cert": {key: value for key, value in cert.items() if key != "hostname"},
            "robots": robots,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/support_report",
        vol.Optional("entry_id"): str,
        vol.Optional("note", default=""): str,
        vol.Optional("device_id"): str,
    }
)
@callback
def ws_support_report(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Build a privacy-redacted Markdown report ready to paste into a GitHub issue."""
    if (hub := _require_hub(hass, connection, msg)) is None:
        return
    device = None
    if device_id := msg.get("device_id"):
        try:
            device = async_esphome_device_facts(hass, device_id)
        except LookupError:
            connection.send_error(msg["id"], "unknown_device", "That device does not exist.")
            return
    connection.send_result(
        msg["id"], hub.build_support_report(extra_note=msg["note"], device=device)
    )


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
    if (hub := _require_hub(hass, connection, msg)) is None:
        return

    serial = msg["serial"].strip().upper()
    res = hub.ota_preflight(serial)
    if res is None:
        connection.send_error(msg["id"], "unknown_robot", "That robot is not known to the hub.")
        return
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
    if (hub := _require_hub(hass, connection, msg)) is None:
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
    )
    connection.send_result(
        msg["id"],
        {
            "serial": serial,
            "backup_sha256": cp.backup_sha256,
            "yaml": yaml_text,
        },
    )


def _require_box(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> tuple[Diary, Box] | None:
    """The litter box of `device_id` (or the first); sends the error when there is none."""
    for hub in _loaded_hubs(hass):
        if box := hub.diary.box_for(msg.get("device_id")):
            return hub.diary, box
    connection.send_error(msg["id"], "not_set_up", "No litter box is set up for this.")
    return None


@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/diary", vol.Optional("device_id"): str}
)
@callback
def ws_diary(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Subscribe to a litter box's visits; stays subscribed when the integration reloads."""
    if (found := _require_box(hass, connection, msg)) is None:
        return
    diary, box = found

    @callback
    def _send(message: dict[str, Any]) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], message))

    subscriber = Subscriber(msg.get("device_id"), _send)
    subscribers = hass.data.setdefault(SUBSCRIBERS, set())
    subscribers.add(subscriber)
    connection.subscriptions[msg["id"]] = callback(lambda: subscribers.discard(subscriber))
    connection.send_result(msg["id"])
    _send(diary.everything(box))


@websocket_api.websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/visit/name",
        vol.Required("visit"): str,
        vol.Required("cat"): vol.Any(str, None),
        vol.Optional("device_id"): str,
    }
)
@callback
def ws_visit_name(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """A person says who a visit was: a cat, nobody, or not known."""
    if (found := _require_box(hass, connection, msg)) is None:
        return
    diary, box = found
    if msg["cat"] not in (None, NOBODY) and msg["cat"] not in diary.cats:
        connection.send_error(msg["id"], "unknown_cat", "That cat does not exist.")
        return
    visit = next((v for v in diary.visits[box.id] if v.id == msg["visit"]), None)
    if visit is None:
        connection.send_error(msg["id"], "no_visit", "That visit does not exist.")
        return
    diary.name(box.id, visit, msg["cat"], "person")
    connection.send_result(msg["id"])


@callback
def async_register(hass: HomeAssistant) -> None:
    """Register the WebSocket commands and the views (once, at setup)."""
    websocket_api.async_register_command(hass, ws_status)
    websocket_api.async_register_command(hass, ws_support_report)
    websocket_api.async_register_command(hass, ws_ota_preflight)
    websocket_api.async_register_command(hass, ws_stage2_yaml)
    websocket_api.async_register_command(hass, ws_diary)
    websocket_api.async_register_command(hass, ws_visit_name)
    hass.http.register_view(PoobotsBackupDownloadView())
    hass.http.register_view(VisitPictureView())
    hass.http.register_view(VisitVideoView())
    hass.http.register_view(PreviewView())
