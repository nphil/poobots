"""Redacted diagnostics for the Poobots config entry."""

from __future__ import annotations

from dataclasses import asdict
import time
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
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
from .hub import PoobotsConfigEntry, PoobotsHub
from .mqtt_server import PoobotsDevice
from .support_report import REPORT_LOG, SENSITIVE_DICT_KEYS, Redactor

TO_REDACT = SENSITIVE_DICT_KEYS | {
    CONF_CERT_PEM,
    CONF_KEY_PEM,
    CONF_EAB_KID,
    CONF_EAB_HMAC,
    CONF_BROKER_HOST,
    "stage1_token",
    "stage1_ip",
    "backup_path",
}


def _device_snapshot(serial: str, dev: PoobotsDevice) -> dict[str, Any]:
    return {
        "serial": serial,
        "connected": dev.connected,
        "reachable": dev.reachable,
        "last_seen": dev.last_seen or None,
        "state": asdict(dev.state),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PoobotsConfigEntry
) -> dict[str, Any]:
    """Return strictly redacted diagnostics for the hub entry."""
    hub: PoobotsHub = entry.runtime_data

    private_names = hub.diary.private_names()
    if host := entry.data.get(CONF_BROKER_HOST):
        private_names[str(host)] = "[host]"
    relay_url = entry.data.get(CONF_RELAY_URL)
    if relay_url and relay_url != DEFAULT_RELAY_URL:
        private_names[str(relay_url)] = "[relay_url]"
    devices = hub.broker.devices
    serials = {serial: f"[serial {index}]" for index, serial in enumerate(devices, 1)}
    redactor = Redactor(names=private_names, serials=serials)

    payload: dict[str, Any] = {
        "integration": {"domain": DOMAIN, "version": VERSION},
        "entry": {
            "title": entry.title,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "hub": {
            "mqtt_port": hub.broker.port,
            "ota_https_port": hub.ota_https_port,
            "broker_running": hub.broker.is_running,
            "certificate": hub.certificate_summary(),
            "checkpoints": {
                serial: checkpoint.to_dict()
                for serial, checkpoint in hub.checkpoints.all().items()
            },
        },
        "devices": [_device_snapshot(serial, dev) for serial, dev in devices.items()],
        "diary": {"cats": len(hub.diary.cats), "litter_boxes": hub.diary.summary()},
        "recent_logs": [
            f"{time.strftime('%m-%d %H:%M:%S', time.gmtime(created))} {level} {module}: "
            f"{redactor(message)[:500]}"
            for created, level, module, message in REPORT_LOG.snapshot()[-50:]
        ],
    }
    result: dict[str, Any] = redactor.redact_obj(async_redact_data(payload, TO_REDACT))
    return result
