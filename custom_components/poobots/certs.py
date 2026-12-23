"""Certificate & Local Device CA manager for Poobots (Litter-Robot 4).

Stores all private keys and certificates securely in Home Assistant's `.storage/`
directory (`STORAGE_CERTS_KEY`), never in config entry JSON and never logged. The values
paired robots depend on forever (Device CA and relay identity key) are kept in a second
file as well, so a damaged main file never makes them be generated anew. Manages:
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
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
import os
from pathlib import Path
import re
import ssl
import tempfile
from typing import TYPE_CHECKING, Any, Protocol

import aiohttp
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .acme import (
    AMAZON_ROOT_CA_1_PEM,
    AwsAcmeClient,
    CertProvisionError,
    IssuedCertResult,
    dump_private_key_pem,
    generate_account_key,
    load_private_key_pem,
    normalize_hostname,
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

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)
STORAGE_KEY = STORAGE_CERTS_KEY
IDENTITY_STORAGE_KEY = f"{STORAGE_CERTS_KEY}_identity"
_CA_FIELDS = ("device_ca_cert_pem", "device_ca_key_pem")
_PERMANENT_FIELDS = (*_CA_FIELDS, "identity_key_pem")
_SERIAL_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_NOT_INSTALLED = "No broker certificate installed yet"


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
    now = datetime.now(UTC)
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


def _load_rsa_key(pem: str, what: str) -> rsa.RSAPrivateKey:
    try:
        key = load_private_key_pem(pem)
    except (ValueError, TypeError, UnsupportedAlgorithm) as err:
        raise CertProvisionError(f"Stored {what} is unreadable") from err
    if not isinstance(key, rsa.RSAPrivateKey):
        raise CertProvisionError(f"Stored {what} is not an RSA key")
    return key


def _check_device_ca(cert_pem: str, key_pem: str) -> None:
    """Refuse a Device CA whose certificate and key do not belong together."""
    damaged = CertProvisionError(
        "The stored Local Device CA is damaged. Restore .storage/"
        f"{STORAGE_CERTS_KEY} from a backup: paired robots depend on it.",
        error_code="device_ca_corrupt",
    )
    try:
        cert = x509.load_pem_x509_certificate(cert_pem.encode("ascii"))
        key = _load_rsa_key(key_pem, "Local Device CA key")
    except (ValueError, CertProvisionError) as err:
        raise damaged from err
    if cert.public_key() != key.public_key():
        raise damaged


@dataclass(frozen=True)
class _CheckedCert:
    """Outcome of validating the stored server certificate (expiry judged later)."""

    not_after: datetime | None = None
    error: str | None = None


def _check_server_cert(data: Mapping[str, str]) -> _CheckedCert:
    host = data.get("broker_host", "")
    cert_pem = data.get("server_cert_pem", "")
    key_pem = data.get("server_key_pem", "")
    if not host or not cert_pem or not key_pem:
        return _CheckedCert(error=_NOT_INSTALLED)
    try:
        _, not_after = validate_lr4_chain(
            cert_pem, key_pem, host, check_validity_period=False
        )
    except CertProvisionError as err:
        return _CheckedCert(error=str(err))
    return _CheckedCert(not_after=not_after)


def _record(stored: object) -> dict[str, str]:
    """Keep the string fields of a loaded storage document."""
    if not isinstance(stored, dict):
        return {}
    return {k: v for k, v in stored.items() if isinstance(v, str) and v}


class _DocumentStore(Protocol):
    """The part of Home Assistant's `Store` this module uses."""

    async def async_load(self) -> Any: ...

    async def async_save(self, data: dict[str, Any]) -> None: ...


def mint_robot_client_credentials(
    ca_cert_pem: str, ca_key_pem: str, serial: str
) -> tuple[str, str]:
    """Mint a 25-year RSA-2048 client certificate (`CN=<serial>`) + PEM private key."""
    clean_serial = serial.strip()
    if not _SERIAL_RE.fullmatch(clean_serial):
        raise ValueError(f"Invalid robot serial: {serial!r}")

    ca_cert = x509.load_pem_x509_certificate(ca_cert_pem.encode("ascii"))
    ca_key = _load_rsa_key(ca_key_pem, "Local Device CA key")
    dev_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    now = datetime.now(UTC)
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

    def __init__(
        self, store: _DocumentStore, identity_store: _DocumentStore | None = None
    ) -> None:
        self._store = store
        self._identity_store = identity_store
        # Replaced on every change, never mutated: threads read a consistent snapshot.
        self._data: dict[str, str] = {}
        self._checked = _CheckedCert(error=_NOT_INSTALLED)
        self._loaded = False
        # Serialises first-run key generation so overlapping loads never mint two CAs.
        self._load_lock = asyncio.Lock()
        # Serialises provisioning so timers, service calls, and config flows never race.
        self._issue_lock = asyncio.Lock()

    @classmethod
    def from_hass(cls, hass: HomeAssistant) -> PoobotsCertStore:
        """Create a PoobotsCertStore backed by Home Assistant's private `.storage/`."""
        from homeassistant.helpers.storage import Store

        def _store(key: str) -> Store[dict[str, Any]]:
            # atomic_writes also fsyncs, so a power cut cannot leave an empty file.
            return Store(hass, STORAGE_VERSION, key, private=True, atomic_writes=True)

        return cls(_store(STORAGE_CERTS_KEY), _store(IDENTITY_STORAGE_KEY))

    async def async_load(self) -> None:
        """Load persisted key material from HA storage, creating CA/identity on first run."""
        if self._loaded:
            return
        async with self._load_lock:
            if not self._loaded:
                await self._async_load_locked()

    async def _async_load_locked(self) -> None:
        stored = _record(await self._store.async_load())
        backup = (
            _record(await self._identity_store.async_load())
            if self._identity_store is not None
            else {}
        )
        data = dict(stored)

        # A missing or half Device CA is restored from the second copy, never replaced.
        if not all(data.get(f) for f in _CA_FIELDS) and all(
            backup.get(f) for f in _CA_FIELDS
        ):
            data.update({f: backup[f] for f in _CA_FIELDS})
            _LOGGER.warning("Restored the Poobots Local Device CA from its backup copy")
        if not data.get("identity_key_pem") and backup.get("identity_key_pem"):
            data["identity_key_pem"] = backup["identity_key_pem"]

        present = [f for f in _CA_FIELDS if data.get(f)]
        if not present:
            ca_cert, ca_key = await asyncio.to_thread(_generate_local_device_ca)
            data["device_ca_cert_pem"] = ca_cert
            data["device_ca_key_pem"] = ca_key
            _LOGGER.info("Generated new 25-year Poobots Local Device CA for mTLS")
        else:
            await asyncio.to_thread(
                _check_device_ca,
                data.get("device_ca_cert_pem", ""),
                data.get("device_ca_key_pem", ""),
            )

        if not data.get("identity_key_pem"):
            id_key = ed25519.Ed25519PrivateKey.generate()
            data["identity_key_pem"] = dump_private_key_pem(id_key)

        if not data.get("server_key_pem"):
            srv_key = await asyncio.to_thread(
                rsa.generate_private_key, public_exponent=65537, key_size=2048
            )
            data["server_key_pem"] = dump_private_key_pem(srv_key)

        checked = await asyncio.to_thread(_check_server_cert, data)
        if data != stored:
            await self._store.async_save(data)
        permanent = {f: data[f] for f in _PERMANENT_FIELDS}
        if self._identity_store is not None and permanent != backup:
            await self._identity_store.async_save(permanent)
        self._data, self._checked = data, checked
        self._loaded = True

    async def _async_apply(self, updates: Mapping[str, str]) -> None:
        """Persist related values in one write so they can never get out of step."""
        data = {**self._data, **updates}
        checked = await asyncio.to_thread(_check_server_cert, data)
        self._data, self._checked = data, checked
        await self._store.async_save(data)

    @property
    def broker_host(self) -> str:
        return self._data.get("broker_host", "")

    @property
    def mode(self) -> str:
        return self._data.get("mode", CERT_MODE_RELAY)

    @property
    def relay_url(self) -> str:
        return self._data.get("relay_url", DEFAULT_RELAY_URL)

    @property
    def acme_directory(self) -> str:
        return self._data.get("acme_directory", "")

    @property
    def server_cert_pem(self) -> str:
        return self._data.get("server_cert_pem", "")

    @property
    def server_key_pem(self) -> str:
        return self._data.get("server_key_pem", "")

    @property
    def device_ca_cert_pem(self) -> str:
        return self._data.get("device_ca_cert_pem", "")

    @property
    def device_ca_key_pem(self) -> str:
        return self._data.get("device_ca_key_pem", "")

    @property
    def broker_ca_pem(self) -> str:
        """Root CA a robot must trust for the broker; written to it over BLE.

        Not the Device CA: that one only signs the robots' own client certificates,
        while the broker presents an Amazon-rooted server certificate.
        """
        return AMAZON_ROOT_CA_1_PEM

    def mint_robot_credentials(self, serial: str) -> tuple[str, str]:
        """Mint a 25-year RSA-2048 robot client cert (`CN=<serial>`) + PEM private key."""
        data = self._data
        if not data.get("device_ca_cert_pem") or not data.get("device_ca_key_pem"):
            raise CertProvisionError("Local Device CA not initialized")
        return mint_robot_client_credentials(
            data["device_ca_cert_pem"], data["device_ca_key_pem"], serial
        )

    async def async_mint_robot_credentials(self, serial: str) -> tuple[str, str]:
        """Mint robot client credentials off the event loop."""
        await self.async_load()
        return await asyncio.to_thread(self.mint_robot_credentials, serial)

    def get_status(self) -> CertStatus:
        """Return non-secret validation and expiry status of the active server cert.

        Cheap enough for the event loop: the certificate was checked when it was
        loaded or installed; only its expiry is judged here.
        """
        checked = self._checked
        not_after = checked.not_after
        if not_after is None:
            return CertStatus(
                mode=self.mode,
                hostname=self.broker_host,
                valid=False,
                not_after=None,
                days_remaining=None,
                needs_renewal=True,
                error=checked.error,
            )
        remaining = (not_after - datetime.now(UTC)) / timedelta(days=1)
        return CertStatus(
            mode=self.mode,
            hostname=self.broker_host,
            valid=remaining > 0,
            not_after=not_after,
            days_remaining=max(0, int(remaining)),
            needs_renewal=remaining <= DEFAULT_CERT_RENEW_BEFORE_DAYS,
            error=None
            if remaining > 0
            else f"Certificate expired on {not_after.isoformat()}.",
        )

    def _check_renewal(self, result: IssuedCertResult) -> None:
        """Keep the working certificate when a renewal is worse than it."""
        status = self.get_status()
        if status.hostname and result.hostname != status.hostname:
            # Paired robots hold the old name; a new one would disconnect them.
            raise CertProvisionError(
                "The certificate relay assigned a different hostname than the one "
                "paired robots use. Keeping the current certificate.",
                error_code="relay_hostname_changed",
            )
        if (
            status.valid
            and status.not_after is not None
            and result.not_after < status.not_after
        ):
            raise CertProvisionError(
                "The new certificate expires before the current one. Keeping the current one.",
                error_code="cert_not_newer",
            )

    async def async_provision_relay(
        self,
        session: aiohttp.ClientSession,
        relay_url: str = DEFAULT_RELAY_URL,
    ) -> IssuedCertResult:
        """Issue a server certificate via the Poobots stateless CSR relay."""
        await self.async_load()
        async with self._issue_lock:
            return await self._async_issue_relay(session, relay_url, renewing=False)

    async def _async_issue_relay(
        self, session: aiohttp.ClientSession, relay_url: str, *, renewing: bool
    ) -> IssuedCertResult:
        identity = load_private_key_pem(self._data["identity_key_pem"])
        if not isinstance(identity, ed25519.Ed25519PrivateKey):
            raise CertProvisionError("Stored relay identity key is not an Ed25519 key")
        server_key = await asyncio.to_thread(
            _load_rsa_key, self._data["server_key_pem"], "server key"
        )
        result = await request_relay_certificate(
            session, relay_url, identity, server_key
        )
        if renewing:
            self._check_renewal(result)
        await self._async_apply(
            {
                "mode": CERT_MODE_RELAY,
                "relay_url": relay_url.rstrip("/"),
                "broker_host": result.hostname,
                "server_cert_pem": result.fullchain_pem,
                "server_key_pem": dump_private_key_pem(server_key),
            }
        )
        _LOGGER.info(
            "Provisioned Amazon Root CA 1 certificate via relay (expires %s)",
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
        """Issue a server certificate directly via AWS ACM Public ACME."""
        await self.async_load()
        async with self._issue_lock:
            return await self._async_issue_aws_acme(
                session,
                normalize_hostname(hostname),
                directory_url.strip(),
                eab_kid=eab_kid,
                eab_hmac=eab_hmac,
                renewing=False,
            )

    async def _async_register_acme(
        self,
        session: aiohttp.ClientSession,
        directory: str,
        *,
        eab_kid: str | None,
        eab_hmac: str | None,
        reuse: bool,
    ) -> tuple[AwsAcmeClient, dict[str, str]]:
        """Return a registered ACME client and the account values to persist."""
        account_key: ec.EllipticCurvePrivateKey | None = None
        account_url: str | None = None
        if reuse:
            stored = load_private_key_pem(self._data["acme_account_key_pem"])
            if not isinstance(stored, ec.EllipticCurvePrivateKey):
                raise CertProvisionError("Stored ACME account key is not an EC key")
            account_key = stored
            account_url = self._data.get("acme_account_url")
        if account_key is None:
            account_key = generate_account_key()
        client = AwsAcmeClient(
            session, directory, account_key, account_url=account_url
        )
        account_url = await client.ensure_account(eab_kid=eab_kid, eab_hmac=eab_hmac)
        account = {
            "acme_directory": directory,
            "acme_account_key_pem": dump_private_key_pem(account_key),
            "acme_account_url": account_url,
        }
        # Persist a new account at once because AWS EAB credentials are single-use,
        # unless that would displace the account the live certificate renews with.
        if not (
            self.mode == CERT_MODE_AWS_ACME and self.acme_directory != directory
        ) and any(self._data.get(k) != v for k, v in account.items()):
            await self._async_apply(account)
        return client, account

    async def _async_issue_aws_acme(
        self,
        session: aiohttp.ClientSession,
        host: str,
        directory: str,
        *,
        eab_kid: str | None,
        eab_hmac: str | None,
        renewing: bool,
    ) -> IssuedCertResult:
        reuse = self.acme_directory == directory and bool(
            self._data.get("acme_account_key_pem")
        )
        client, account = await self._async_register_acme(
            session, directory, eab_kid=eab_kid, eab_hmac=eab_hmac, reuse=reuse
        )
        server_key = await asyncio.to_thread(
            _load_rsa_key, self._data["server_key_pem"], "server key"
        )
        try:
            result = await client.issue_certificate(host, server_key)
        except CertProvisionError as err:
            if not (
                reuse
                and err.error_code == "acme_account_invalid"
                and eab_kid
                and eab_hmac
            ):
                raise
            # The saved account is gone and the user supplied fresh credentials.
            client, account = await self._async_register_acme(
                session, directory, eab_kid=eab_kid, eab_hmac=eab_hmac, reuse=False
            )
            result = await client.issue_certificate(host, server_key)

        if renewing:
            self._check_renewal(result)
        # Only the registered ACME account key & URL are kept; EAB secrets are NOT stored.
        await self._async_apply(
            {
                **account,
                "mode": CERT_MODE_AWS_ACME,
                "broker_host": result.hostname,
                "server_cert_pem": result.fullchain_pem,
                "server_key_pem": dump_private_key_pem(server_key),
            }
        )
        _LOGGER.info(
            "Provisioned Amazon Root CA 1 certificate via AWS ACME (expires %s)",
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
        async with self._issue_lock:
            host = normalize_hostname(hostname)
            _, not_after = await asyncio.to_thread(
                validate_lr4_chain, fullchain_pem, private_key_pem, host
            )
            await self._async_apply(
                {
                    "mode": CERT_MODE_MANUAL,
                    "broker_host": host,
                    "server_cert_pem": fullchain_pem.strip() + "\n",
                    "server_key_pem": private_key_pem.strip() + "\n",
                }
            )
        _LOGGER.info(
            "Installed verified manual certificate (expires %s)",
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
        On failure the current certificate stays in place.
        """
        await self.async_load()
        async with self._issue_lock:
            status = self.get_status()
            if not force and status.valid and not status.needs_renewal:
                return False

            if self.mode == CERT_MODE_RELAY:
                await self._async_issue_relay(session, self.relay_url, renewing=True)
                return True
            if self.mode == CERT_MODE_AWS_ACME:
                if not self.broker_host or not self.acme_directory:
                    raise CertProvisionError(
                        "Missing saved AWS ACME configuration for renewal"
                    )
                await self._async_issue_aws_acme(
                    session,
                    self.broker_host,
                    self.acme_directory,
                    eab_kid=None,
                    eab_hmac=None,
                    renewing=True,
                )
                return True
            if not status.valid or status.needs_renewal:
                _LOGGER.warning(
                    "Poobots manual certificate needs attention (days_remaining=%s, error=%s)",
                    status.days_remaining,
                    status.error,
                )
            return False

    def _build_server_ssl_context(self, *, require_client_cert: bool) -> ssl.SSLContext:
        """Build a TLS 1.2+ server SSLContext from stored PEM material."""
        data = self._data
        cert_pem = data.get("server_cert_pem", "")
        key_pem = data.get("server_key_pem", "")
        if not cert_pem or not key_pem:
            raise CertProvisionError("Server certificate not provisioned")

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2

        # Load server cert+key via ephemeral 0700/0600 temp files (stdlib ssl requires paths).
        with tempfile.TemporaryDirectory(prefix="poobots-tls-") as tmp_dir:
            cert_path = Path(tmp_dir) / "fullchain.pem"
            key_path = Path(tmp_dir) / "server.key"
            cert_path.write_text(cert_pem, encoding="ascii")
            key_fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(key_fd, "w", encoding="ascii") as key_file:
                key_file.write(key_pem)
            ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)

        if require_client_cert:
            if not data.get("device_ca_cert_pem"):
                raise CertProvisionError("Local Device CA not initialized")
            ctx.load_verify_locations(cadata=data["device_ca_cert_pem"])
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
