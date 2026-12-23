"""Broker certificate chain, key, hostname and DNS validation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import socket
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
import pytest

from custom_components.poobots import acme
from custom_components.poobots.acme import (
    AMAZON_ROOT_CA_1_PEM,
    CertProvisionError,
    async_verify_dns,
    build_rsa_csr,
    validate_lr4_chain,
)

HOST = "broker.example.com"


def new_key(bits: int = 2048) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=bits)


def pem(cert: x509.Certificate) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def key_pem(key: Any, password: bytes | None = None) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password)
        if password
        else serialization.NoEncryption(),
    ).decode("ascii")


@dataclass
class Authority:
    """A test CA that can issue leaves and subordinate CAs."""

    name: x509.Name
    key: rsa.RSAPrivateKey
    cert: x509.Certificate

    def issue(
        self,
        public_key: Any,
        subject: x509.Name,
        *,
        ca: bool = False,
        hosts: tuple[str, ...] | None = None,
        start: int = -1,
        end: int = 90,
    ) -> x509.Certificate:
        now = datetime.now(UTC)
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(self.name)
            .public_key(public_key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now + timedelta(days=start))
            .not_valid_after(now + timedelta(days=end))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
        )
        if hosts is not None:
            builder = builder.add_extension(
                x509.SubjectAlternativeName([x509.DNSName(h) for h in hosts]), False
            )
        return builder.sign(self.key, hashes.SHA256())

    def subordinate(self, cn: str, **kwargs: Any) -> Authority:
        name = _name(cn)
        key = new_key()
        cert = self.issue(key.public_key(), name, ca=True, **kwargs)
        return Authority(name, key, cert)


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def authority(cn: str) -> Authority:
    name = _name(cn)
    key = new_key()
    shell = Authority(name, key, None)  # type: ignore[arg-type]
    shell.cert = shell.issue(key.public_key(), name, ca=True, end=3650)
    return shell


def leaf(
    issuer: Authority, *hosts: str, **kwargs: Any
) -> tuple[str, str, x509.Certificate]:
    key = new_key()
    cert = issuer.issue(
        key.public_key(), _name("leaf"), hosts=hosts or (HOST,), **kwargs
    )
    return pem(cert), key_pem(key), cert


@pytest.fixture
def root(monkeypatch: pytest.MonkeyPatch) -> Authority:
    """A test CA standing in for Amazon Root CA 1 (same code path, known key)."""
    ca = authority("Stand-in Root CA")
    monkeypatch.setattr(acme, "_trust_anchors", lambda: [ca.cert])
    return ca


def code_of(chain: str, key: str | None, host: str = HOST, **kwargs: Any) -> str:
    with pytest.raises(CertProvisionError) as err:
        validate_lr4_chain(chain, key, host, **kwargs)
    return err.value.error_code


def test_pinned_root_is_the_published_amazon_root_ca_1() -> None:
    root_cert = x509.load_pem_x509_certificate(AMAZON_ROOT_CA_1_PEM.encode("ascii"))
    assert (
        hashlib.sha256(root_cert.public_bytes(serialization.Encoding.DER)).hexdigest()
        == "8ecde6884f3d87b1125ba31ac3fcb13d7016de7f57cc904fe1cb97c6ae98196e"
    )
    root_cert.verify_directly_issued_by(root_cert)


def test_accepts_chain_with_intermediate_and_no_root(root: Authority) -> None:
    inter = root.subordinate("Intermediate M02")
    leaf_pem, key, _ = leaf(inter)
    validate_lr4_chain(leaf_pem + pem(inter.cert), key, HOST)


def test_accepts_the_cross_signed_root_shape_acm_serves(root: Authority) -> None:
    """ACM chains end in the Amazon root's key cross-signed by an older root."""
    inter = root.subordinate("Intermediate M02")
    starfield = authority("Older Root G2")
    cross = starfield.issue(root.key.public_key(), root.name, ca=True, end=3000)
    leaf_pem, key, _ = leaf(inter)
    validate_lr4_chain(leaf_pem + pem(inter.cert) + pem(cross), key, HOST)
    # Order of the CA certificates does not matter.
    validate_lr4_chain(leaf_pem + pem(cross) + pem(inter.cert), key, HOST)


def test_rejects_chain_that_only_names_the_amazon_root(root: Authority) -> None:
    """A forged issuer name without the root's signature must not pass."""
    forged = authority(root.name.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value)
    leaf_pem, key, _ = leaf(forged)
    assert code_of(leaf_pem, key) == "cert_not_amazon_root"


def test_rejects_unrelated_amazon_root_appended_to_a_foreign_leaf() -> None:
    foreign = authority("Some Other CA")
    leaf_pem, key, _ = leaf(foreign)
    assert code_of(leaf_pem + AMAZON_ROOT_CA_1_PEM, key) == "cert_not_amazon_root"


def test_rejects_missing_or_expired_intermediate(root: Authority) -> None:
    inter = root.subordinate("Intermediate M02")
    leaf_pem, key, _ = leaf(inter)
    assert code_of(leaf_pem, key) == "cert_not_amazon_root"

    stale = root.subordinate("Stale Intermediate", start=-10, end=-1)
    leaf_pem, key, _ = leaf(stale)
    assert code_of(leaf_pem + pem(stale.cert), key) == "cert_not_amazon_root"


def test_validity_period_is_enforced_only_when_asked(root: Authority) -> None:
    expired, key, _ = leaf(root, start=-10, end=-1)
    assert code_of(expired, key) == "cert_expired"
    validate_lr4_chain(expired, key, HOST, check_validity_period=False)

    future, key, _ = leaf(root, start=3)
    assert code_of(future, key) == "cert_not_yet_valid"
    # A clock a few hours off must not reject a fresh certificate.
    slightly_ahead = root.issue(
        new_key().public_key(), _name("leaf"), hosts=(HOST,), start=0
    )
    validate_lr4_chain(pem(slightly_ahead), None, HOST)


def test_hostname_matching(root: Authority) -> None:
    wild, key, _ = leaf(root, "*.example.com")
    validate_lr4_chain(wild, key, "Broker.Example.com.")
    assert code_of(wild, key, "a.b.example.com") == "cert_hostname_mismatch"
    assert code_of(wild, key, "localhost") == "cert_hostname_mismatch"
    assert code_of(wild, key, "") == "cert_hostname_mismatch"

    no_san = root.issue(new_key().public_key(), _name(HOST))
    assert code_of(pem(no_san), None) == "cert_hostname_mismatch"


def test_rejects_unusable_certificates_and_keys(root: Authority) -> None:
    leaf_pem, key, _ = leaf(root)
    assert code_of("not a certificate", key) == "invalid_cert_pem"
    assert code_of("-----BEGIN CERTIFICATE-----\né\n", key) == "invalid_cert_pem"
    assert code_of(leaf_pem, "not a key") == "invalid_key_pem"
    assert code_of(leaf_pem, key_pem(new_key(), b"secret")) == "invalid_key_pem"
    ec_key = key_pem(ec.generate_private_key(ec.SECP256R1()))
    assert code_of(leaf_pem, ec_key) == "key_mismatch"
    assert code_of(leaf_pem, key_pem(new_key())) == "key_mismatch"

    small = root.issue(new_key(1024).public_key(), _name("leaf"), hosts=(HOST,))
    assert code_of(pem(small), None) == "cert_not_rsa2048"


def test_csr_for_a_hostname_longer_than_a_common_name() -> None:
    host = f"{'a' * 60}.{'b' * 20}.example.com"
    csr = build_rsa_csr(new_key(), host)
    san = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == [host]
    assert csr.is_signature_valid


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["a..example.com", f"{'a' * 70}.example.com"])
async def test_dns_check_reports_names_the_idna_codec_refuses(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def encode_only(name: str, *args: Any, **kwargs: Any) -> list[Any]:
        name.encode("idna")  # what the real lookup does first; raises for these names
        return []

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", encode_only)
    ok, ips, error = await async_verify_dns(host)
    assert (ok, ips) == (False, [])
    assert error and "failed" in error


@pytest.mark.asyncio
async def test_dns_check_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await async_verify_dns("  "))[0] is False
    loop = asyncio.get_running_loop()

    async def hang(*args: Any, **kwargs: Any) -> None:
        await asyncio.sleep(5)

    monkeypatch.setattr(loop, "getaddrinfo", hang)
    ok, _, error = await async_verify_dns(HOST, timeout_s=0.01)
    assert not ok and "timed out" in str(error)

    async def refuse(*args: Any, **kwargs: Any) -> None:
        raise socket.gaierror("no such host")

    monkeypatch.setattr(loop, "getaddrinfo", refuse)
    ok, _, error = await async_verify_dns(HOST)
    assert not ok and "no such host" in str(error)

    async def empty(*args: Any, **kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(loop, "getaddrinfo", empty)
    ok, _, error = await async_verify_dns(HOST)
    assert not ok and "No IPv4" in str(error)
