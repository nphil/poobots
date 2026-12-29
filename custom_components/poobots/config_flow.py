"""Config flow and the guided onboarding / anti-brick OTA options flow."""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

import aiohttp
from bleak.exc import BleakError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
)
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
    DiscoveredLR4,
    LR4BleProvisionError,
    async_discover_lr4,
    async_provision_lr4,
    async_scan_robot_wifi,
    normalize_lr4_serial,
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
    OTA_MAX_IMAGE_SIZE_BYTES,
    SUBENTRY_BOX,
    SUBENTRY_CAT,
)
from .hub import PoobotsHub
from .ota_manager import (
    OtaPreflightResult,
    OtaSafetyAbortError,
    async_backup_and_verify_stage1,
    async_run_stage1_ota,
    async_trigger_boot_stock,
    generate_stage2_yaml,
    verify_backup_gate,
)
from .subentry_flows import BoxFlow, CatFlow

if TYPE_CHECKING:  # Home Assistant 2026.12 types its schemas with probatio,
    import probatio as vol  # which serves `voluptuous` at runtime.
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CERT_MODES = [CERT_MODE_RELAY, CERT_MODE_AWS_ACME, CERT_MODE_MANUAL, CERT_MODE_ESPHOME_ONLY]

# Checkpoint values after the robot is back on (or was never taken off) stock firmware.
_STAGE1_CLEARED: dict[str, Any] = {
    CHECKPOINT_STAGE1_FLASHED: False,
    CHECKPOINT_BACKUP_VERIFIED: False,
    "stage1_ip": "",
    "stage1_port": DEFAULT_STAGE1_HTTP_PORT,
    "stage1_token": "",
}


def _password_field() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _multiline_field() -> TextSelector:
    return TextSelector(TextSelectorConfig(multiline=True))


def _translated_select(
    options: list[str], translation_key: str, mode: SelectSelectorMode = SelectSelectorMode.LIST
) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=options, translation_key=translation_key, mode=mode)
    )


def _read_firmware(path: Path) -> bytes:
    """Read a firmware image, refusing anything too large to be one (executor)."""
    if not path.is_file():
        raise OtaSafetyAbortError("file_not_found", f"File not found: {path}")
    if path.stat().st_size > OTA_MAX_IMAGE_SIZE_BYTES:
        raise OtaSafetyAbortError("image_too_large", "The file is too large for an OTA slot.")
    return path.read_bytes()


def _blockers(result: OtaPreflightResult) -> str:
    return "\n".join(
        f"• {blocker['code']}: {blocker.get('detail') or blocker.get('title', '')}"
        for blocker in result.blockers
    )


class PoobotsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Hub and server certificate setup (and reconfiguration)."""

    VERSION = 1

    def __init__(self) -> None:
        self._cert_mode: str = CERT_MODE_RELAY
        self._mqtt_port: int = DEFAULT_MQTT_PORT
        self._ota_https_port: int = DEFAULT_OTA_HTTPS_PORT
        self._broker_host: str = ""
        self._relay_url: str = DEFAULT_RELAY_URL

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return PoobotsOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_CAT: CatFlow, SUBENTRY_BOX: BoxFlow}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """A Litter-Robot 4 in pairing mode was seen; offer setup once."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how to obtain the certificate, and the local ports."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await self._async_mode_step("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change certificate mode or ports of the existing hub."""
        if user_input is None:
            data = self._get_reconfigure_entry().data
            self._cert_mode = data.get(CONF_CERT_MODE, CERT_MODE_RELAY)
            self._mqtt_port = data.get(CONF_MQTT_PORT, DEFAULT_MQTT_PORT)
            self._ota_https_port = data.get(CONF_OTA_HTTPS_PORT, DEFAULT_OTA_HTTPS_PORT)
            self._relay_url = data.get(CONF_RELAY_URL) or DEFAULT_RELAY_URL
            self._broker_host = data.get(CONF_BROKER_HOST, "")
        return await self._async_mode_step("reconfigure", user_input)

    async def _async_mode_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._cert_mode = user_input[CONF_CERT_MODE]
            self._mqtt_port = user_input[CONF_MQTT_PORT]
            self._ota_https_port = user_input[CONF_OTA_HTTPS_PORT]
            if self._cert_mode == CERT_MODE_ESPHOME_ONLY:
                self._broker_host = ""
                return self._finish("Poobots (ESPHome Card & Tools)")
            if self._cert_mode == CERT_MODE_RELAY:
                return await self.async_step_relay()
            if self._cert_mode == CERT_MODE_AWS_ACME:
                return await self.async_step_aws_acme()
            return await self.async_step_manual()

        schema = vol.Schema(
            {
                vol.Required(CONF_CERT_MODE, default=self._cert_mode): _translated_select(
                    _CERT_MODES, "cert_mode"
                ),
                vol.Required(CONF_MQTT_PORT, default=self._mqtt_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1024, max=65535)
                ),
                vol.Required(CONF_OTA_HTTPS_PORT, default=self._ota_https_port): vol.All(
                    vol.Coerce(int), vol.Range(min=443, max=65535)
                ),
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema)

    def _finish(self, title: str) -> ConfigFlowResult:
        data: dict[str, Any] = {
            CONF_CERT_MODE: self._cert_mode,
            CONF_BROKER_HOST: self._broker_host,
            CONF_MQTT_PORT: self._mqtt_port,
            CONF_OTA_HTTPS_PORT: self._ota_https_port,
            CHECKPOINT_HUB_READY: True,
        }
        if self._cert_mode != CERT_MODE_ESPHOME_ONLY:
            data[CONF_RELAY_URL] = self._relay_url
        if self.source != SOURCE_RECONFIGURE:
            return self.async_create_entry(title=title, data=data)
        entry = self._get_reconfigure_entry()
        if not entry.update_listeners:
            return self.async_update_reload_and_abort(entry, title=title, data=data, options={})
        # A loaded entry reloads itself when it changes; reload also when nothing did.
        if entry.title == title and entry.data == data and not entry.options:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_update_and_abort(entry, title=title, data=data, options={})

    async def _async_provision(
        self, provisioning: Awaitable[str], errors: dict[str, str]
    ) -> ConfigFlowResult | None:
        """Run a certificate step; on success continue to the DNS check."""
        try:
            self._broker_host = await provisioning
        except CertProvisionError as err:
            _LOGGER.warning("Certificate provisioning failed: %s", err)
            errors["base"] = err.error_code or "cert_error"
        except (aiohttp.ClientError, OSError):  # includes TimeoutError and ssl errors
            _LOGGER.warning("Certificate provisioning failed", exc_info=True)
            errors["base"] = "cert_error"
        except Exception:  # a flow step is a boundary: log and show an error
            _LOGGER.exception("Unexpected certificate error")
            errors["base"] = "cert_error"
        else:
            return await self.async_step_dns_check()
        return None

    async def _async_cert_store(self) -> PoobotsCertStore:
        cert_store = PoobotsCertStore.from_hass(self.hass)
        await cert_store.async_load()
        return cert_store

    async def async_step_relay(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Certificate through the stateless relay (the key stays in Home Assistant)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._relay_url = user_input[CONF_RELAY_URL].strip().rstrip("/")
            cert_store = await self._async_cert_store()

            async def _issue() -> str:
                session = async_get_clientsession(self.hass)
                return (await cert_store.async_provision_relay(session, self._relay_url)).hostname

            if result := await self._async_provision(_issue(), errors):
                return result

        schema = vol.Schema({vol.Required(CONF_RELAY_URL, default=self._relay_url): str})
        return self.async_show_form(step_id="relay", data_schema=schema, errors=errors)

    async def async_step_aws_acme(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Own domain with AWS ACM public ACME."""
        errors: dict[str, str] = {}
        if user_input is not None:
            cert_store = await self._async_cert_store()

            async def _issue() -> str:
                return (
                    await cert_store.async_provision_aws_acme(
                        async_get_clientsession(self.hass),
                        hostname=user_input[CONF_BROKER_HOST].strip().lower(),
                        directory_url=user_input[CONF_ACME_DIRECTORY].strip(),
                        eab_kid=user_input[CONF_EAB_KID].strip(),
                        eab_hmac=user_input[CONF_EAB_HMAC].strip(),
                    )
                ).hostname

            if result := await self._async_provision(_issue(), errors):
                return result

        schema = vol.Schema(
            {
                vol.Required(CONF_BROKER_HOST): str,
                vol.Required(CONF_ACME_DIRECTORY): str,
                vol.Required(CONF_EAB_KID): str,
                vol.Required(CONF_EAB_HMAC): _password_field(),
            }
        )
        return self.async_show_form(step_id="aws_acme", data_schema=schema, errors=errors)

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Own certificate chain and RSA-2048 key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            cert_store = await self._async_cert_store()

            async def _install() -> str:
                host: str = user_input[CONF_BROKER_HOST].strip().lower()
                await cert_store.async_install_manual_cert(
                    hostname=host,
                    fullchain_pem=user_input[CONF_CERT_PEM].strip(),
                    private_key_pem=user_input[CONF_KEY_PEM].strip(),
                )
                return host

            if result := await self._async_provision(_install(), errors):
                return result

        schema = vol.Schema(
            {
                vol.Required(CONF_BROKER_HOST): str,
                vol.Required(CONF_CERT_PEM): _multiline_field(),
                vol.Required(CONF_KEY_PEM): _multiline_field(),
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def async_step_dns_check(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Verify the local DNS record before finishing."""
        errors: dict[str, str] = {}
        ok, ips, error_message = await async_verify_dns(self._broker_host)

        if user_input is not None:
            if ok or user_input.get(CONF_SKIP_DNS_CHECK, False):
                return self._finish(f"Poobots ({self._broker_host})")
            errors["base"] = "dns_not_resolved"

        schema = vol.Schema({vol.Optional(CONF_SKIP_DNS_CHECK, default=False): bool})
        return self.async_show_form(
            step_id="dns_check",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "hostname": self._broker_host,
                "dns_status": ", ".join(ips) if ok else (error_message or "—"),
            },
        )


class PoobotsOptionsFlow(OptionsFlow):
    """Pairing, wireless ESPHome upgrade, certificate and support report wizard."""

    def __init__(self) -> None:
        self._discovered_ble: list[DiscoveredLR4] = []
        self._selected_address: str = ""
        self._scanned_ssids: list[str] = []
        self._ota_serial: str = ""
        self._ota_stage1_ip: str = ""
        self._ota_stage1_port: int = DEFAULT_STAGE1_HTTP_PORT
        self._ota_stage1_token: str = ""
        self._last_error_text: str = ""

    def _hub(self) -> PoobotsHub | None:
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return None
        hub: PoobotsHub = self.config_entry.runtime_data
        return hub

    def _done(self) -> ConfigFlowResult:
        return self.async_create_entry(title="", data=dict(self.config_entry.options))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Main menu; without a local broker there is nothing to pair or flash."""
        menu = ["pair_robot", "upgrade_esphome", "support_report", "cert_status"]
        if self.config_entry.data.get(CONF_CERT_MODE) == CERT_MODE_ESPHOME_ONLY:
            menu = ["support_report"]
        return self.async_show_menu(step_id="init", menu_options=menu)

    # --- Bluetooth pairing (stock firmware) ------------------------------------

    async def async_step_pair_robot(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Discover robots in pairing mode through HA Bluetooth and proxies."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")
        if not hub.cert_store.get_status().valid:
            return self.async_abort(reason="certificate_not_ready")

        errors: dict[str, str] = {}
        if user_input is not None and not user_input.get("rescan"):
            address = user_input.get("ble_address", "")
            if not address:
                errors["base"] = "no_robot_selected"
            else:
                self._selected_address = address
                robot = self._selected_robot()
                if user_input.get("scan_wifi") and robot is not None:
                    try:
                        networks = await async_scan_robot_wifi(robot.ble_device)
                        self._scanned_ssids = [n.ssid for n in networks if n.ssid]
                    except (LR4BleProvisionError, BleakError, OSError) as err:
                        # The network can still be typed by hand.
                        _LOGGER.warning("Robot Wi-Fi scan failed: %s", type(err).__name__)
                return await self.async_step_pair_credentials()

        try:
            self._discovered_ble = await async_discover_lr4(self.hass)
        except (LR4BleProvisionError, BleakError, OSError):
            _LOGGER.warning("Bluetooth discovery failed", exc_info=True)
            self._discovered_ble = []
            errors["base"] = "bluetooth_unavailable"

        fields: dict[vol.Marker, object] = {}
        if self._discovered_ble:
            fields[vol.Optional("ble_address")] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(
                            value=robot.address,
                            label=f"{robot.name} ({robot.address}, RSSI {robot.rssi} dBm)",
                        )
                        for robot in self._discovered_ble
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        else:
            errors.setdefault("base", "no_lr4_found")
        fields[vol.Optional("scan_wifi", default=True)] = bool
        fields[vol.Optional("rescan", default=False)] = bool
        return self.async_show_form(
            step_id="pair_robot", data_schema=vol.Schema(fields), errors=errors
        )

    def _selected_robot(self) -> DiscoveredLR4 | None:
        return next(
            (d for d in self._discovered_ble if d.address == self._selected_address), None
        )

    async def async_step_pair_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Provision serial, Wi-Fi, broker address and certificates over BLE."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None and await self._async_provision(hub, user_input, errors):
            return self._done()

        ssid_field: object = str
        if self._scanned_ssids:
            ssid_field = SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=s, label=s) for s in self._scanned_ssids],
                    mode=SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )
        schema = vol.Schema(
            {
                vol.Required("serial"): str,
                vol.Required("wifi_ssid"): ssid_field,
                vol.Required("wifi_password"): _password_field(),
            }
        )
        return self.async_show_form(
            step_id="pair_credentials",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "broker_host": hub.broker_host,
                "last_error": self._last_error_text or "—",
            },
        )

    async def _async_provision(
        self, hub: PoobotsHub, user_input: Mapping[str, Any], errors: dict[str, str]
    ) -> bool:
        try:
            serial = normalize_lr4_serial(user_input["serial"])
        except LR4BleProvisionError as err:
            errors["serial"] = err.reason
            return False
        robot = self._selected_robot()
        if robot is None:
            errors["base"] = "device_disappeared"
            return False
        try:
            client_cert_pem, client_key_pem = await hub.cert_store.async_mint_robot_credentials(
                serial
            )
            await async_provision_lr4(
                robot.ble_device,
                serial=serial,
                wifi_ssid=user_input["wifi_ssid"],
                wifi_password=user_input["wifi_password"],
                broker_host=hub.broker_host,
                # The robot verifies the broker's Amazon-rooted certificate with this.
                ca_cert_pem=hub.cert_store.broker_ca_pem,
                client_cert_pem=client_cert_pem,
                client_key_pem=client_key_pem,
            )
        except LR4BleProvisionError as err:
            _LOGGER.warning("BLE provisioning failed (%s): %s", err.reason, err)
            self._last_error_text = f"[{err.reason}] {err}"
            await hub.checkpoints.async_update(serial, last_error=self._last_error_text)
            errors["base"] = err.reason
        except CertProvisionError as err:
            _LOGGER.warning("Robot certificate could not be created: %s", err)
            errors["base"] = err.error_code or "cert_error"
        except Exception as err:  # a flow step is a boundary: log and show an error
            _LOGGER.exception("Unexpected BLE provisioning error")
            self._last_error_text = str(err)
            errors["base"] = "provision_failed"
        else:
            hub.broker.seed_device(serial)
            await hub.checkpoints.async_update(
                serial, **{CHECKPOINT_BLE_PAIRED: True, "last_error": ""}
            )
            return True
        return False

    # --- Wireless ESPHome upgrade ----------------------------------------------

    async def async_step_upgrade_esphome(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select a robot and run the strict preflight guards."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")
        serials = sorted(set(hub.broker.devices) | set(hub.checkpoints.all()))
        if not serials:
            return self.async_abort(reason="no_paired_robots")

        errors: dict[str, str] = {}
        blocker_summary = ""
        if user_input is not None:
            serial = self._ota_serial = user_input["serial"]
            checkpoint = hub.checkpoints.peek(serial)
            if checkpoint is not None:
                self._ota_stage1_ip = checkpoint.stage1_ip or ""
                self._ota_stage1_port = checkpoint.stage1_port or DEFAULT_STAGE1_HTTP_PORT
                self._ota_stage1_token = checkpoint.stage1_token or ""
                try:
                    await self.hass.async_add_executor_job(
                        verify_backup_gate, checkpoint, hub.backup_dir
                    )
                except OtaSafetyAbortError:
                    pass
                else:
                    return await self.async_step_ota_stage2()
            # Allowed without a recorded flash: Home Assistant may have restarted mid-flash.
            if user_input.get("resume_backup"):
                return await self.async_step_ota_backup()

            result = hub.ota_preflight(serial)
            if result is None:
                errors["base"] = "robot_not_connected"
            elif result.allowed:
                return await self.async_step_ota_stage1()
            else:
                blocker_summary = _blockers(result)
                errors["base"] = "preflight_blocked"

        schema = vol.Schema(
            {
                vol.Required("serial", default=serials[0]): SelectSelector(
                    SelectSelectorConfig(options=serials, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Optional("resume_backup", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="upgrade_esphome",
            data_schema=schema,
            errors=errors,
            description_placeholders={"blockers": blocker_summary, "issues_url": ISSUES_URL},
        )

    async def async_step_ota_stage1(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Validate the Stage 1 image, serve it over HTTPS and trigger the job."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            if hub.ota_in_progress:
                errors["base"] = "ota_in_progress"
            else:
                try:
                    await self._async_flash_stage1(hub, user_input)
                except OtaSafetyAbortError as err:
                    await self._async_record_ota_error(hub, f"[{err.code}] {err}")
                    errors["base"] = "ota_safety_abort"
                except Exception as err:  # a flow step is a boundary: log and show an error
                    _LOGGER.exception("Stage 1 OTA failed")
                    await self._async_record_ota_error(hub, str(err))
                    errors["base"] = "ota_failed"
                else:
                    return await self.async_step_ota_backup()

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
                "last_error": self._last_error_text or "—",
            },
        )

    async def _async_record_ota_error(self, hub: PoobotsHub, text: str) -> None:
        self._last_error_text = text
        await hub.checkpoints.async_update(self._ota_serial, last_error=text)

    async def _async_flash_stage1(
        self, hub: PoobotsHub, user_input: Mapping[str, Any]
    ) -> None:
        expected_sha = user_input["stage1_sha256"].strip().lower()
        if not _SHA256_HEX_RE.fullmatch(expected_sha):
            raise OtaSafetyAbortError(
                "invalid_sha256",
                "A valid 64-character hexadecimal SHA-256 checksum is required for Stage 1 OTA.",
            )
        firmware = await self.hass.async_add_executor_job(
            _read_firmware, Path(user_input["stage1_bin_path"].strip())
        )
        await async_run_stage1_ota(
            serial=self._ota_serial,
            broker=hub.broker,
            image=firmware,
            expected_sha256=expected_sha,
            ssl_context=await hub.cert_store.async_build_ota_https_ssl_context(),
            hostname=hub.broker_host,
            port=hub.ota_https_port,
            serve=hub.async_serve_ota,
            checkpoint_store=hub.checkpoints,
        )

    async def async_step_ota_backup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Audit Stage 1 and take the mandatory double-read 8 MiB backup."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            host = self._ota_stage1_ip = user_input["stage1_host"].strip()
            port = self._ota_stage1_port = user_input["stage1_port"]
            token = self._ota_stage1_token = user_input["stage1_token"].strip()
            try:
                result = await async_backup_and_verify_stage1(
                    async_get_clientsession(self.hass),
                    host=host,
                    port=port,
                    token=token,
                    backup_dir=hub.backup_dir,
                    serial=self._ota_serial,
                )
            except OtaSafetyAbortError as err:
                self._last_error_text = f"[{err.code}] {err}"
                updates: dict[str, Any] = {"last_error": self._last_error_text}
                if err.reverted_to_stock:
                    updates.update(_STAGE1_CLEARED)
                    self._forget_stage1()
                await hub.checkpoints.async_update(self._ota_serial, **updates)
                errors["base"] = "backup_safety_abort"
            except Exception as err:  # a flow step is a boundary: log and show an error
                _LOGGER.exception("Stage 1 8 MiB backup failed")
                await self._async_record_ota_error(hub, str(err))
                errors["base"] = "backup_failed"
            else:
                await hub.checkpoints.async_update(
                    self._ota_serial,
                    **{
                        CHECKPOINT_BACKUP_VERIFIED: True,
                        "backup_path": str(result.path),
                        "backup_sha256": result.sha256,
                        "stage1_ip": host,
                        "stage1_port": port,
                        "stage1_token": token,
                        "last_error": "",
                    },
                )
                return await self.async_step_ota_stage2()

        schema = vol.Schema(
            {
                vol.Required("stage1_host", default=self._ota_stage1_ip): str,
                vol.Required("stage1_port", default=self._ota_stage1_port): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Required("stage1_token", default=self._ota_stage1_token): _password_field(),
            }
        )
        return self.async_show_form(
            step_id="ota_backup",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "serial": self._ota_serial,
                "last_error": self._last_error_text or "—",
            },
        )

    def _forget_stage1(self) -> None:
        self._ota_stage1_ip = ""
        self._ota_stage1_port = DEFAULT_STAGE1_HTTP_PORT
        self._ota_stage1_token = ""

    async def async_step_ota_stage2(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Hand off to Stage 2 (ESPHome YAML) or return to stock; needs the backup."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        checkpoint = hub.checkpoints.peek(self._ota_serial)
        if checkpoint is None:
            return await self.async_step_ota_backup()
        try:
            await self.hass.async_add_executor_job(
                verify_backup_gate, checkpoint, hub.backup_dir
            )
        except OtaSafetyAbortError as err:
            self._last_error_text = str(err)
            return await self.async_step_ota_backup()

        errors: dict[str, str] = {}
        generated_yaml = ""
        if user_input is not None:
            if user_input["stage2_action"] == "return_to_stock":
                try:
                    await async_trigger_boot_stock(
                        async_get_clientsession(self.hass),
                        host=checkpoint.stage1_ip or self._ota_stage1_ip,
                        port=checkpoint.stage1_port or self._ota_stage1_port,
                        token=checkpoint.stage1_token or self._ota_stage1_token,
                    )
                except Exception as err:  # a flow step is a boundary: log and show an error
                    _LOGGER.exception("Return to stock failed")
                    self._last_error_text = str(err)
                    errors["base"] = "boot_stock_failed"
                else:
                    await hub.checkpoints.async_update(
                        self._ota_serial, **_STAGE1_CLEARED, last_error=""
                    )
                    self._forget_stage1()
                    return self._done()
            else:
                generated_yaml = generate_stage2_yaml(
                    name=user_input["device_name"],
                    friendly_name=user_input["friendly_name"],
                    enable_ble_proxy=user_input["enable_ble_proxy"],
                )

        schema = vol.Schema(
            {
                vol.Required("stage2_action", default="yaml"): _translated_select(
                    ["yaml", "return_to_stock"], "stage2_action"
                ),
                vol.Optional("device_name", default="poobot"): str,
                vol.Optional("friendly_name", default="Poobot"): str,
                vol.Optional("enable_ble_proxy", default=False): bool,
            }
        )
        return self.async_show_form(
            step_id="ota_stage2",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "serial": self._ota_serial,
                "backup_sha256": checkpoint.backup_sha256 or "",
                "backup_url": f"/api/poobots/backup/{self._ota_serial}",
                "generated_yaml": generated_yaml,
            },
        )

    # --- Support report and certificate ----------------------------------------

    async def async_step_support_report(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show a privacy-redacted report to paste into a GitHub issue."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")
        if user_input is not None and user_input.get("done"):
            return self._done()

        note = (user_input or {}).get("note", "")
        report = hub.build_support_report(extra_note=note)
        schema = vol.Schema(
            {
                vol.Optional("note", default=note): str,
                vol.Optional("report_text", default=report["markdown"]): _multiline_field(),
                vol.Optional("done", default=True): bool,
            }
        )
        return self.async_show_form(
            step_id="support_report",
            data_schema=schema,
            description_placeholders={
                "issue_url": report["issue_url"],
                "entries": str(report["entries_included"]),
            },
        )

    async def async_step_cert_status(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show certificate health and optionally renew now."""
        hub = self._hub()
        if hub is None:
            return self.async_abort(reason="hub_not_loaded")

        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("renew_now"):
                try:
                    await hub.async_renew_certificate()
                except (CertProvisionError, aiohttp.ClientError, OSError) as err:
                    _LOGGER.warning("Manual certificate renewal failed: %s", err)
                    errors["base"] = "cert_renew_failed"
            if not errors:
                return self._done()

        status = hub.cert_store.get_status()
        schema = vol.Schema({vol.Optional("renew_now", default=False): bool})
        return self.async_show_form(
            step_id="cert_status",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "hostname": status.hostname or "—",
                "mode": status.mode or "—",
                "valid": "✅" if status.valid else f"❌ {status.error}",
                "days": "—" if status.days_remaining is None else str(status.days_remaining),
            },
        )
