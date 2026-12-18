"""Redacted diagnostics support for the Poobots integration."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BROKER_HOST,
    CONF_CERT_PEM,
    CONF_EAB_HMAC,
    CONF_EAB_KID,
    CONF_KEY_PEM,
    CONF_RELAY_URL,
    DEFAULT_RELAY_URL,
    DOMAIN,
    VERSION,
)
from .support_report import REPORT_LOG, Redactor, SENSITIVE_DICT_KEYS

TO_REDACT = SENSITIVE_DICT_KEYS | {
    CONF_CERT_PEM,
    CONF_KEY_PEM,
    CONF_EAB_KID,
    CONF_EAB_HMAC,
    CONF_BROKER_HOST,
}


def _safe_device_snapshot(serial: str, dev: Any) -> dict[str, Any]:
    """Extract non-secret telemetry and connectivity fields from a PoobotsDevice."""
    if isinstance(dev, dict):
        return dict(dev)
    state = getattr(dev, "state", None)

    def _pick(*names: str, default: Any = None) -> Any:
        for target in (dev, state):
            if target is None:
                continue
            for name in names:
                val = target.get(name) if isinstance(target, dict) else getattr(target, name, None)
                if val is not None:
                    return val
        return default

    return {
        "serial": serial,
        "name": _pick("name", "friendly_name"),
        "mode": _pick("mode"),
        "reachable": _pick("reachable", "connected", default=False),
        "status": _pick("status", "robot_status"),
        "esp_firmware": _pick("esp_firmware", "esp_version"),
        "mainboard_firmware": _pick("mainboard_firmware", "mainboard_version", "pic_version"),
        "tof_version": _pick("tof_version"),
        "wifi_rssi": _pick("wifi_rssi", "rssi"),
        "waste_drawer_level": _pick("waste_drawer_level"),
        "litter_level": _pick("litter_level"),
        "last_cat_weight": _pick("last_cat_weight", "pet_weight"),
        "clean_cycles": _pick("clean_cycles", "clean_cycle_count"),
        "hopper_connected": _pick("hopper_connected"),
        "hopper_level": _pick("hopper_level"),
        "hopper_status": _pick("hopper_status"),
        "last_seen": _pick("last_seen"),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return strictly redacted diagnostics for a Poobots config entry."""
    hub = getattr(entry, "runtime_data", None)

    private_names: dict[str, str] = {}
    serials: dict[str, str] = {}
    macs: dict[str, str] = {}

    broker_host = entry.data.get(CONF_BROKER_HOST) or entry.options.get(CONF_BROKER_HOST)
    if broker_host:
        private_names[str(broker_host)] = "[host]"
    relay_url = entry.data.get(CONF_RELAY_URL) or entry.options.get(CONF_RELAY_URL)
    if relay_url and str(relay_url) != DEFAULT_RELAY_URL:
        private_names[str(relay_url)] = "[relay_url]"

    broker = getattr(hub, "broker", None) if hub is not None else None
    raw_devices = getattr(broker, "devices", None) if broker is not None else None

    devices_info: list[dict[str, Any]] = []
    if isinstance(raw_devices, dict):
        for idx, (serial, dev) in enumerate(raw_devices.items(), 1):
            serials[str(serial)] = f"[serial {idx}]"
            dev_name = getattr(dev, "name", None)
            if dev_name:
                private_names[str(dev_name)] = f"[robot {idx}]"
            dev_mac = getattr(dev, "mac", None) or getattr(dev, "ble_mac", None)
            if dev_mac:
                macs[str(dev_mac)] = f"[mac {idx}]"
            devices_info.append(_safe_device_snapshot(str(serial), dev))

    redactor = Redactor(names=private_names, serials=serials, macs=macs)

    cert_status: Any = None
    if hub is not None:
        cert_store = getattr(hub, "cert_store", None)
        if cert_store is not None and callable(getattr(cert_store, "get_status", None)):
            cs = cert_store.get_status()
            cert_status = {
                "mode": cs.mode,
                "valid": cs.valid,
                "days_remaining": cs.days_remaining,
                "needs_renewal": cs.needs_renewal,
                "error": cs.error,
            }
        elif callable(getattr(hub, "get_cert_status", None)):
            cert_status = hub.get_cert_status()
        elif hasattr(hub, "cert_status"):
            cert_status = getattr(hub, "cert_status")

    checkpoints: Any = None
    if hub is not None:
        cp_store = getattr(hub, "checkpoints", None)
        if cp_store is not None and callable(getattr(cp_store, "all", None)):
            checkpoints = {
                s: cp.to_dict() if hasattr(cp, "to_dict") else cp
                for s, cp in cp_store.all().items()
            }
        elif cp_store is not None:
            checkpoints = cp_store
        elif callable(getattr(hub, "get_checkpoints", None)):
            checkpoints = hub.get_checkpoints()

    hub_info: dict[str, Any] = {}
    if hub is not None:
        hub_info = {
            "loaded": True,
            "cert_mode": getattr(hub, "cert_mode", entry.data.get("cert_mode")),
            "mqtt_port": getattr(hub, "mqtt_port", None),
            "ota_https_port": getattr(hub, "ota_https_port", None),
            "broker_running": bool(getattr(broker, "is_running", getattr(broker, "running", broker is not None))),
            "device_count": len(devices_info),
            "cert_status": cert_status,
            "checkpoints": checkpoints,
        }

    recent_logs = [
        f"{time.strftime('%m-%d %H:%M:%S', time.gmtime(ts))} {lvl} {mod}: {redactor(msg)[:500]}"
        for ts, lvl, mod, msg in list(REPORT_LOG.entries)[-50:]
    ]

    payload: dict[str, Any] = {
        "integration": {
            "domain": DOMAIN,
            "version": VERSION,
        },
        "entry": {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "hub": hub_info,
        "devices": devices_info,
        "recent_logs": recent_logs,
    }

    return redactor.redact_obj(async_redact_data(payload, TO_REDACT))
