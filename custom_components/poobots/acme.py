"""Pure-Python RFC 8555 ACMEv2, Poobots Relay, and DNS verification helpers.

Zero external dependencies beyond Home Assistant's bundled `aiohttp` and `cryptography`.
Supports three certificate provisioning modes for Amazon Root CA 1 server certificates:
1. Quick Setup stateless CSR relay (`DEFAULT_RELAY_URL = "https://poobots.15ch.uk"`).
2. Bring-Your-Own Domain with AWS ACM Public ACME (`AwsAcmeClient`).
3. Manual certificate + private key PEM upload.

Validates that every issued or supplied certificate satisfies stock Litter-Robot 4
(`ESP 1.4.4`) TLS requirements:
- RSA 2048 leaf key (matching private key when supplied)
- DNS SAN matching the broker hostname
- Signature chain up to Amazon Root CA 1
- Not expired, not issued in the future

Every server answer is read with a size limit and treated as untrusted input.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import json
import re
import socket
import time
from typing import Any

import aiohttp
from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from .const import DEFAULT_RELAY_URL

# Trust anchor of every broker certificate, and the root CA written to the robot.
AMAZON_ROOT_CA_1_PEM = """-----BEGIN CERTIFICATE-----
MIIDQTCCAimgAwIBAgITBmyfz5m/jAo54vB4ikPmljZbyjANBgkqhkiG9w0BAQsF
ADA5MQswCQYDVQQGEwJVUzEPMA0GA1UEChMGQW1hem9uMRkwFwYDVQQDExBBbWF6
b24gUm9vdCBDQSAxMB4XDTE1MDUyNjAwMDAwMFoXDTM4MDExNzAwMDAwMFowOTEL
MAkGA1UEBhMCVVMxDzANBgNVBAoTBkFtYXpvbjEZMBcGA1UEAxMQQW1hem9uIFJv
b3QgQ0EgMTCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBALJ4gHHKeNXj
ca9HgFB0fW7Y14h29Jlo91ghYPl0hAEvrAIthtOgQ3pOsqTQNroBvo3bSMgHFzZM
9O6II8c+6zf1tRn4SWiw3te5djgdYZ6k/oI2peVKVuRF4fn9tBb6dNqcmzU5L/qw
IFAGbHrQgLKm+a/sRxmPUDgH3KKHOVj4utWp+UhnMJbulHheb4mjUcAwhmahRWa6
VOujw5H5SNz/0egwLX0tdHA114gk957EWW67c4cX8jJGKLhD+rcdqsq08p8kDi1L
93FcXmn/6pUCyziKrlA4b9v7LWIbxcceVOF34GfID5yHI9Y/QCB/IIDEgEw+OyQm
jgSubJrIqg0CAwEAAaNCMEAwDwYDVR0TAQH/BAUwAwEB/zAOBgNVHQ8BAf8EBAMC
AYYwHQYDVR0OBBYEFIQYzIU07LwMlJQuCFmcx7IQTgoIMA0GCSqGSIb3DQEBCwUA
A4IBAQCY8jdaQZChGsV2USggNiMOruYou6r4lK5IpDB/G/wkjUu0yKGX9rbxenDI
U5PMCCjjmCXPI6T53iHTfIUJrU6adTrCC2qJeHZERxhlbI1Bjjt/msv0tadQ1wUs
N+gDS63pYaACbvXy8MWy7Vu33PqUXHeeE6V/Uq2V8viTO96LXFvKWlJbYK8U90vv
o/ufQJVtMVT8QtPHRh8jrdkPSHCa2XV4cdFyQzR1bldZwgJcJmApzyMZFo6IQ6XU
5MsI+yMRQ+hDKXJioaldXgjUkK642M4UwtBV8ob2xJNDd2ZhwLnoQdeXeGADbkpy
rqXRfboQnoZsG4q5WTP468SQvvG5
-----END CERTIFICATE-----
"""

MAX_RESPONSE_BYTES = 64 * 1024
MAX_CHAIN_DEPTH = 8
# Tolerated difference between the issuer's clock and ours for a new certificate.
NOT_BEFORE_SKEW = timedelta(hours=24)

_HOSTNAME_RE = re.compile(
    r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]"
)
_SIGNATURE_PREFIX_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_EAB_HMAC_RE = re.compile(r"[A-Za-z0-9_+/-]+={0,2}")


class CertProvisionError(Exception):
    """Raised when obtaining or validating a broker certificate fails."""

    def __init__(self, message: str, *, error_code: str = "cert_error") -> None:
        super().__init__(message)
        self.error_code = error_code


def b64u(data: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64u_decode(text: str) -> bytes:
    """Decode URL-safe base64 with or without padding."""
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)


def generate_account_key() -> ec.EllipticCurvePrivateKey:
    """Generate a P-256 ACME account key."""
    return ec.generate_private_key(ec.SECP256R1())


def dump_private_key_pem(key: PrivateKeyTypes, *, pkcs1: bool = False) -> str:
    """Serialize a private key to unencrypted PEM."""
    fmt = (
        serialization.PrivateFormat.TraditionalOpenSSL
        if pkcs1
        else serialization.PrivateFormat.PKCS8
    )
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=fmt,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def load_private_key_pem(pem: str) -> PrivateKeyTypes:
    """Load an unencrypted private key from PEM."""
    return serialization.load_pem_private_key(pem.encode("ascii"), password=None)


def normalize_hostname(hostname: str) -> str:
    """Lower-case a hostname and drop surrounding space and the root dot."""
    return hostname.strip().rstrip(".").lower()


def build_rsa_csr(
    server_key: rsa.RSAPrivateKey, hostname: str
) -> x509.CertificateSigningRequest:
    """Build a PKCS#10 CSR with CN and DNS SAN set to hostname."""
    host = normalize_hostname(hostname)
    # X.520 limits a common name to 64 characters; the SAN carries longer names.
    subject = (
        [x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, host)]
        if len(host) <= 64
        else []
    )
    return (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name(subject))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host)]), critical=not subject
        )
        .sign(server_key, hashes.SHA256())
    )


def derive_relay_hostname(raw_pubkey: bytes, base_domain: str) -> str:
    """Derive deterministic u-<12-hex>.<base_domain> from raw 32-byte Ed25519 pubkey."""
    install_id = hashlib.sha256(raw_pubkey).hexdigest()[:12]
    return f"u-{install_id}.{base_domain.strip('.').lower()}"


def _hostname_matches_san(host: str, dns_names: list[str]) -> bool:
    """Return True if hostname matches an exact or single-label wildcard DNS SAN."""
    if host in dns_names:
        return True
    if "." not in host:
        return False
    _, parent = host.split(".", 1)
    wildcard = f"*.{parent}"
    return wildcard in dns_names


def _trust_anchors() -> list[x509.Certificate]:
    """Return the root certificates a broker chain must end in."""
    return [x509.load_pem_x509_certificate(AMAZON_ROOT_CA_1_PEM.encode("ascii"))]


def _issued_by(cert: x509.Certificate, issuer: x509.Certificate) -> bool:
    try:
        cert.verify_directly_issued_by(issuer)
    except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
        return False
    return True


def _chains_to_anchor(certs: list[x509.Certificate], now: datetime) -> bool:
    """Follow real signatures from the leaf until a trust anchor is reached."""
    anchors = _trust_anchors()
    current = certs[0]
    pool = certs[1:]
    for _ in range(MAX_CHAIN_DEPTH):
        for anchor in anchors:
            # Same key covers the root itself and its cross-signed copy.
            if current.public_key() == anchor.public_key() or _issued_by(
                current, anchor
            ):
                return True
        issuer = next(
            (
                c
                for c in pool
                if c.not_valid_after_utc > now and _issued_by(current, c)
            ),
            None,
        )
        if issuer is None:
            return False
        pool = [c for c in pool if c is not issuer]
        current = issuer
    return False


def validate_lr4_chain(
    fullchain_pem: str,
    key_pem: str | None,
    hostname: str,
    *,
    check_validity_period: bool = True,
) -> tuple[datetime, datetime]:
    """Validate that a certificate chain works with stock LR4 (`ESP 1.4.4`) TLS.

    Verifies:
    - Valid PEM certificate chain
    - RSA-2048 leaf public key (and matching RSA-2048 private key if `key_pem` is given)
    - DNS SAN matching `hostname`
    - Signatures chain up to Amazon Root CA 1
    - Not expired and not yet-to-be-valid (unless `check_validity_period` is False)

    CPU heavy (RSA key checks): call through `asyncio.to_thread` on the event loop.
    Raises CertProvisionError with an actionable message and error_code on any issue.
    Returns (not_before_utc, not_after_utc).
    """
    now = datetime.now(UTC)
    try:
        certs = x509.load_pem_x509_certificates(fullchain_pem.encode("ascii"))
        leaf = certs[0]
        pub = leaf.public_key()
        try:
            san = leaf.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            ).value
        except x509.ExtensionNotFound as err:
            raise CertProvisionError(
                "Certificate is missing a Subject Alternative Name (DNS).",
                error_code="cert_hostname_mismatch",
            ) from err
        dns_names = [n.lower() for n in san.get_values_for_type(x509.DNSName)]
        chained = _chains_to_anchor(certs, now)
    except (ValueError, UnsupportedAlgorithm, x509.DuplicateExtension) as err:
        raise CertProvisionError(
            f"Could not parse certificate PEM: {err}", error_code="invalid_cert_pem"
        ) from err

    if not isinstance(pub, rsa.RSAPublicKey) or pub.key_size != 2048:
        raise CertProvisionError(
            "Litter-Robot 4 broker certificate must use an RSA 2048 key.",
            error_code="cert_not_rsa2048",
        )

    if key_pem is not None:
        try:
            priv = load_private_key_pem(key_pem)
        except (ValueError, TypeError, UnsupportedAlgorithm) as err:
            raise CertProvisionError(
                f"Could not parse private key PEM: {err}", error_code="invalid_key_pem"
            ) from err
        if not isinstance(priv, rsa.RSAPrivateKey) or priv.key_size != 2048:
            raise CertProvisionError(
                "Private key must be an RSA 2048 key.", error_code="key_mismatch"
            )
        if priv.public_key().public_numbers() != pub.public_numbers():
            raise CertProvisionError(
                "Private key does not match the leaf certificate.",
                error_code="key_mismatch",
            )

    host = normalize_hostname(hostname)
    if not host or not _hostname_matches_san(host, dns_names):
        raise CertProvisionError(
            f"Certificate SANs ({', '.join(dns_names)}) do not match broker hostname '{host}'.",
            error_code="cert_hostname_mismatch",
        )

    if not chained:
        top_issuer = certs[-1].issuer.rfc4514_string()
        raise CertProvisionError(
            f"Certificate issuer ({top_issuer}) does not chain to Amazon Root CA 1. "
            "Include the intermediate certificates, or use Quick Setup or AWS ACM Public ACME.",
            error_code="cert_not_amazon_root",
        )

    not_before = leaf.not_valid_before_utc
    not_after = leaf.not_valid_after_utc
    if check_validity_period:
        if not_after <= now:
            raise CertProvisionError(
                f"Certificate expired on {not_after.isoformat()}.",
                error_code="cert_expired",
            )
        if not_before > now + NOT_BEFORE_SKEW:
            raise CertProvisionError(
                f"Certificate is not valid before {not_before.isoformat()}. "
                "Check the Home Assistant clock.",
                error_code="cert_not_yet_valid",
            )
    return not_before, not_after


async def async_verify_dns(
    hostname: str,
    *,
    expected_ip: str | None = None,
    timeout_s: float = 5.0,
) -> tuple[bool, list[str], str | None]:
    """Resolve IPv4 A records for `hostname` via asyncio `getaddrinfo`.

    Returns `(ok, resolved_ips, error_message)`:
    - If `expected_ip` is None, `ok` is True whenever at least one IPv4 address resolves.
    - If `expected_ip` is given, `ok` is True only when `expected_ip` is among the resolved IPs.
    """
    host = normalize_hostname(hostname)
    if not host:
        return False, [], "Broker hostname is empty"

    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(timeout_s):
            infos = await loop.getaddrinfo(
                host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
            )
    except TimeoutError:
        return False, [], f"DNS lookup for '{host}' timed out after {timeout_s:.0f}s"
    except (OSError, UnicodeError) as err:
        # UnicodeError: a label the IDNA codec refuses (empty or over 63 bytes).
        return False, [], f"DNS lookup for '{host}' failed: {err}"

    ips = sorted({str(item[4][0]) for item in infos if item[4]})
    if not ips:
        return False, [], f"No IPv4 A record returned for '{host}'"

    if expected_ip is not None:
        target = expected_ip.strip()
        if target and target not in ips:
            return (
                False,
                ips,
                f"DNS for '{host}' returned {', '.join(ips)} (expected {target})",
            )

    return True, ips, None


@dataclass
class IssuedCertResult:
    """Result from either the Poobots relay or direct AWS ACM Public ACME."""

    hostname: str
    fullchain_pem: str
    not_before: datetime
    not_after: datetime
    account_url: str = ""


async def _read_limited(resp: aiohttp.ClientResponse, error_code: str) -> bytes:
    """Read a response body, refusing one larger than any valid answer."""
    body = bytearray()
    async for chunk in resp.content.iter_chunked(8192):
        body += chunk
        if len(body) > MAX_RESPONSE_BYTES:
            raise CertProvisionError(
                "Certificate server sent an oversized response.",
                error_code=error_code,
            )
    return bytes(body)


def _json_object(raw: bytes) -> dict[str, Any] | None:
    """Decode a JSON object, or None when the body is anything else."""
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _excerpt(text: object) -> str:
    """Make server-supplied text safe to put in an error message or log line."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    return "".join(c if c.isprintable() else " " for c in str(text)[:300])


async def _relay_post(
    session: aiohttp.ClientSession,
    url: str,
    body: dict[str, Any],
    timeout_s: float,
) -> dict[str, Any]:
    try:
        async with session.post(
            url, json=body, timeout=aiohttp.ClientTimeout(total=timeout_s)
        ) as resp:
            status = resp.status
            raw = await _read_limited(resp, "relay_error")
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise CertProvisionError(
            f"Could not reach certificate relay at {url}: {err!r}",
            error_code="relay_unreachable",
        ) from err

    if status == 429:
        raise CertProvisionError(
            "Certificate relay rate limit reached. Try again later.",
            error_code="relay_rate_limited",
        )
    data = _json_object(raw)
    if status != 200:
        detail = data.get("error") if data else None
        raise CertProvisionError(
            f"Certificate relay returned HTTP {status}: {_excerpt(detail or raw)}",
            error_code="relay_error",
        )
    if data is None:
        raise CertProvisionError(
            f"Certificate relay at {url} returned an unexpected response "
            "(check the relay URL).",
            error_code="relay_error",
        )
    return data


async def request_relay_certificate(
    session: aiohttp.ClientSession,
    relay_url: str,
    identity_key: ed25519.Ed25519PrivateKey,
    server_key: rsa.RSAPrivateKey,
    *,
    timeout_s: float = 95.0,
) -> IssuedCertResult:
    """Obtain an Amazon Root CA 1 certificate from the stateless CSR relay.

    The server RSA private key stays strictly local; only the signed CSR is sent.
    """
    base = (relay_url or DEFAULT_RELAY_URL).rstrip("/")
    raw_pub = identity_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    pub_b64 = b64u(raw_pub)

    # Step 1: Ask relay for base_domain / assigned deterministic hostname
    info = await _relay_post(
        session, f"{base}/v1/hostname", {"public_key_b64": pub_b64}, 20.0
    )
    hostname = normalize_hostname(str(info.get("hostname") or ""))
    if not _HOSTNAME_RE.fullmatch(hostname):
        raise CertProvisionError(
            f"Certificate relay at {base} returned an unusable hostname (check the relay URL).",
            error_code="relay_error",
        )
    base_domain = str(info.get("base_domain") or "").strip().lower()
    if base_domain and hostname != derive_relay_hostname(raw_pub, base_domain):
        raise CertProvisionError(
            f"Relay returned a hostname ('{hostname}') that does not belong to this installation.",
            error_code="relay_error",
        )
    sig_prefix = str(info.get("signature_prefix") or "openix-issue").strip()
    if not _SIGNATURE_PREFIX_RE.fullmatch(sig_prefix):
        raise CertProvisionError(
            "Certificate relay returned an unusable signature prefix.",
            error_code="relay_error",
        )

    # Step 2: Generate CSR locally and sign issuance request with Ed25519 identity key
    csr = build_rsa_csr(server_key, hostname)
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode("ascii")
    csr_der = csr.public_bytes(serialization.Encoding.DER)
    ts = int(time.time())
    csr_hash = hashlib.sha256(csr_der).hexdigest()
    msg = f"{sig_prefix}:{ts}:{csr_hash}".encode("ascii")

    data = await _relay_post(
        session,
        f"{base}/v1/issue",
        {
            "public_key_b64": pub_b64,
            "timestamp": ts,
            "csr_pem": csr_pem,
            "signature_b64": b64u(identity_key.sign(msg)),
        },
        timeout_s,
    )
    chain = data.get("fullchain_pem")
    if not isinstance(chain, str) or not chain.strip():
        raise CertProvisionError(
            "Certificate relay response did not include a certificate chain.",
            error_code="relay_error",
        )
    fullchain_pem = chain.strip() + "\n"
    not_before, not_after = await asyncio.to_thread(
        validate_lr4_chain, fullchain_pem, dump_private_key_pem(server_key), hostname
    )
    return IssuedCertResult(
        hostname=hostname,
        fullchain_pem=fullchain_pem,
        not_before=not_before,
        not_after=not_after,
    )


def _account_jwk(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    nums = key.public_key().public_numbers()
    return {
        "crv": "P-256",
        "kty": "EC",
        "x": b64u(nums.x.to_bytes(32, "big")),
        "y": b64u(nums.y.to_bytes(32, "big")),
    }


def _b64u_json(value: Mapping[str, Any]) -> str:
    return b64u(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def _sign_jws(
    key: ec.EllipticCurvePrivateKey,
    protected: dict[str, Any],
    payload: dict[str, Any] | None,
) -> dict[str, str]:
    """Sign an ES256 JWS; a `None` payload is the empty POST-as-GET payload."""
    prot_b64 = _b64u_json(protected)
    pay_b64 = "" if payload is None else _b64u_json(payload)
    signing_input = f"{prot_b64}.{pay_b64}".encode("ascii")
    r, s = decode_dss_signature(key.sign(signing_input, ec.ECDSA(hashes.SHA256())))
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return {"protected": prot_b64, "payload": pay_b64, "signature": b64u(raw_sig)}


def _build_eab(
    account_jwk: dict[str, str],
    new_account_url: str,
    eab_kid: str,
    eab_hmac_b64u: str,
) -> dict[str, str]:
    value = eab_hmac_b64u.strip()
    if not _EAB_HMAC_RE.fullmatch(value):
        raise ValueError("not base64url")
    prot_b64 = _b64u_json({"alg": "HS256", "kid": eab_kid, "url": new_account_url})
    pay_b64 = _b64u_json(account_jwk)
    mac = hmac.new(
        b64u_decode(value), f"{prot_b64}.{pay_b64}".encode("ascii"), hashlib.sha256
    ).digest()
    return {"protected": prot_b64, "payload": pay_b64, "signature": b64u(mac)}


def _acme_problem(
    action: str, status: int, raw: bytes, error_code: str
) -> CertProvisionError:
    """Turn an RFC 8555 problem document into an actionable error."""
    problem = _json_object(raw) or {}
    kind = str(problem.get("type", "")).rsplit(":", 1)[-1]
    if status == 429 or kind == "rateLimited":
        error_code = "acme_rate_limited"
    elif kind == "accountDoesNotExist":
        error_code = "acme_account_invalid"
    return CertProvisionError(
        f"AWS ACME {action} failed ({status}): {_excerpt(problem.get('detail') or raw)}",
        error_code=error_code,
    )


def _retry_after(headers: Mapping[str, str]) -> float:
    """Return the poll delay the server asked for, within 1-10 seconds."""
    try:
        seconds = float(headers.get("Retry-After", "2"))
    except ValueError:  # an HTTP date
        return 2.0
    return min(max(seconds, 1.0), 10.0)


class AwsAcmeClient:
    """Minimal async RFC 8555 ACMEv2 client for Bring-Your-Own AWS ACM Public ACME."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        directory_url: str,
        account_key: ec.EllipticCurvePrivateKey,
        account_url: str | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self._session = session
        self._directory_url = directory_url.strip()
        self._account_key = account_key
        self.account_url = account_url
        self._timeout = aiohttp.ClientTimeout(total=timeout_s)
        self._directory: dict[str, Any] | None = None
        self._nonce: str | None = None

    async def _get_directory(self) -> dict[str, Any]:
        if self._directory is None:
            try:
                async with self._session.get(
                    self._directory_url, timeout=self._timeout
                ) as resp:
                    status = resp.status
                    raw = await _read_limited(resp, "acme_error")
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise CertProvisionError(
                    f"Could not reach ACME directory {self._directory_url}: {err!r}",
                    error_code="acme_unreachable",
                ) from err
            if status != 200:
                raise _acme_problem("directory", status, raw, "acme_error")
            directory = _json_object(raw) or {}
            missing = [
                key
                for key in ("newNonce", "newAccount", "newOrder")
                if not isinstance(directory.get(key), str)
            ]
            if missing:
                raise CertProvisionError(
                    f"{self._directory_url} is not an ACME directory "
                    f"(missing {', '.join(missing)}). Check the directory URL.",
                    error_code="acme_error",
                )
            self._directory = directory
        return self._directory

    async def _get_nonce(self) -> str:
        if self._nonce:
            nonce = self._nonce
            self._nonce = None
            return nonce
        directory = await self._get_directory()
        try:
            async with self._session.head(
                directory["newNonce"], timeout=self._timeout
            ) as resp:
                status = resp.status
                fresh: str | None = resp.headers.get("Replay-Nonce")
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise CertProvisionError(
                f"Failed to get ACME Replay-Nonce: {err!r}",
                error_code="acme_unreachable",
            ) from err
        if not fresh:
            raise _acme_problem("newNonce", status, b"no Replay-Nonce", "acme_error")
        return fresh

    async def _post(
        self,
        url: str,
        payload: dict[str, Any] | None,
        *,
        use_jwk: bool = False,
    ) -> tuple[int, Mapping[str, str], bytes]:
        attempt = 0
        while True:
            attempt += 1
            nonce = await self._get_nonce()
            protected: dict[str, Any] = {"alg": "ES256", "nonce": nonce, "url": url}
            if use_jwk:
                protected["jwk"] = _account_jwk(self._account_key)
            else:
                if not self.account_url:
                    raise CertProvisionError(
                        "ACME account not registered", error_code="acme_error"
                    )
                protected["kid"] = self.account_url

            body = json.dumps(_sign_jws(self._account_key, protected, payload)).encode(
                "utf-8"
            )
            try:
                async with self._session.post(
                    url,
                    data=body,
                    headers={"Content-Type": "application/jose+json"},
                    timeout=self._timeout,
                ) as resp:
                    status = resp.status
                    headers = resp.headers
                    raw = await _read_limited(resp, "acme_error")
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise CertProvisionError(
                    f"ACME HTTP request failed: {err!r}", error_code="acme_unreachable"
                ) from err
            self._nonce = headers.get("Replay-Nonce")
            if status == 400 and attempt < 3 and b":badNonce" in raw:
                continue
            return status, headers, raw

    async def ensure_account(
        self,
        *,
        eab_kid: str | None = None,
        eab_hmac: str | None = None,
    ) -> str:
        """Register or look up the ACME account URL."""
        if self.account_url:
            return self.account_url
        directory = await self._get_directory()
        new_account_url = directory["newAccount"]
        payload: dict[str, Any] = {"termsOfServiceAgreed": True}
        if eab_kid and eab_hmac:
            try:
                payload["externalAccountBinding"] = _build_eab(
                    _account_jwk(self._account_key), new_account_url, eab_kid, eab_hmac
                )
            except ValueError as err:
                raise CertProvisionError(
                    "The EAB HMAC key is not valid base64url text. Copy the value exactly as AWS shows it.",
                    error_code="acme_auth_failed",
                ) from err
        status, headers, raw = await self._post(new_account_url, payload, use_jwk=True)
        if status not in (200, 201):
            raise _acme_problem(
                "account registration", status, raw, "acme_auth_failed"
            )
        location = headers.get("Location")
        if not location:
            raise CertProvisionError(
                "ACME newAccount missing Location header", error_code="acme_error"
            )
        self.account_url = location
        return location

    async def issue_certificate(
        self,
        hostname: str,
        server_key: rsa.RSAPrivateKey,
        *,
        eab_kid: str | None = None,
        eab_hmac: str | None = None,
        poll_timeout_s: float = 90.0,
    ) -> IssuedCertResult:
        """Order, finalize, download, and verify an LR4-compatible certificate."""
        host = normalize_hostname(hostname)
        if not _HOSTNAME_RE.fullmatch(host):
            raise CertProvisionError(
                f"'{_excerpt(host)}' is not a fully qualified hostname.",
                error_code="cert_hostname_mismatch",
            )
        await self.ensure_account(eab_kid=eab_kid, eab_hmac=eab_hmac)
        directory = await self._get_directory()

        status, headers, raw = await self._post(
            directory["newOrder"],
            {"identifiers": [{"type": "dns", "value": host}]},
        )
        if status not in (200, 201):
            raise _acme_problem(
                f"newOrder for {host}", status, raw, "acme_order_failed"
            )
        order_url = headers.get("Location")
        order = self._order(raw)

        if order.get("status") == "pending":
            raise CertProvisionError(
                f"AWS ACME domain validation for '{host}' is still pending. "
                "Verify the CNAME record in your AWS ACM Public ACME endpoint is active.",
                error_code="acme_domain_pending",
            )
        if order.get("status") == "ready":
            finalize_url = order.get("finalize")
            if not isinstance(finalize_url, str):
                raise CertProvisionError(
                    "AWS ACME order has no finalize URL.",
                    error_code="acme_order_failed",
                )
            csr = build_rsa_csr(server_key, host)
            csr_der = csr.public_bytes(serialization.Encoding.DER)
            status, headers, raw = await self._post(
                finalize_url, {"csr": b64u(csr_der)}
            )
            if status not in (200, 201):
                raise _acme_problem("finalize", status, raw, "acme_order_failed")
            order = self._order(raw)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + poll_timeout_s
        while order.get("status") in ("pending", "processing", "ready"):
            if loop.time() >= deadline:
                raise CertProvisionError(
                    f"Timed out waiting for AWS ACME to sign certificate for {host}.",
                    error_code="acme_timeout",
                )
            if not order_url:
                raise CertProvisionError(
                    "ACME order missing Location URL", error_code="acme_error"
                )
            await asyncio.sleep(_retry_after(headers))
            status, headers, raw = await self._post(order_url, None)
            if status != 200:
                raise _acme_problem("order poll", status, raw, "acme_order_failed")
            order = self._order(raw)

        certificate_url = order.get("certificate")
        if order.get("status") != "valid" or not isinstance(certificate_url, str):
            raise CertProvisionError(
                f"AWS ACME order did not succeed (status={_excerpt(order.get('status'))}): "
                f"{_excerpt(order.get('error', ''))}",
                error_code="acme_order_failed",
            )

        status, headers, raw = await self._post(certificate_url, None)
        if status != 200:
            raise _acme_problem(
                "certificate download", status, raw, "acme_order_failed"
            )
        try:
            fullchain_pem = raw.decode("ascii").strip() + "\n"
        except UnicodeDecodeError as err:
            raise CertProvisionError(
                "Downloaded certificate is not valid PEM text.",
                error_code="invalid_cert_pem",
            ) from err
        not_before, not_after = await asyncio.to_thread(
            validate_lr4_chain, fullchain_pem, dump_private_key_pem(server_key), host
        )
        return IssuedCertResult(
            hostname=host,
            fullchain_pem=fullchain_pem,
            not_before=not_before,
            not_after=not_after,
            account_url=self.account_url or "",
        )

    @staticmethod
    def _order(raw: bytes) -> dict[str, Any]:
        order = _json_object(raw)
        if order is None:
            raise CertProvisionError(
                "AWS ACME returned an invalid order object.",
                error_code="acme_order_failed",
            )
        return order
