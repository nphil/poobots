"""Central Poobots Hub coordinating certs, mTLS MQTT broker, OTA checkpoints, and reports."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .certs import PoobotsCertStore
from .const import (
    CERT_MODE_ESPHOME_ONLY,
    CHECKPOINT_MQTT_CONNECTED,
    CONF_BROKER_HOST,
    CONF_CERT_MODE,
    CONF_MQTT_PORT,
    CONF_OTA_HTTPS_PORT,
    DEFAULT_MQTT_PORT,
    DEFAULT_OTA_HTTPS_PORT,
    DOMAIN,
    STORAGE_STATE_KEY,
    STORAGE_VERSION,
    VERSION,
)
from .mqtt_server import PoobotsDevice, PoobotsMqttBroker
from .ota_manager import CheckpointStore, LocalOtaHttpsServer
from .support_report import build_support_report

_LOGGER = logging.getLogger(__name__)
CERT_RENEWAL_CHECK_INTERVAL = timedelta(hours=12)


class PoobotsHub:
    """Lifecycle owner for one Poobots Home Assistant hub config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cert_store = PoobotsCertStore.from_hass(hass)
        self.checkpoints = CheckpointStore(
            store=Store(hass, STORAGE_VERSION, STORAGE_STATE_KEY, private=True)
        )
        mqtt_port = int(
            entry.options.get(
                CONF_MQTT_PORT,
                entry.data.get(CONF_MQTT_PORT, DEFAULT_MQTT_PORT),
            )
        )
        self.ota_https_port = int(
            entry.options.get(
                CONF_OTA_HTTPS_PORT,
                entry.data.get(CONF_OTA_HTTPS_PORT, DEFAULT_OTA_HTTPS_PORT),
            )
        )
        self.broker = PoobotsMqttBroker(self.cert_store, port=mqtt_port)
        self.backup_dir = Path(hass.config.path(".storage", DOMAIN, "backups"))
        self._active_ota_server: LocalOtaHttpsServer | None = None
        self._unsub_renewal: Any = None
        self._unsub_broker_cp: Any = None

    @property
    def is_esphome_only(self) -> bool:
        return str(self.entry.data.get(CONF_CERT_MODE, "")) == CERT_MODE_ESPHOME_ONLY

    @property
    def broker_host(self) -> str:
        if self.is_esphome_only:
            return ""
        status = self.cert_store.get_status()
        if status.hostname:
            return status.hostname
        return str(self.entry.data.get(CONF_BROKER_HOST, "")).strip()

    async def async_start(self) -> None:
        """Load cert store + checkpoints and start the local mTLS MQTT broker."""
        await self.checkpoints.async_load()
        if self.is_esphome_only:
            _LOGGER.info(
                "Poobots started in ESPHome-only mode (card & support reports active; local MQTT broker disabled)"
            )
            return

        await self.cert_store.async_load()

        # Seed previously known robots from checkpoints so entities restore smoothly
        for serial, cp in self.checkpoints.all().items():
            self.broker.seed_device(
                serial,
                esp_version=cp.esp_version or None,
                mainboard_version=cp.mainboard_version or None,
            )

        # Record mqtt_connected checkpoint & live versions whenever a robot reports in
        def _on_device_state(dev: PoobotsDevice) -> None:
            if not dev.serial:
                return
            self.hass.async_create_task(self._async_record_device_checkpoint(dev))

        self._unsub_broker_cp = self.broker.add_state_listener(_on_device_state)

        status = self.cert_store.get_status()
        if status.valid:
            await self.broker.async_start()
        else:
            _LOGGER.warning(
                "Poobots MQTT broker not started: certificate status invalid (%s)",
                status.error,
            )

        self._unsub_renewal = async_track_time_interval(
            self.hass,
            self._async_periodic_cert_check,
            CERT_RENEWAL_CHECK_INTERVAL,
        )

    async def _async_record_device_checkpoint(self, dev: PoobotsDevice) -> None:
        cp = self.checkpoints.get(dev.serial)
        updates: dict[str, Any] = {}
        if dev.connected and not cp.mqtt_connected:
            updates[CHECKPOINT_MQTT_CONNECTED] = True
        if dev.state.esp_version and cp.esp_version != dev.state.esp_version:
            updates["esp_version"] = dev.state.esp_version
        if dev.state.mainboard_version and cp.mainboard_version != dev.state.mainboard_version:
            updates["mainboard_version"] = dev.state.mainboard_version
        if updates:
            await self.checkpoints.async_update(dev.serial, **updates)

    async def _async_periodic_cert_check(self, _now: Any = None) -> None:
        """Renew the Amazon Root CA 1 server cert automatically before expiry."""
        try:
            session = async_get_clientsession(self.hass)
            renewed = await self.cert_store.async_renew_if_needed(session)
            if renewed:
                _LOGGER.info("Poobots server certificate renewed; reloading MQTT TLS")
                await self.broker.async_reload_tls()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Poobots automatic certificate renewal failed: %s", err)

    async def async_renew_cert_now(self) -> bool:
        """Force an immediate certificate renewal and reload broker TLS if updated."""
        if self.is_esphome_only:
            return False
        session = async_get_clientsession(self.hass)
        renewed = await self.cert_store.async_renew_if_needed(session, force=True)
        if renewed:
            await self.broker.async_reload_tls()
        return renewed

    async def async_stop_ota_server(self) -> None:
        """Stop any running temporary local HTTPS OTA server."""
        if self._active_ota_server is not None:
            srv = self._active_ota_server
            self._active_ota_server = None
            await srv.async_stop()

    async def async_stop(self) -> None:
        """Cleanly shut down background tasks, OTA server, and MQTT broker."""
        if self._unsub_renewal is not None:
            self._unsub_renewal()
            self._unsub_renewal = None
        if self._unsub_broker_cp is not None:
            self._unsub_broker_cp()
            self._unsub_broker_cp = None
        await self.async_stop_ota_server()
        await self.broker.async_stop()

    def build_support_report(self, *, extra_note: str = "") -> dict[str, Any]:
        """Build a privacy-scrubbed Markdown support report ready to paste into GitHub."""
        cert_status = self.cert_store.get_status()
        cert_info = {
            "mode": cert_status.mode,
            "hostname": cert_status.hostname,
            "ready": cert_status.valid,
            "days_remaining": cert_status.days_remaining,
            "error": cert_status.error,
        }
        cp_summary = {
            serial: (
                f"hub={cp.hub_ready}, ble={cp.ble_paired}, mqtt={cp.mqtt_connected}, "
                f"stage1={cp.stage1_flashed}, backup={cp.backup_verified}, stage2={cp.stage2_complete}"
            )
            for serial, cp in self.checkpoints.all().items()
        }
        extra_names: dict[str, str] = {}
        if self.broker_host:
            extra_names[self.broker_host] = "[broker-host]"
        if self.hass.config.location_name:
            extra_names[self.hass.config.location_name] = "[home]"
        return build_support_report(
            ha_version=HA_VERSION,
            integration_version=VERSION,
            cert_status=cert_info,
            devices=self.broker.devices,
            checkpoints=cp_summary,
            extra_names=extra_names,
            extra_note=extra_note,
        )
