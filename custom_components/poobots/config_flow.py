"""Config flow and guided onboarding / anti-brick OTA options flow for Poobots."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import re
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .acme import CertProvisionError, async_verify_dns
from .ble_provisioning import (
    LR4BleProvisionError,
    async_discover_lr4,
    async_provision_lr4,
    async_scan_robot_wifi,
)
from .certs import PoobotsCertStore
from .const import (
    CERT_MODE_AWS_ACME,
    CERT_MODE_ESPHOME_ONLY,
    CERT_MODE_MANUAL,
    CERT_MODE_RELAY,
    CHECKPOINT_BACKUP_VERIFIED,
    CHECKPOINT_BLE_PAIRED,
    CHECKPOINT_HUB_READY,
    CHECKPOINT_STAGE1_FLASHED,
    CONF_ACME_DIRECTORY,
    CONF_BROKER_HOST,
    CONF_CERT_MODE,
    CONF_CERT_PEM,
    CONF_EAB_HMAC,
    CONF_EAB_KID,
    CONF_KEY_PEM,
    CONF_MQTT_PORT,
    CONF_OTA_HTTPS_PORT,
    CONF_RELAY_URL,
    CONF_SKIP_DNS_CHECK,
    DEFAULT_MQTT_PORT,
    DEFAULT_OTA_HTTPS_PORT,
    DEFAULT_RELAY_URL,
    DEFAULT_STAGE1_HTTP_PORT,
    DOMAIN,
    ISSUES_URL,
)
from .hub import PoobotsHub
from .ota_manager import (
    LocalOtaHttpsServer,
    OtaSafetyAbortError,
    async_backup_and_verify_stage1,
    async_trigger_boot_stock,
    evaluate_ota_preflight,
    generate_stage2_yaml,
    validate_firmware_image,
    verify_backup_gate,
)

_LOGGER = logging.getLogger(__name__)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


class PoobotsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Initial Hub & Amazon Root CA 1 certificate setup wizard (Openix pattern)."""

    VERSION = 1

    def __init__(self) -> None:
        self._cert_mode: str = CERT_MODE_RELAY
        self._mqtt_port: int = DEFAULT_MQTT_PORT
        self._ota_https_port: int = DEFAULT_OTA_HTTPS_PORT
        self._broker_host: str = ""
        self._relay_url: str = DEFAULT_RELAY_URL
        self._resolved_ips: list[str] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return PoobotsOptionsFlow(config_entry)

    async def async_step_bluetooth(self, discovery_info: Any) -> ConfigFlowResult:
        """Handle automatic HA Bluetooth discovery of a Litter-Robot 4 in pairing mode."""
        if self._async_current_entries():
            return self.async_abort(reason="already_configured_use_options")
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Choose Amazon Root CA 1 certificate mode and local hub ports."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            self._cert_mode = str(user_input[CONF_CERT_MODE])
            self._mqtt_port = int(user_input[CONF_MQTT_PORT])
            self._ota_https_port = int(user_input[CONF_OTA_HTTPS_PORT])
            if self._cert_mode == CERT_MODE_ESPHOME_ONLY:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Poobots (ESPHome Card & Tools)",
                    data={
                        CONF_CERT_MODE: CERT_MODE_ESPHOME_ONLY,
                        CONF_BROKER_HOST: "",
                        CONF_MQTT_PORT: self._mqtt_port,
                        CONF_OTA_HTTPS_PORT: self._ota_https_port,
                        CHECKPOINT_HUB_READY: True,
                    },
                )
            if self._cert_mode == CERT_MODE_RELAY:
                return await self.async_step_relay()
            if self._cert_mode == CERT_MODE_AWS_ACME:
                return await self.async_step_aws_acme()
            return await self.async_step_manual()

        schema = vol.Schema(
            {
                vol.Required(CONF_CERT_MODE, default=CERT_MODE_RELAY): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=CERT_MODE_RELAY,
                                label="Quick Setup — Automatic Amazon Root CA 1 cert via poobots.15ch.uk (Recommended)",
                            ),
                            SelectOptionDict(
                                value=CERT_MODE_AWS_ACME,
                                label="Your Own Domain — Free AWS ACM Public ACME",
                            ),
                            SelectOptionDict(
                                value=CERT_MODE_MANUAL,
                                label="Your Own Domain — Bring Your Own Certificate",
                            ),
                            SelectOptionDict(
                                value=CERT_MODE_ESPHOME_ONLY,
                                label="ESPHome Only — Auto-register Poobot Card & Support Reports (no local MQTT broker)",
                            ),
                        ],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(CONF_MQTT_PORT, default=DEFAULT_MQTT_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=1024, max=65535)
                ),
                vol.Required(CONF_OTA_HTTPS_PORT, default=DEFAULT_OTA_HTTPS_PORT): vol.All(
                    vol.Coerce(int), vol.Range(min=443, max=65535)
                ),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_relay(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2a: Quick Setup via stateless CSR relay (private key stays inside HA)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._relay_url = str(user_input[CONF_RELAY_URL]).strip().rstrip("/")
            cert_store = PoobotsCertStore.from_hass(self.hass)
            await cert_store.async_load()
            try:
                session = async_get_clientsession(self.hass)
                result = await cert_store.async_provision_relay(session, self._relay_url)
                self._broker_host = result.hostname
                return await self.async_step_dns_check()
            except CertProvisionError as err:
                _LOGGER.warning("Relay certificate provisioning failed: %s", err)
                errors["base"] = err.error_code or "cert_error"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected relay certificate error")
                errors["base"] = "cert_error"

        schema = vol.Schema(
            {
                vol.Required(CONF_RELAY_URL, default=self._relay_url): str,
            }
        )
        return self.async_show_form(step_id="relay", data_schema=schema, errors=errors)

    async def async_step_aws_acme(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2b: Bring your own domain with AWS ACM Public ACME."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_BROKER_HOST]).strip().lower()
            directory = str(user_input[CONF_ACME_DIRECTORY]).strip()
            eab_kid = str(user_input[CONF_EAB_KID]).strip()
            eab_hmac = str(user_input[CONF_EAB_HMAC]).strip()
            cert_store = PoobotsCertStore.from_hass(self.hass)
            await cert_store.async_load()
            try:
                session = async_get_clientsession(self.hass)
                result = await cert_store.async_provision_aws_acme(
                    session,
                    hostname=host,
                    directory_url=directory,
                    eab_kid=eab_kid,
                    eab_hmac=eab_hmac,
                )
                self._broker_host = result.hostname
                return await self.async_step_dns_check()
            except CertProvisionError as err:
                _LOGGER.warning("AWS ACME provisioning failed: %s", err)
                errors["base"] = err.error_code or "cert_error"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected AWS ACME error")
                errors["base"] = "cert_error"

        schema = vol.Schema(
            {
                vol.Required(CONF_BROKER_HOST): str,
                vol.Required(CONF_ACME_DIRECTORY): str,
                vol.Required(CONF_EAB_KID): str,
                vol.Required(CONF_EAB_HMAC): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(step_id="aws_acme", data_schema=schema, errors=errors)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2c: Bring your own Amazon Root CA 1 certificate chain + RSA-2048 key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input[CONF_BROKER_HOST]).strip().lower()
            cert_pem = str(user_input[CONF_CERT_PEM]).strip()
            key_pem = str(user_input[CONF_KEY_PEM]).strip()
            cert_store = PoobotsCertStore.from_hass(self.hass)
            await cert_store.async_load()
            try:
                await cert_store.async_install_manual_cert(
                    hostname=host,
                    fullchain_pem=cert_pem,
                    private_key_pem=key_pem,
                )
                self._broker_host = host
                return await self.async_step_dns_check()
            except CertProvisionError as err:
                _LOGGER.warning("Manual certificate validation failed: %s", err)
                errors["base"] = err.error_code or "cert_error"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected manual certificate error")
                errors["base"] = "cert_error"

        schema = vol.Schema(
            {
                vol.Required(CONF_BROKER_HOST): str,
                vol.Required(CONF_CERT_PEM): TextSelector(TextSelectorConfig(multiline=True)),
                vol.Required(CONF_KEY_PEM): TextSelector(TextSelectorConfig(multiline=True)),
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def async_step_dns_check(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: Live local DNS verification before finalizing the Poobots Hub."""
        errors: dict[str, str] = {}
        ok, ips, err_msg = await async_verify_dns(self._broker_host)
        self._resolved_ips = ips

        if user_input is not None:
            skip = bool(user_input.get(CONF_SKIP_DNS_CHECK, False))
            if ok or skip:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Poobots ({self._broker_host})",
                    data={
                        CONF_CERT_MODE: self._cert_mode,
                        CONF_RELAY_URL: self._relay_url,
                        CONF_BROKER_HOST: self._broker_host,
                        CONF_MQTT_PORT: self._mqtt_port,
                        CONF_OTA_HTTPS_PORT: self._ota_https_port,
                        CHECKPOINT_HUB_READY: True,
                    },
                )
            errors["base"] = "dns_not_resolved"

        schema = vol.Schema({vol.Optional(CONF_SKIP_DNS_CHECK, default=False): bool})
        return self.async_show_form(
            step_id="dns_check",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "hostname": self._broker_host,
                "dns_status": (
                    f"Resolved to {', '.join(ips)}" if ok else (err_msg or "Not resolving yet")
                ),
            },
        )


class PoobotsOptionsFlow(OptionsFlow):
    """Guided onboarding, Option B anti-brick ESPHome upgrade, cert & support report wizard."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        self._entry = config_entry
        self._discovered_ble: list[Any] = []
        self._selected_address: str = ""
        self._scanned_ssids: list[str] = []
        self._ota_serial: str = ""
        self._ota_stage1_ip: str = ""
        self._ota_stage1_port: int = DEFAULT_STAGE1_HTTP_PORT
        self._ota_stage1_token: str = ""
        self._ota_backup_sha256: str = ""
        self._last_error_text: str = ""

    def _hub(self) -> PoobotsHub | None:
        return getattr(self._entry, "runtime_data", None)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Main Poobots wizard menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "pair_robot",
                "upgrade_esphome",
                "support_report",
                "cert_status",
            ],
        )

    # ------------------------------------------------------------------
    # Guided HA Bluetooth Pairing (Option A — 100% Local Stock Firmware)
    # ------------------------------------------------------------------
    async def async_step_pair_robot(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Discover LR4 units in pairing mode via HA Bluetooth / ESPHome BLE proxies."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        self._discovered_ble = await async_discover_lr4(self.hass)

        if user_input is not None:
            if user_input.get("rescan"):
                self._discovered_ble = await async_discover_lr4(self.hass)
            else:
                addr = str(user_input.get("ble_address", "")).strip()
                if not addr:
                    errors["base"] = "no_robot_selected"
                else:
                    self._selected_address = addr
                    if user_input.get("scan_wifi", False):
                        dev = next(
                            (d for d in self._discovered_ble if d.address == addr), None
                        )
                        if dev is not None:
                            try:
                                nets = await async_scan_robot_wifi(dev.ble_device)
                                self._scanned_ssids = [n.ssid for n in nets if n.ssid]
                            except Exception as err:  # noqa: BLE001
                                _LOGGER.warning("Robot Wi-Fi scan failed: %s", err)
                    return await self.async_step_pair_credentials()

        options = [
            SelectOptionDict(
                value=item.address,
                label=f"{item.name} ({item.address}, RSSI {item.rssi} dBm)",
            )
            for item in self._discovered_ble
        ]
        if not options:
            errors["base"] = "no_lr4_found"

        schema = vol.Schema(
            {
                vol.Optional("ble_address"): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                )
                if options
                else str,
                vol.Optional("scan_wifi", default=True): bool,
                vol.Optional("rescan", default=False): bool,
            }
        )
        return self.async_show_form(step_id="pair_robot", data_schema=schema, errors=errors)

    async def async_step_pair_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter LR4 serial & 2.4 GHz Wi-Fi credentials and provision over BLE."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            serial = str(user_input["serial"]).strip().upper()
            ssid = str(user_input["wifi_ssid"]).strip()
            password = str(user_input["wifi_password"])

            dev_info = next(
                (d for d in self._discovered_ble if d.address == self._selected_address),
                None,
            )
            if dev_info is None:
                errors["base"] = "device_disappeared"
            else:
                try:
                    client_cert_pem, client_key_pem = (
                        await hub.cert_store.async_mint_robot_credentials(serial)
                    )
                    ca_cert_pem = hub.cert_store.device_ca_cert_pem
                    await async_provision_lr4(
                        dev_info.ble_device,
                        serial=serial,
                        wifi_ssid=ssid,
                        wifi_password=password,
                        broker_host=hub.broker_host,
                        ca_cert_pem=ca_cert_pem,
                        client_cert_pem=client_cert_pem,
                        client_key_pem=client_key_pem,
                    )
                    hub.broker.seed_device(serial)
                    if len(serial) >= 4 and serial.isalnum():
                        await hub.checkpoints.async_update(
                            serial,
                            **{CHECKPOINT_BLE_PAIRED: True, "last_error": ""},
                        )
                    return self.async_create_entry(title="", data=dict(self._entry.options))
                except LR4BleProvisionError as err:
                    _LOGGER.warning("BLE provisioning failed (%s): %s", err.reason, err)
                    self._last_error_text = f"[{err.reason}] {err}"
                    if len(serial) >= 4 and serial.isalnum():
                        await hub.checkpoints.async_update(
                            serial, last_error=self._last_error_text
                        )
                    errors["base"] = err.reason
                except Exception as err:  # noqa: BLE001
                    _LOGGER.exception("Unexpected BLE provisioning error")
                    self._last_error_text = str(err)
                    errors["base"] = "provision_failed"

        ssid_field: Any = (
            SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=s, label=s) for s in self._scanned_ssids],
                    mode=SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )
            if self._scanned_ssids
            else str
        )
        schema = vol.Schema(
            {
                vol.Required("serial"): str,
                vol.Required("wifi_ssid"): ssid_field,
                vol.Required("wifi_password"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="pair_credentials",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "broker_host": hub.broker_host,
                "last_error": self._last_error_text or "None",
            },
        )

    # ------------------------------------------------------------------
    # Option B — Guided Anti-Brick Wireless ESPHome Upgrade Wizard
    # ------------------------------------------------------------------
    async def async_step_upgrade_esphome(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step B1: Select robot and run strict hardware/firmware/idle preflight guards."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        blocker_summary = "Select a connected Litter-Robot 4 to check hardware eligibility."
        serials = sorted(set(hub.broker.devices.keys()) | set(hub.checkpoints.all().keys()))

        if user_input is not None:
            serial = str(user_input.get("serial", "")).strip()
            self._ota_serial = serial
            cp = hub.checkpoints.peek(serial)

            # Resumable checkpoint shortcut: if Stage 1 already backed up, jump straight to Stage 2!
            backup_ok = False
            if cp is not None:
                try:
                    await self.hass.async_add_executor_job(
                        verify_backup_gate, cp, hub.backup_dir
                    )
                    backup_ok = True
                except OtaSafetyAbortError:
                    backup_ok = False
            if backup_ok and cp is not None:
                self._ota_backup_sha256 = cp.backup_sha256 or ""
                self._ota_stage1_ip = cp.stage1_ip or ""
                self._ota_stage1_port = cp.stage1_port or DEFAULT_STAGE1_HTTP_PORT
                self._ota_stage1_token = cp.stage1_token or ""
                return await self.async_step_ota_stage2()
            if cp is not None and cp.stage1_flashed and user_input.get("resume_backup", False):
                self._ota_stage1_ip = cp.stage1_ip or ""
                self._ota_stage1_port = cp.stage1_port or DEFAULT_STAGE1_HTTP_PORT
                self._ota_stage1_token = cp.stage1_token or ""
                return await self.async_step_ota_backup()

            dev = hub.broker.devices.get(serial)
            if dev is None:
                errors["base"] = "robot_not_connected"
            else:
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
                if res.allowed:
                    return await self.async_step_ota_stage1()
                blocker_summary = "\n".join(
                    f"• {b['code']}: {b.get('detail') or b.get('title', '')}"
                    for b in res.blockers
                )
                errors["base"] = "preflight_blocked"

        if not serials:
            return self.async_abort(reason="no_paired_robots")

        schema = vol.Schema(
            {
                vol.Required("serial", default=serials[0]): SelectSelector(
                    SelectSelectorConfig(
                        options=[SelectOptionDict(value=s, label=s) for s in serials],
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Optional("resume_backup", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="upgrade_esphome",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "blockers": blocker_summary,
                "issues_url": ISSUES_URL,
            },
        )

    async def async_step_ota_stage1(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step B2: Validate Stage 1 image (SHA-256 + 0xE9 magic), serve HTTPS, trigger AWS Job."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            fw_path = Path(str(user_input["stage1_bin_path"]).strip())
            expected_sha = str(user_input.get("stage1_sha256", "")).strip().lower()
            try:
                if not _SHA256_HEX_RE.fullmatch(expected_sha):
                    raise OtaSafetyAbortError(
                        "invalid_sha256",
                        "A valid 64-character hexadecimal SHA-256 checksum is required for Stage 1 OTA.",
                    )
                if not fw_path.is_file():
                    raise OtaSafetyAbortError("file_not_found", f"File not found: {fw_path}")
                raw = await self.hass.async_add_executor_job(fw_path.read_bytes)
                validate_firmware_image(raw, expected_sha256=expected_sha)

                # Re-evaluate live preflight right before serving HTTPS and triggering OTA.
                dev = hub.broker.devices.get(self._ota_serial)
                if dev is None:
                    raise OtaSafetyAbortError(
                        "preflight_changed",
                        "Robot is no longer connected to the local Poobots MQTT hub.",
                    )
                live_preflight = evaluate_ota_preflight(
                    serial=self._ota_serial,
                    esp_version=dev.state.esp_version,
                    mainboard_version=dev.state.mainboard_version,
                    status=dev.state.status,
                    cat_detected=bool(dev.state.cat_detected),
                    bonnet_removed=bool(dev.state.bonnet_removed),
                    fault="motor_fault" if dev.state.motor_fault else None,
                    connected=dev.connected,
                )
                if not live_preflight.allowed:
                    reasons = "; ".join(
                        f"{b['code']}: {b.get('detail') or b.get('title', '')}"
                        for b in live_preflight.blockers
                    )
                    raise OtaSafetyAbortError(
                        "preflight_changed",
                        f"Live robot safety preflight changed before OTA start ({reasons}).",
                    )

                ssl_ctx = await hub.cert_store.async_build_ota_https_ssl_context()
                await hub.async_stop_ota_server()
                srv = LocalOtaHttpsServer(
                    firmware_bytes=raw,
                    ssl_context=ssl_ctx,
                    expected_sha256=expected_sha,
                    port=hub.ota_https_port,
                )
                hub._active_ota_server = srv
                try:
                    await srv.async_start()
                    port_part = "" if srv.port == 443 else f":{srv.port}"
                    firmware_url = f"https://{hub.broker_host}{port_part}{srv.path}"
                    job_id = f"poobots-stage1-{secrets.token_hex(4)}"

                    await hub.broker.async_publish_ota_job(
                        self._ota_serial, job_id, firmware_url
                    )
                    await asyncio.wait_for(srv.download_complete.wait(), timeout=120.0)
                finally:
                    await hub.async_stop_ota_server()

                await hub.checkpoints.async_update(
                    self._ota_serial,
                    **{CHECKPOINT_STAGE1_FLASHED: True, "last_error": ""},
                )
                return await self.async_step_ota_backup()
            except OtaSafetyAbortError as err:
                self._last_error_text = f"[{err.code}] {err}"
                await hub.checkpoints.async_update(
                    self._ota_serial, last_error=self._last_error_text
                )
                errors["base"] = "ota_safety_abort"
            except TimeoutError:
                errors["base"] = "ota_timeout"
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Stage 1 OTA failed")
                self._last_error_text = str(err)
                errors["base"] = "ota_failed"

        schema = vol.Schema(
            {
                vol.Required("stage1_bin_path"): str,
                vol.Required("stage1_sha256"): str,
            }
        )
        return self.async_show_form(
            step_id="ota_stage1",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "serial": self._ota_serial,
                "last_error": self._last_error_text or "None",
            },
        )

    async def async_step_ota_backup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step B3: Audit Stage 1 /info (auto-reverts on mismatch!) + mandatory 8 MiB double-read backup."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            host = str(user_input["stage1_host"]).strip()
            port = int(user_input.get("stage1_port", DEFAULT_STAGE1_HTTP_PORT))
            token = str(user_input["stage1_token"]).strip()
            self._ota_stage1_ip = host
            self._ota_stage1_port = port
            self._ota_stage1_token = token

            try:
                session = async_get_clientsession(self.hass)
                res = await async_backup_and_verify_stage1(
                    session,
                    host=host,
                    port=port,
                    token=token,
                    backup_dir=hub.backup_dir,
                    serial=self._ota_serial,
                )
                self._ota_backup_sha256 = res.sha256
                await hub.checkpoints.async_update(
                    self._ota_serial,
                    **{
                        CHECKPOINT_BACKUP_VERIFIED: True,
                        "backup_path": str(res.path),
                        "backup_sha256": res.sha256,
                        "stage1_ip": host,
                        "stage1_port": port,
                        "stage1_token": token,
                        "last_error": "",
                    },
                )
                return await self.async_step_ota_stage2()
            except OtaSafetyAbortError as err:
                self._last_error_text = f"[{err.code}] {err}"
                updates: dict[str, Any] = {"last_error": self._last_error_text}
                if err.reverted_to_stock:
                    updates.update(
                        {
                            CHECKPOINT_STAGE1_FLASHED: False,
                            "stage1_ip": "",
                            "stage1_port": DEFAULT_STAGE1_HTTP_PORT,
                            "stage1_token": "",
                            CHECKPOINT_BACKUP_VERIFIED: False,
                        }
                    )
                    self._ota_stage1_ip = ""
                    self._ota_stage1_port = DEFAULT_STAGE1_HTTP_PORT
                    self._ota_stage1_token = ""
                await hub.checkpoints.async_update(self._ota_serial, **updates)
                errors["base"] = "backup_safety_abort"
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Stage 1 8 MiB backup failed")
                self._last_error_text = str(err)
                errors["base"] = "backup_failed"

        schema = vol.Schema(
            {
                vol.Required("stage1_host", default=self._ota_stage1_ip): str,
                vol.Required("stage1_port", default=self._ota_stage1_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required("stage1_token", default=self._ota_stage1_token): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="ota_backup",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "serial": self._ota_serial,
                "last_error": self._last_error_text or "None",
            },
        )

    async def async_step_ota_stage2(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step B4: Hard-gated Stage 2 handoff (Device Builder YAML, Improv, or Return to Stock)."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        cp = hub.checkpoints.peek(self._ota_serial)
        if cp is None:
            self._last_error_text = "No verified 8 MiB backup checkpoint found."
            return await self.async_step_ota_backup()
        try:
            await self.hass.async_add_executor_job(verify_backup_gate, cp, hub.backup_dir)
        except OtaSafetyAbortError as err:
            self._last_error_text = str(err)
            return await self.async_step_ota_backup()

        errors: dict[str, str] = {}
        generated_yaml = ""

        if user_input is not None:
            action = str(user_input.get("stage2_action", "yaml"))
            if action == "return_to_stock":
                try:
                    session = async_get_clientsession(self.hass)
                    await async_trigger_boot_stock(
                        session,
                        host=cp.stage1_ip or self._ota_stage1_ip,
                        port=cp.stage1_port or self._ota_stage1_port or DEFAULT_STAGE1_HTTP_PORT,
                        token=cp.stage1_token or self._ota_stage1_token,
                    )
                    await hub.checkpoints.async_update(
                        self._ota_serial,
                        **{
                            CHECKPOINT_STAGE1_FLASHED: False,
                            "stage1_ip": "",
                            "stage1_port": DEFAULT_STAGE1_HTTP_PORT,
                            "stage1_token": "",
                            CHECKPOINT_BACKUP_VERIFIED: False,
                            "last_error": "",
                        },
                    )
                    self._ota_stage1_ip = ""
                    self._ota_stage1_port = DEFAULT_STAGE1_HTTP_PORT
                    self._ota_stage1_token = ""
                    return self.async_create_entry(title="", data=dict(self._entry.options))
                except Exception as err:  # noqa: BLE001
                    self._last_error_text = str(err)
                    errors["base"] = "boot_stock_failed"
            else:
                generated_yaml = generate_stage2_yaml(
                    name=str(user_input.get("device_name", "poobot")),
                    friendly_name=str(user_input.get("friendly_name", "Poobot")),
                    enable_ble_proxy=bool(user_input.get("enable_ble_proxy", False)),
                    enable_stm32_controls=bool(user_input.get("enable_stm32_controls", True)),
                )

        schema = vol.Schema(
            {
                vol.Required("stage2_action", default="yaml"): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value="yaml",
                                label="Generate ESPHome Device Builder YAML (Recommended)",
                            ),
                            SelectOptionDict(
                                value="return_to_stock",
                                label="Return to Stock ESP 1.4.4 Firmware (/boot-stock)",
                            ),
                        ],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional("device_name", default="poobot"): str,
                vol.Optional("friendly_name", default="Poobot"): str,
                vol.Optional("enable_stm32_controls", default=True): bool,
                vol.Optional("enable_ble_proxy", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="ota_stage2",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "serial": self._ota_serial,
                "backup_sha256": cp.backup_sha256,
                "backup_url": f"/api/poobots/backup/{self._ota_serial}",
                "generated_yaml": generated_yaml or "(Submit to generate personalized YAML)",
            },
        )

    # ------------------------------------------------------------------
    # Privacy-First Support Report ("Copy report for GitHub")
    # ------------------------------------------------------------------
    async def async_step_support_report(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a privacy-redacted Markdown report ready to copy & paste into GitHub."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        note = str((user_input or {}).get("note", ""))
        report = hub.build_support_report(extra_note=note)

        if user_input is not None and user_input.get("done", False):
            return self.async_create_entry(title="", data=dict(self._entry.options))

        schema = vol.Schema(
            {
                vol.Optional("note", default=note): str,
                vol.Optional("report_text", default=report["markdown"]): TextSelector(
                    TextSelectorConfig(multiline=True)
                ),
                vol.Optional("done", default=True): bool,
            }
        )
        return self.async_show_form(
            step_id="support_report",
            data_schema=schema,
            description_placeholders={
                "issue_url": report["issue_url"],
                "entries": str(report.get("entries_included", 0)),
            },
        )

    # ------------------------------------------------------------------
    # Certificate Status & Manual Renewal
    # ------------------------------------------------------------------
    async def async_step_cert_status(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Inspect Amazon Root CA 1 certificate health and optionally renew immediately."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("renew_now", False):
                try:
                    await hub.async_renew_cert_now()
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Manual certificate renewal failed: %s", err)
                    errors["base"] = "cert_renew_failed"
            if not errors:
                return self.async_create_entry(title="", data=dict(self._entry.options))

        status = hub.cert_store.get_status()
        schema = vol.Schema({vol.Optional("renew_now", default=False): bool})
        return self.async_show_form(
            step_id="cert_status",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "hostname": status.hostname or "(not configured)",
                "mode": status.mode or "(unknown)",
                "valid": "Valid" if status.valid else f"Invalid ({status.error})",
                "days": str(status.days_remaining) if status.days_remaining is not None else "n/a",
            },
        )
