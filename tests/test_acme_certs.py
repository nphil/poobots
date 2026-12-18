"""Tests for Poobots ACME validation, DNS verification, and local Device CA."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import pytest

from custom_components.poobots.acme import (
    CertProvisionError,
    async_verify_dns,
    load_private_key_pem,
    validate_lr4_chain,
)
from custom_components.poobots.certs import PoobotsCertStore

from tests.conftest import (
    InMemoryHAStore,
    generate_self_signed_rsa_cert,
    generate_test_amazon_chain,
)


@pytest.mark.asyncio
async def test_cert_store_creates_25y_device_ca_and_mints_robot_creds() -> None:
    """PoobotsCertStore generates a 25-year Local Device CA and mints RSA-2048 robot creds."""
    backing = InMemoryHAStore()
    store = PoobotsCertStore(backing)
    await store.async_load()

    assert store.device_ca_cert_pem.startswith("-----BEGIN CERTIFICATE-----")
    assert store.device_ca_key_pem.startswith("-----BEGIN PRIVATE KEY-----")
    assert backing.save_count == 1

    ca_cert = x509.load_pem_x509_certificate(store.device_ca_cert_pem.encode("ascii"))
    ca_cn = ca_cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value
    assert ca_cn == "Poobots Local Device CA"

    ca_bc = ca_cert.extensions.get_extension_for_class(x509.BasicConstraints).value
    assert ca_bc.ca is True
    assert ca_cert.not_valid_after_utc - ca_cert.not_valid_before_utc >= timedelta(
        days=365 * 24
    )

    # Reloading from the same backing store reuses the existing Device CA
    store2 = PoobotsCertStore(backing)
    await store2.async_load()
    assert store2.device_ca_cert_pem == store.device_ca_cert_pem

    # Mint client credentials for fake placeholder serial LR4S000001
    cert_pem, key_pem = store.mint_robot_credentials("LR4S000001")
    dev_cert = x509.load_pem_x509_certificate(cert_pem.encode("ascii"))
    dev_key = load_private_key_pem(key_pem)

    assert isinstance(dev_key, rsa.RSAPrivateKey)
    assert dev_key.key_size == 2048
    assert isinstance(dev_cert.public_key(), rsa.RSAPublicKey)
    assert dev_cert.public_key().key_size == 2048
    assert dev_cert.public_key().public_numbers() == dev_key.public_key().public_numbers()

    cn_attrs = dev_cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    assert [attr.value for attr in cn_attrs] == ["LR4S000001"]
    assert dev_cert.issuer == ca_cert.subject
    assert dev_cert.not_valid_after_utc - datetime.now(timezone.utc) > timedelta(
        days=365 * 24
    )
    eku = dev_cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert ExtendedKeyUsageOID.CLIENT_AUTH in eku

    # Signature verifies against the local Device CA public key
    dev_cert.verify_directly_issued_by(ca_cert)

    # Invalid serials are rejected cleanly
    with pytest.raises(ValueError, match="Invalid robot serial"):
        store.mint_robot_credentials("bad serial!")


def test_validate_lr4_chain_rejects_self_signed_non_amazon_chain() -> None:
    """validate_lr4_chain rejects self-signed non-Amazon-Root-CA-1 certificates."""
    cert_pem, key_pem = generate_self_signed_rsa_cert("broker.example.com")
    with pytest.raises(CertProvisionError) as exc_info:
        validate_lr4_chain(cert_pem, key_pem, "broker.example.com")
    assert exc_info.value.error_code == "cert_not_amazon_root"


def test_validate_lr4_chain_rejects_mismatched_san_hostname() -> None:
    """validate_lr4_chain rejects mismatched SAN hostnames with CertProvisionError."""
    fullchain_pem, key_pem, _ = generate_test_amazon_chain("broker.example.com")
    with pytest.raises(CertProvisionError) as exc_info:
        validate_lr4_chain(fullchain_pem, key_pem, "other.example.com")
    assert exc_info.value.error_code == "cert_hostname_mismatch"


def test_validate_lr4_chain_accepts_valid_amazon_chain_and_rejects_key_mismatch() -> None:
    """validate_lr4_chain accepts a valid Amazon Root CA 1 chain and catches bad keys."""
    fullchain_pem, key_pem, _ = generate_test_amazon_chain("broker.example.com")
    not_before, not_after = validate_lr4_chain(
        fullchain_pem, key_pem, "broker.example.com"
    )
    assert not_before < datetime.now(timezone.utc) < not_after

    _, wrong_key_pem = generate_self_signed_rsa_cert("broker.example.com")
    with pytest.raises(CertProvisionError) as exc_info:
        validate_lr4_chain(fullchain_pem, wrong_key_pem, "broker.example.com")
    assert exc_info.value.error_code == "key_mismatch"

    expired_chain, expired_key, _ = generate_test_amazon_chain(
        "broker.example.com", days_valid=-2
    )
    with pytest.raises(CertProvisionError) as exc_info:
        validate_lr4_chain(expired_chain, expired_key, "broker.example.com")
    assert exc_info.value.error_code == "cert_expired"


@pytest.mark.asyncio
async def test_async_verify_dns_localhost() -> None:
    """async_verify_dns('localhost') resolves IPv4 loopback cleanly."""
    ok, ips, err = await async_verify_dns("localhost")
    assert ok is True
    assert err is None
    assert "127.0.0.1" in ips

    ok_match, ips_match, err_match = await async_verify_dns(
        "localhost", expected_ip="127.0.0.1"
    )
    assert ok_match is True
    assert err_match is None
    assert "127.0.0.1" in ips_match

    ok_mismatch, ips_mismatch, err_mismatch = await async_verify_dns(
        "localhost", expected_ip="192.0.2.10"
    )
    assert ok_mismatch is False
    assert "127.0.0.1" in ips_mismatch
    assert err_mismatch is not None and "192.0.2.10" in err_mismatch
