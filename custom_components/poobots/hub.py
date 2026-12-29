"""Central Poobots hub: certificates, mTLS MQTT broker, OTA checkpoints and reports."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .acme import CertProvisionError
from .certs import CertStatus, PoobotsCertStore
from .const import (
    CERT_MODE_ESPHOME_ONLY,
    CERT_MODE_MANUAL,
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
from .diary import Diary
from .entity import software_version
from .mqtt_server import PoobotsDevice, PoobotsMqttBroker, robot_tag
from .ota_manager import (
    CheckpointStore,
    LocalOtaHttpsServer,
    OtaPreflightResult,
    OtaSafetyAbortError,
    evaluate_device_preflight,
)
from .support_report import EsphomeDeviceFacts, build_support_report

_LOGGER = logging.getLogger(__name__)
CERT_CHECK_INTERVAL = timedelta(hours=12)

ISSUE_CERT_INVALID = "certificate_invalid"
ISSUE_CERT_EXPIRING = "certificate_expiring"
ISSUE_CERT_RENEWAL_FAILED = "certificate_renewal_failed"
ISSUE_CA_CORRUPT = "device_ca_corrupt"
CERT_ISSUES = (ISSUE_CERT_INVALID, ISSUE_CERT_EXPIRING, ISSUE_CERT_RENEWAL_FAILED)

type PoobotsConfigEntry = ConfigEntry[PoobotsHub]


class PoobotsHub:
    """Lifecycle owner for the Poobots hub config entry."""

    def __init__(self, hass: HomeAssistant, entry: PoobotsConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.cert_store = PoobotsCertStore.from_hass(hass)
        self.checkpoints = CheckpointStore(
            store=Store(hass, STORAGE_VERSION, STORAGE_STATE_KEY, private=True)
        )
        self.broker = PoobotsMqttBroker(self.cert_store, port=self._option(CONF_MQTT_PORT, DEFAULT_MQTT_PORT))
        self.ota_https_port = self._option(CONF_OTA_HTTPS_PORT, DEFAULT_OTA_HTTPS_PORT)
        self.backup_dir = Path(hass.config.path(".storage", DOMAIN, "backups"))
        self._ota_server: LocalOtaHttpsServer | None = None
        self._unsubscribe: list[Any] = []
        self._pushed_sw_version: dict[str, str] = {}
        self.diary = Diary(hass, entry)

    def _option(self, key: str, default: int) -> int:
        return int(self.entry.options.get(key, self.entry.data.get(key, default)))

    @property
    def is_esphome_only(self) -> bool:
        return self.entry.data.get(CONF_CERT_MODE) == CERT_MODE_ESPHOME_ONLY

    @property
    def broker_host(self) -> str:
        if self.is_esphome_only:
            return ""
        return self.cert_store.get_status().hostname or str(
            self.entry.data.get(CONF_BROKER_HOST, "")
        ).strip()

    def certificate_summary(self) -> dict[str, object]:
        """Certificate health for status, diagnostics and reports."""
        if self.is_esphome_only:
            return {
                "mode": "not_used",
                "hostname": "",
                "valid": None,
                "days_remaining": None,
                "needs_renewal": False,
                "error": None,
            }
        status = self.cert_store.get_status()
        return {
            "mode": status.mode,
            "hostname": status.hostname,
            "valid": status.valid,
            "days_remaining": status.days_remaining,
            "needs_renewal": status.needs_renewal,
            "error": status.error,
        }

    async def async_start(self) -> None:
        """Load checkpoints and certificate, then start the local broker."""
        await self.checkpoints.async_load()
        if self.is_esphome_only:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CA_CORRUPT)
            self._clear_certificate_issues()
            _LOGGER.debug("ESPHome-only mode: card and support reports active, no broker")
            return

        await self._async_load_certificates()
        for serial, checkpoint in self.checkpoints.all().items():
            self.broker.seed_device(
                serial,
                esp_version=checkpoint.esp_version or None,
                mainboard_version=checkpoint.mainboard_version or None,
            )

        status = self.cert_store.get_status()
        if status.valid:
            await self._async_start_broker()
        else:
            _LOGGER.warning("MQTT broker not started: the server certificate is not usable")

        self._unsubscribe.append(self.broker.register_listener(self._on_robot_update))
        self._unsubscribe.append(
            async_track_time_interval(
                self.hass, self._async_scheduled_certificate_check, CERT_CHECK_INTERVAL
            )
        )
        self._update_certificate_issues(status)
        if not status.valid or status.needs_renewal:
            self.entry.async_create_background_task(
                self.hass, self.async_check_certificate(), "poobots certificate check"
            )

    async def _async_load_certificates(self) -> None:
        """Load the stored keys; a damaged robot CA stops setup and is never replaced."""
        try:
            await self.cert_store.async_load()
        except CertProvisionError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_CA_CORRUPT,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_CA_CORRUPT,
            )
            raise ConfigEntryError(
                translation_domain=DOMAIN, translation_key=ISSUE_CA_CORRUPT
            ) from err
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_CA_CORRUPT)

    async def _async_start_broker(self) -> None:
        try:
            await self.broker.async_start()
        except (OSError, CertProvisionError) as err:  # ssl.SSLError is an OSError
            await self.broker.async_stop()
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="broker_start_failed",
                translation_placeholders={"port": str(self.broker.port), "error": str(err)},
            ) from err

    @callback
    def _on_robot_update(self, dev: PoobotsDevice) -> None:
        """Persist the connection checkpoint and firmware versions when they change."""
        checkpoint = self.checkpoints.peek(dev.serial)
        updates: dict[str, Any] = {}
        if dev.connected and not (checkpoint and checkpoint.mqtt_connected):
            updates[CHECKPOINT_MQTT_CONNECTED] = True
        for name, value in (
            ("esp_version", dev.state.esp_version),
            ("mainboard_version", dev.state.mainboard_version),
        ):
            if value and (checkpoint is None or getattr(checkpoint, name) != value):
                updates[name] = value
        if updates:
            self.entry.async_create_task(
                self.hass,
                self.checkpoints.async_update(dev.serial, **updates),
                "poobots checkpoint",
            )
        self._update_device_version(dev)

    @callback
    def _update_device_version(self, dev: PoobotsDevice) -> None:
        version = software_version(dev.state)
        if version is None or self._pushed_sw_version.get(dev.serial) == version:
            return
        registry = dr.async_get(self.hass)
        if device := registry.async_get_device_by_identifier(
            (DOMAIN, dev.serial), self.entry.entry_id
        ):
            registry.async_update_device(device.id, sw_version=version)
            self._pushed_sw_version[dev.serial] = version

    async def _async_scheduled_certificate_check(self, _now: datetime) -> None:
        await self.async_check_certificate()

    async def async_check_certificate(self) -> None:
        """Renew the server certificate before expiry and keep repair issues current."""
        renewal_failed = False
        try:
            session = async_get_clientsession(self.hass)
            if await self.cert_store.async_renew_if_needed(session):
                _LOGGER.info("Server certificate renewed")
                await self._async_apply_certificate()
        except Exception:  # a background task boundary: report and retry next interval
            _LOGGER.exception("Automatic certificate renewal failed")
            renewal_failed = True
        status = self.cert_store.get_status()
        if status.valid and not self.broker.is_running:
            try:
                await self.broker.async_start()
            except (OSError, CertProvisionError):
                _LOGGER.exception("The MQTT broker could not be started")
        self._update_certificate_issues(status, renewal_failed=renewal_failed)

    async def async_renew_certificate(self) -> bool:
        """Force a renewal and swap it into the running broker. Raises on failure."""
        session = async_get_clientsession(self.hass)
        renewed = await self.cert_store.async_renew_if_needed(session, force=True)
        if renewed:
            await self._async_apply_certificate()
            self._update_certificate_issues(self.cert_store.get_status())
        return renewed

    async def _async_apply_certificate(self) -> None:
        if self.broker.is_running:
            await self.broker.async_reload_tls()
        else:
            await self.broker.async_start()

    def _clear_certificate_issues(self) -> None:
        for issue_id in CERT_ISSUES:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def _update_certificate_issues(
        self, status: CertStatus, *, renewal_failed: bool = False
    ) -> None:
        active: str | None = None
        severity = ir.IssueSeverity.WARNING
        placeholders = {"days": str(status.days_remaining)}
        if not status.valid:
            active = ISSUE_CERT_INVALID
            severity = ir.IssueSeverity.ERROR
            placeholders = {"error": status.error or "no certificate"}
        elif renewal_failed:
            active = ISSUE_CERT_RENEWAL_FAILED
        elif status.needs_renewal and status.mode == CERT_MODE_MANUAL:
            active = ISSUE_CERT_EXPIRING
        for issue_id in CERT_ISSUES:
            if issue_id != active:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        if active:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                active,
                is_fixable=False,
                severity=severity,
                translation_key=active,
                translation_placeholders=placeholders,
            )

    def ota_preflight(self, serial: str) -> OtaPreflightResult | None:
        """Evaluate the flash guards on live telemetry; None for an unknown robot."""
        dev = self.broker.devices.get(serial)
        return None if dev is None else evaluate_device_preflight(serial, dev)

    @property
    def ota_in_progress(self) -> bool:
        return self._ota_server is not None

    @asynccontextmanager
    async def async_serve_ota(self, server: LocalOtaHttpsServer) -> AsyncIterator[None]:
        """Run the one temporary firmware server for the duration of the block."""
        if self._ota_server is not None:
            raise OtaSafetyAbortError("ota_in_progress", "A wireless flash is already running")
        self._ota_server = server
        try:
            await server.async_start()
            yield
        finally:
            await self.async_stop_ota_server()

    async def async_stop_ota_server(self) -> None:
        """Stop any running temporary local HTTPS OTA server."""
        if (server := self._ota_server) is not None:
            self._ota_server = None
            await server.async_stop()

    async def async_forget_robot(self, serial: str) -> bool:
        """Drop an offline robot; refuse while connected or holding recovery data."""
        dev = self.broker.devices.get(serial)
        if dev is not None and dev.connected:
            return False
        checkpoint = self.checkpoints.peek(serial)
        if checkpoint is not None:
            if checkpoint.stage1_flashed or checkpoint.backup_verified:
                return False
            await self.checkpoints.async_reset(serial)
        self.broker.forget_device(serial)
        self._pushed_sw_version.pop(serial, None)
        _LOGGER.debug("Removed %s", robot_tag(serial))
        return True

    async def async_stop(self, _event: Event | None = None) -> None:
        """Shut down background work, the OTA server and the broker."""
        await self.diary.async_stop()
        while self._unsubscribe:
            self._unsubscribe.pop()()
        await self.async_stop_ota_server()
        await self.broker.async_stop()

    def build_support_report(
        self, *, extra_note: str = "", device: EsphomeDeviceFacts | None = None
    ) -> dict[str, Any]:
        """Build a privacy-scrubbed Markdown support report ready to paste into GitHub."""
        cert = self.certificate_summary()
        cert_info: Mapping[str, object] = {
            "mode": cert["mode"],
            "hostname": cert["hostname"],
            "days_remaining": cert["days_remaining"],
            "error": cert["error"],
            **({} if cert["valid"] is None else {"ready": cert["valid"]}),
        }
        checkpoints = {
            serial: (
                f"hub={cp.hub_ready}, ble={cp.ble_paired}, mqtt={cp.mqtt_connected}, "
                f"stage1={cp.stage1_flashed}, backup={cp.backup_verified}, "
                f"stage2={cp.stage2_complete}"
            )
            for serial, cp in self.checkpoints.all().items()
        }
        private_names: dict[str, str] = {}
        if self.broker_host:
            private_names[self.broker_host] = "[broker-host]"
        if self.hass.config.location_name:
            private_names[self.hass.config.location_name] = "[home]"
        for entry in dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.entry.entry_id
        ):
            if entry.name_by_user:
                private_names[entry.name_by_user] = "[robot name]"
        private_names |= self.diary.private_names()
        return build_support_report(
            ha_version=HA_VERSION,
            integration_version=VERSION,
            cert_status=cert_info,
            devices=self.broker.devices,
            checkpoints=checkpoints,
            extra_names=private_names,
            extra_note=extra_note,
            device=device,
            diary=self.diary.summary(),
        )
