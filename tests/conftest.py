"""Shared pytest helpers and fixtures for the Poobots test suite."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Roots of the synthetic chains below; broker validation trusts them during tests.
FAKE_AMAZON_ROOTS: list[x509.Certificate] = []


@pytest.fixture(autouse=True)
def _trust_fake_amazon_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.poobots import acme

    # Pytest loads this file as `conftest`, tests import it as `tests.conftest`:
    # read the list the chain generator really appends to.
    from tests.conftest import FAKE_AMAZON_ROOTS as roots

    real_anchors = acme._trust_anchors
    monkeypatch.setattr(acme, "_trust_anchors", lambda: real_anchors() + roots)


class InMemoryHAStore:
    """Minimal async store compatible with PoobotsCertStore & CheckpointStore."""

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] | None = dict(initial) if initial is not None else None
        self.save_count = 0

    async def async_load(self) -> dict[str, Any] | None:
        return dict(self.data) if isinstance(self.data, dict) else None

    async def async_save(self, data: dict[str, Any]) -> None:
        self.data = dict(data)
        self.save_count += 1


def generate_self_signed_rsa_cert(
    hostname: str,
    *,
    key_size: int = 2048,
    days_valid: int = 30,
    include_san: bool = True,
    issuer_cn: str | None = None,
    issuer_org: str | None = None,
) -> tuple[str, str]:
    """Generate a test RSA certificate + private key PEM pair."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    issuer = (
        x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, issuer_org or "Test Org"),
                x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn),
            ]
        )
        if issuer_cn
        else subject
    )
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
    )
    if include_san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(hostname)]),
            critical=False,
        )
    cert = builder.sign(key, hashes.SHA256())
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return cert_pem, key_pem


def generate_test_amazon_chain(
    hostname: str,
    *,
    days_valid: int = 90,
) -> tuple[str, str, str]:
    """Generate a synthetic CA -> leaf chain whose issuer matches Amazon Root CA 1."""
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "US"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Amazon"),
            x509.NameAttribute(NameOID.COMMON_NAME, "Amazon Root CA 1"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    FAKE_AMAZON_ROOTS.append(ca_cert)

    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf_subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    leaf_not_before = now - timedelta(days=max(1, -days_valid + 10))
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_subject)
        .issuer_name(ca_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(leaf_not_before)
        .not_valid_after(now + timedelta(days=days_valid))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(hostname)]),
            critical=False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    leaf_pem = leaf_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    key_pem = leaf_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    return leaf_pem + ca_pem, key_pem, ca_pem


@pytest.fixture(autouse=True)
def _allow_loopback(socket_enabled: None) -> None:
    """The broker and fake servers need real loopback sockets."""
