"""Certificate & Local Device CA manager for Poobots (Litter-Robot 4).

Stores all private keys and certificates securely in Home Assistant's `.storage/`
directory (`STORAGE_CERTS_KEY`), never in config entry JSON and never logged. Manages:
1. Local 25-year "Poobots Local Device CA" (for strict local mTLS with each LR4).
2. Per-robot RSA-2048 client certificate (`CN=<serial>`) + PEM private key minting.
3. Server TLS certificate (Amazon Root CA 1 chain) via:
   - Quick Setup (stateless Poobots CSR relay, zero AWS account), OR
   - Bring-Your-Own Domain with AWS ACM Public ACME, OR
   - Bring-Your-Own Domain with manually supplied PEM certificate + key.
4. Automatic background renewal before expiry + live SSLContext builders:
   - `build_mqtt_ssl_context()`: TLS 1.2+ mTLS (`CERT_REQUIRED`) against Poobots Local Device CA.
   - `build_ota_https_ssl_context()`: TLS 1.2+ server-auth (`CERT_NONE`) using the same
     Amazon Root CA 1 server cert so stock `ESP 1.4.4` validates Stage 1 OTA HTTPS downloads
     via its built-in `esp-x509-crt-bundle`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import re
import ssl
import tempfile
from typing import Any

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .acme import (
    AwsAcmeClient,
    CertProvisionError,
    IssuedCertResult,
    dump_private_key_pem,
    generate_account_key,
    load_private_key_pem,
    request_relay_certificate,
    validate_lr4_chain,
)
from .const import (
    CERT_MODE_AWS_ACME,
    CERT_MODE_MANUAL,
    CERT_MODE_RELAY,
    DEFAULT_CERT_RENEW_BEFORE_DAYS,
    DEFAULT_RELAY_URL,
    STORAGE_CERTS_KEY,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY = STORAGE_CERTS_KEY
_SERIAL_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


@dataclass(frozen=True)
class CertStatus:
    """Non-secret certificate health summary."""

    mode: str
    hostname: str
    valid: bool
    not_after: datetime | None
    days_remaining: int | None
    needs_renewal: bool
    error: str | None = None


def _generate_local_device_ca() -> tuple[str, str]:
    """Generate a 25-year RSA-2048 local CA for authenticating LR4 units over mTLS."""
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Poobots Local"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Poobots Local Device CA"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365 * 25))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return (
        ca_cert.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        dump_private_key_pem(ca_key),
    )


def mint_robot_client_credentials(
    ca_cert_pem: str, ca_key_pem: str, serial: str
) -> tuple[str, str]:
    """Mint a 25-year RSA-2048 client certificate (`CN=<serial>`) + PEM private key."""
    clean_serial = serial.strip()
    if not _SERIAL_RE.fullmatch(clean_serial):
        raise ValueError(f"Invalid robot serial: {serial!r}")

    ca_cert = x509.load_pem_x509_certificate(ca_cert_pem.encode("ascii"))
    ca_key = load_private_key_pem(ca_key_pem)
    dev_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, clean_serial)])
    dev_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(dev_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365 * 25))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    cert_pem = dev_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = dump_private_key_pem(dev_key, pkcs1=True)
    return cert_pem, key_pem


class PoobotsCertStore:
    """Manages persistent Poobots TLS keys, server cert, and Local Device CA."""

    def __init__(self, store: Any) -> None:
        self._store = store
        self._data: dict[str, Any] = {}
        self._loaded = False
        # Serialises first-run key generation so overlapping loads never mint two CAs.
        self._load_lock = asyncio.Lock()
        # Serialises renewals so timers, service calls, and config flows never race.
        self._renew_lock = asyncio.Lock()

    @classmethod
    def from_hass(cls, hass: Any) -> PoobotsCertStore:
        """Create a PoobotsCertStore backed by Home Assistant's private `.storage/`."""
        from homeassistant.helpers.storage import Store

        return cls(Store(hass, STORAGE_VERSION, STORAGE_CERTS_KEY, private=True))

    async def async_load(self) -> None:
        """Load persisted key material from HA storage, creating CA/identity on first run."""
        if self._loaded:
            return
        async with self._load_lock:
            if not self._loaded:
                await self._async_load_locked()

    async def _async_load_locked(self) -> None:
        stored = await self._store.async_load()
        self._data = dict(stored) if isinstance(stored, dict) else {}
        changed = False

        if not self._data.get("device_ca_cert_pem") or not self._data.get(
            "device_ca_key_pem"
        ):
            ca_cert, ca_key = await asyncio.to_thread(_generate_local_device_ca)
            self._data["device_ca_cert_pem"] = ca_cert
            self._data["device_ca_key_pem"] = ca_key
            changed = True
            _LOGGER.info("Generated new 25-year Poobots Local Device CA for mTLS")

        if not self._data.get("identity_key_pem"):
            id_key = ed25519.Ed25519PrivateKey.generate()
            self._data["identity_key_pem"] = dump_private_key_pem(id_key)
            changed = True

        if not self._data.get("server_key_pem"):
            srv_key = await asyncio.to_thread(
                rsa.generate_private_key, public_exponent=65537, key_size=2048
            )
            self._data["server_key_pem"] = dump_private_key_pem(srv_key)
            changed = True

        if changed:
            await self.async_save()
        self._loaded = True

    async def async_save(self) -> None:
        """Persist current store state."""
        await self._store.async_save(self._data)

    @property
    def broker_host(self) -> str:
        return str(self._data.get("broker_host", ""))

    @property
    def mode(self) -> str:
        return str(self._data.get("mode", CERT_MODE_RELAY))

    @property
    def relay_url(self) -> str:
        return str(self._data.get("relay_url", DEFAULT_RELAY_URL))

    @property
    def acme_directory(self) -> str:
        return str(self._data.get("acme_directory", ""))

    @property
    def server_cert_pem(self) -> str:
        return str(self._data.get("server_cert_pem", ""))

    @property
    def server_key_pem(self) -> str:
        return str(self._data.get("server_key_pem", ""))

    @property
    def device_ca_cert_pem(self) -> str:
        return str(self._data.get("device_ca_cert_pem", ""))

    @property
    def device_ca_key_pem(self) -> str:
        return str(self._data.get("device_ca_key_pem", ""))

    def _get_identity_key(self) -> ed25519.Ed25519PrivateKey:
        key = load_private_key_pem(self._data["identity_key_pem"])
        assert isinstance(key, ed25519.Ed25519PrivateKey)
        return key

    def _get_server_key(self) -> rsa.RSAPrivateKey:
        key = load_private_key_pem(self._data["server_key_pem"])
        assert isinstance(key, rsa.RSAPrivateKey)
        return key

    def mint_robot_credentials(self, serial: str) -> tuple[str, str]:
        """Mint a 25-year RSA-2048 robot client cert (`CN=<serial>`) + PEM private key."""
        if not self.device_ca_cert_pem or not self.device_ca_key_pem:
            raise CertProvisionError("Local Device CA not initialized")
        return mint_robot_client_credentials(
            self.device_ca_cert_pem, self.device_ca_key_pem, serial
        )

    async def async_mint_robot_credentials(self, serial: str) -> tuple[str, str]:
        """Mint robot client credentials off the event loop."""
        await self.async_load()
        return await asyncio.to_thread(self.mint_robot_credentials, serial)

    def get_status(self) -> CertStatus:
        """Return non-secret validation and expiry status of the active server cert."""
        host = self.broker_host
        mode = self.mode
        if not host or not self.server_cert_pem or not self.server_key_pem:
            return CertStatus(
                mode=mode,
                hostname=host,
                valid=False,
                not_after=None,
                days_remaining=None,
                needs_renewal=True,
                error="No broker certificate installed yet",
            )
        try:
            _, not_after = validate_lr4_chain(
                self.server_cert_pem,
                self.server_key_pem,
                host,
            )
        except CertProvisionError as err:
            return CertStatus(
                mode=mode,
                hostname=host,
                valid=False,
                not_after=None,
                days_remaining=None,
                needs_renewal=True,
                error=str(err),
            )

        remaining = (not_after - datetime.now(timezone.utc)).total_seconds() / 86400.0
        days_left = max(0, int(remaining))
        needs_renewal = remaining <= DEFAULT_CERT_RENEW_BEFORE_DAYS
        return CertStatus(
            mode=mode,
            hostname=host,
            valid=True,
            not_after=not_after,
            days_remaining=days_left,
            needs_renewal=needs_renewal,
        )

    async def async_provision_relay(
        self,
        session: aiohttp.ClientSession,
        relay_url: str = DEFAULT_RELAY_URL,
    ) -> IssuedCertResult:
        """Issue or renew server certificate via the Poobots stateless CSR relay."""
        await self.async_load()
        result = await request_relay_certificate(
            session,
            relay_url,
            self._get_identity_key(),
            self._get_server_key(),
        )
        self._data["mode"] = CERT_MODE_RELAY
        self._data["relay_url"] = relay_url.rstrip("/")
        self._data["broker_host"] = result.hostname
        self._data["server_cert_pem"] = result.fullchain_pem
        self._data["not_after"] = result.not_after.isoformat()
        await self.async_save()
        _LOGGER.info(
            "Provisioned Amazon Root CA 1 certificate for %s via relay (expires %s)",
            result.hostname,
            result.not_after.date().isoformat(),
        )
        return result

    async def async_provision_aws_acme(
        self,
        session: aiohttp.ClientSession,
        hostname: str,
        directory_url: str,
        *,
        eab_kid: str | None = None,
        eab_hmac: str | None = None,
    ) -> IssuedCertResult:
        """Issue or renew server certificate directly via AWS ACM Public ACME."""
        await self.async_load()
        host = hostname.strip().lower()
        directory = directory_url.strip()

        if (
            self._data.get("acme_directory") == directory
            and self._data.get("acme_account_key_pem")
        ):
            acct_key = load_private_key_pem(self._data["acme_account_key_pem"])
            acct_url = self._data.get("acme_account_url")
        else:
            acct_key = generate_account_key()
            acct_url = None

        client = AwsAcmeClient(session, directory, acct_key, account_url=acct_url)
        # Persist the registered account right away because AWS EAB credentials are single-use.
        acct_url = await client.ensure_account(eab_kid=eab_kid, eab_hmac=eab_hmac)
        replaces_live_account = (
            self.mode == CERT_MODE_AWS_ACME
            and self._data.get("acme_directory") != directory
        )
        if not replaces_live_account and (
            self._data.get("acme_directory") != directory
            or self._data.get("acme_account_url") != acct_url
        ):
            self._data["acme_directory"] = directory
            self._data["acme_account_key_pem"] = dump_private_key_pem(acct_key)
            self._data["acme_account_url"] = acct_url
            await self.async_save()

        result = await client.issue_certificate(
            host,
            self._get_server_key(),
            eab_kid=eab_kid,
            eab_hmac=eab_hmac,
        )

        # Persist only the registered ACME account key & URL; EAB secrets are NOT stored.
        self._data["mode"] = CERT_MODE_AWS_ACME
        self._data["broker_host"] = result.hostname
        self._data["acme_directory"] = directory
        self._data["acme_account_key_pem"] = dump_private_key_pem(acct_key)
        self._data["acme_account_url"] = result.account_url
        self._data["server_cert_pem"] = result.fullchain_pem
        self._data["not_after"] = result.not_after.isoformat()
        await self.async_save()
        _LOGGER.info(
            "Provisioned Amazon Root CA 1 certificate for %s via AWS ACME (expires %s)",
            result.hostname,
            result.not_after.date().isoformat(),
        )
        return result

    async def async_install_manual_cert(
        self,
        hostname: str,
        fullchain_pem: str,
        private_key_pem: str,
    ) -> CertStatus:
        """Validate and store a user-supplied Amazon Root CA 1 certificate and RSA-2048 key."""
        await self.async_load()
        host = hostname.strip().lower()
        _, not_after = validate_lr4_chain(fullchain_pem, private_key_pem, host)
        self._data["mode"] = CERT_MODE_MANUAL
        self._data["broker_host"] = host
        self._data["server_cert_pem"] = fullchain_pem.strip() + "\n"
        self._data["server_key_pem"] = private_key_pem.strip() + "\n"
        self._data["not_after"] = not_after.isoformat()
        await self.async_save()
        _LOGGER.info(
            "Installed verified manual certificate for %s (expires %s)",
            host,
            not_after.date().isoformat(),
        )
        return self.get_status()

    async def async_renew_if_needed(
        self,
        session: aiohttp.ClientSession,
        *,
        force: bool = False,
    ) -> bool:
        """Renew the broker certificate automatically if eligible and within renewal window.

        Returns True if a new certificate was issued, False if not needed or manual mode.
        """
        await self.async_load()
        async with self._renew_lock:
            status = self.get_status()
            if not force and status.valid and not status.needs_renewal:
                return False

            if self.mode == CERT_MODE_RELAY:
                await self.async_provision_relay(session, self.relay_url)
                return True
            if self.mode == CERT_MODE_AWS_ACME:
                if not self.broker_host or not self.acme_directory:
                    raise CertProvisionError(
                        "Missing saved AWS ACME configuration for renewal"
                    )
                await self.async_provision_aws_acme(
                    session, self.broker_host, self.acme_directory
                )
                return True
            if not status.valid or status.needs_renewal:
                _LOGGER.warning(
                    "Poobots manual certificate for %s needs attention (days_remaining=%s, error=%s)",
                    self.broker_host,
                    status.days_remaining,
                    status.error,
                )
            return False

    def _build_server_ssl_context(self, *, require_client_cert: bool) -> ssl.SSLContext:
        """Build a TLS 1.2+ server SSLContext from stored PEM material."""
        if not self.server_cert_pem or not self.server_key_pem:
            raise CertProvisionError("Server certificate not provisioned")

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2

        # Load server cert+key via ephemeral 0700/0600 temp files (stdlib ssl requires paths).
        tmp_dir = tempfile.mkdtemp(prefix="poobots-tls-")
        try:
            cert_path = Path(tmp_dir) / "fullchain.pem"
            key_path = Path(tmp_dir) / "server.key"
            cert_path.write_text(self.server_cert_pem, encoding="ascii")
            key_fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(key_fd, "w", encoding="ascii") as key_file:
                key_file.write(self.server_key_pem)
            ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        finally:
            for name in ("fullchain.pem", "server.key"):
                p = Path(tmp_dir) / name
                if p.exists():
                    p.unlink()
            Path(tmp_dir).rmdir()

        if require_client_cert:
            if not self.device_ca_cert_pem:
                raise CertProvisionError("Local Device CA not initialized")
            ctx.load_verify_locations(cadata=self.device_ca_cert_pem)
            ctx.verify_mode = ssl.CERT_REQUIRED
        else:
            ctx.verify_mode = ssl.CERT_NONE

        return ctx

    def build_mqtt_ssl_context(self) -> ssl.SSLContext:
        """Build TLS 1.2+ mTLS SSLContext for the local MQTT broker (`CERT_REQUIRED`)."""
        return self._build_server_ssl_context(require_client_cert=True)

    async def async_build_mqtt_ssl_context(self) -> ssl.SSLContext:
        """Build the mTLS MQTT SSLContext off the event loop."""
        return await asyncio.to_thread(self.build_mqtt_ssl_context)

    def build_ota_https_ssl_context(self) -> ssl.SSLContext:
        """Build TLS 1.2+ server-auth SSLContext (`CERT_NONE`) for Stage 1 HTTPS OTA."""
        return self._build_server_ssl_context(require_client_cert=False)

    async def async_build_ota_https_ssl_context(self) -> ssl.SSLContext:
        """Build the Stage 1 OTA HTTPS SSLContext off the event loop."""
        return await asyncio.to_thread(self.build_ota_https_ssl_context)
