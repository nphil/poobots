"""PoobotsCertStore persistence, renewal and TLS context behaviour."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import os
from pathlib import Path
import ssl
import sys
import types
from typing import Any

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
import pytest

from custom_components.poobots import certs
from custom_components.poobots.acme import (
    AMAZON_ROOT_CA_1_PEM,
    CertProvisionError,
    IssuedCertResult,
    dump_private_key_pem,
    validate_lr4_chain,
)
from custom_components.poobots.certs import PoobotsCertStore
from tests.conftest import InMemoryHAStore, generate_test_amazon_chain
from tests.test_acme_chain import Authority, key_pem, leaf, new_key, pem
from tests.test_acme_client import (
    EAB_HMAC,
    CertServer,
    _no_poll_delay,  # noqa: F401  (autouse fixture)
    issuing_ca,  # noqa: F401  (fixture)
    server,  # noqa: F401  (fixture)
    session,  # noqa: F401  (fixture)
)

HOST = "broker.example.com"


async def loaded(
    main: InMemoryHAStore | None = None, identity: InMemoryHAStore | None = None
) -> PoobotsCertStore:
    store = PoobotsCertStore(main or InMemoryHAStore(), identity or InMemoryHAStore())
    await store.async_load()
    return store


async def installed(days: int = 90, main: InMemoryHAStore | None = None) -> PoobotsCertStore:
    store = await loaded(main)
    chain, key, _ = generate_test_amazon_chain(HOST, days_valid=days)
    await store.async_install_manual_cert(HOST, chain, key)
    return store


# --- persistence ------------------------------------------------------------


@pytest.mark.asyncio
async def test_lost_main_file_restores_device_ca_and_identity() -> None:
    main, identity = InMemoryHAStore(), InMemoryHAStore()
    first = await loaded(main, identity)

    # HA renames an unreadable storage file away and returns None.
    empty = InMemoryHAStore()
    second = await loaded(empty, identity)
    assert second.device_ca_cert_pem == first.device_ca_cert_pem
    assert second.device_ca_key_pem == first.device_ca_key_pem
    assert empty.data is not None and main.data is not None
    assert empty.data["identity_key_pem"] == main.data["identity_key_pem"]


@pytest.mark.asyncio
async def test_existing_install_gets_a_backup_copy() -> None:
    main = InMemoryHAStore()
    await PoobotsCertStore(main).async_load()
    identity = InMemoryHAStore()
    await loaded(main, identity)
    assert main.data is not None and identity.data is not None
    assert identity.data == {
        key: main.data[key]
        for key in ("device_ca_cert_pem", "device_ca_key_pem", "identity_key_pem")
    }
    assert main.save_count == 1


@pytest.mark.asyncio
async def test_damaged_device_ca_is_never_replaced() -> None:
    good = InMemoryHAStore()
    await loaded(good)
    other = InMemoryHAStore()
    await loaded(other)
    assert good.data is not None and other.data is not None

    half = {k: v for k, v in good.data.items() if k != "device_ca_key_pem"}
    mismatched = {**good.data, "device_ca_key_pem": other.data["device_ca_key_pem"]}
    garbage = {**good.data, "device_ca_key_pem": "garbage"}
    ec_key = {
        **good.data,
        "device_ca_key_pem": dump_private_key_pem(
            ec.generate_private_key(ec.SECP256R1())
        ),
    }
    for damaged in (half, mismatched, garbage, ec_key):
        backing = InMemoryHAStore(damaged)
        store = PoobotsCertStore(backing)
        with pytest.raises(CertProvisionError) as err:
            await store.async_load()
        assert err.value.error_code == "device_ca_corrupt"
        assert backing.save_count == 0
        assert backing.data == damaged


@pytest.mark.asyncio
async def test_from_hass_uses_private_atomic_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[tuple[str, dict[str, Any]]] = []

    def fake_store(hass: Any, version: int, key: str, **kwargs: Any) -> InMemoryHAStore:
        created.append((key, kwargs))
        return InMemoryHAStore()

    module = types.ModuleType("homeassistant.helpers.storage")

    class Store:
        def __class_getitem__(cls, item: Any) -> Any:
            return cls

        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            return fake_store(*args, **kwargs)

    module.Store = Store  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.storage", module)

    await PoobotsCertStore.from_hass(object()).async_load()  # type: ignore[arg-type]
    assert [key for key, _ in created] == ["poobots.certs", "poobots.certs_identity"]
    assert all(kw == {"private": True, "atomic_writes": True} for _, kw in created)


@pytest.mark.asyncio
async def test_concurrent_first_load_creates_one_ca() -> None:
    main = InMemoryHAStore()
    store = PoobotsCertStore(main)
    await asyncio.gather(store.async_load(), store.async_load(), store.async_load())
    assert main.save_count == 1


@pytest.mark.asyncio
async def test_saved_documents_are_never_mutated_afterwards() -> None:
    saved: list[dict[str, Any]] = []

    class Recording(InMemoryHAStore):
        async def async_save(self, data: dict[str, Any]) -> None:
            saved.append(data)

    store = PoobotsCertStore(Recording())
    await store.async_load()
    before = dict(saved[0])
    chain, key, _ = generate_test_amazon_chain(HOST)
    await store.async_install_manual_cert(HOST, chain, key)
    assert saved[0] == before
    assert saved[1]["server_cert_pem"] != before.get("server_cert_pem")


# --- status -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_status_is_cached_and_expiry_is_judged_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = await installed(days=40)

    def no_revalidation(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("certificate re-validated on a status read")

    monkeypatch.setattr(certs, "validate_lr4_chain", no_revalidation)
    status = store.get_status()
    assert status.valid and not status.needs_renewal
    assert status.days_remaining == 39

    real = datetime

    class Later(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return real.now(tz) + timedelta(days=41)

    monkeypatch.setattr(certs, "datetime", Later)
    status = store.get_status()
    assert not status.valid and status.needs_renewal
    assert status.days_remaining == 0
    assert status.not_after is not None
    assert status.error and "expired" in status.error


@pytest.mark.asyncio
async def test_status_of_expired_and_unreadable_stored_certificates() -> None:
    main = InMemoryHAStore()
    await installed(main=main)
    assert main.data is not None
    chain, key, _ = generate_test_amazon_chain(HOST, days_valid=-2)
    main.data.update(server_cert_pem=chain, server_key_pem=key)
    status = (await loaded(main)).get_status()
    assert not status.valid and status.not_after is not None

    main.data["server_cert_pem"] = "garbage"
    status = (await loaded(main)).get_status()
    assert not status.valid and status.not_after is None and status.error

    empty = (await loaded()).get_status()
    assert empty.error == "No broker certificate installed yet"


@pytest.mark.asyncio
async def test_broker_ca_is_the_amazon_root_not_the_device_ca() -> None:
    store = await loaded()
    assert store.broker_ca_pem == AMAZON_ROOT_CA_1_PEM
    assert store.broker_ca_pem != store.device_ca_cert_pem


@pytest.mark.asyncio
async def test_manual_install_keeps_the_old_certificate_on_bad_input() -> None:
    store = await installed()
    before = store.server_cert_pem
    chain, key, _ = generate_test_amazon_chain("other.example.com")
    with pytest.raises(CertProvisionError):
        await store.async_install_manual_cert(HOST, chain, key)
    assert store.server_cert_pem == before and store.get_status().valid


# --- renewal ----------------------------------------------------------------


def fake_relay(
    monkeypatch: pytest.MonkeyPatch, ca: Authority, *, hostname: str = HOST, days: int = 90
) -> list[str]:
    calls: list[str] = []

    async def issue(
        _session: Any, relay_url: str, identity: Any, server_key: Any
    ) -> IssuedCertResult:
        assert isinstance(identity, ed25519.Ed25519PrivateKey)
        calls.append(relay_url)
        await asyncio.sleep(0.01)
        cert = ca.issue(
            server_key.public_key(), ca.name, hosts=(hostname,), end=days
        )
        return IssuedCertResult(
            hostname=hostname,
            fullchain_pem=pem(cert),
            not_before=cert.not_valid_before_utc,
            not_after=cert.not_valid_after_utc,
        )

    monkeypatch.setattr(certs, "request_relay_certificate", issue)
    return calls


NO_SESSION: Any = None


@pytest.mark.asyncio
async def test_relay_provision_then_renew(
    monkeypatch: pytest.MonkeyPatch, issuing_ca: Authority  # noqa: F811
) -> None:
    calls = fake_relay(monkeypatch, issuing_ca, days=10)
    store = await loaded()
    await store.async_provision_relay(NO_SESSION, "https://relay.example.com/")
    assert store.mode == "relay" and store.broker_host == HOST
    assert store.relay_url == "https://relay.example.com"

    # 10 days left is inside the renewal window.
    assert await store.async_renew_if_needed(NO_SESSION) is True
    assert calls[-1] == "https://relay.example.com"

    fake_relay(monkeypatch, issuing_ca, days=90)
    assert await store.async_renew_if_needed(NO_SESSION) is True
    assert await store.async_renew_if_needed(NO_SESSION) is False
    assert await store.async_renew_if_needed(NO_SESSION, force=True) is True
    validate_lr4_chain(store.server_cert_pem, store.server_key_pem, store.broker_host)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hostname", "days", "code"),
    [
        ("changed.example.com", 90, "relay_hostname_changed"),
        (HOST, 5, "cert_not_newer"),
    ],
)
async def test_worse_renewal_keeps_the_working_certificate(
    monkeypatch: pytest.MonkeyPatch,
    issuing_ca: Authority,  # noqa: F811
    hostname: str,
    days: int,
    code: str,
) -> None:
    fake_relay(monkeypatch, issuing_ca, days=12)
    main = InMemoryHAStore()
    store = await loaded(main)
    await store.async_provision_relay(NO_SESSION)
    before = dict(main.data or {})

    fake_relay(monkeypatch, issuing_ca, hostname=hostname, days=days)
    with pytest.raises(CertProvisionError) as err:
        await store.async_renew_if_needed(NO_SESSION)
    assert err.value.error_code == code
    assert main.data == before
    assert store.broker_host == HOST and store.get_status().valid


@pytest.mark.asyncio
async def test_overlapping_renewals_and_installs_do_not_mix(
    monkeypatch: pytest.MonkeyPatch, issuing_ca: Authority  # noqa: F811
) -> None:
    calls = fake_relay(monkeypatch, issuing_ca)
    store = await loaded()
    await asyncio.gather(
        store.async_renew_if_needed(NO_SESSION),
        store.async_renew_if_needed(NO_SESSION),
    )
    assert len(calls) == 1

    chain, key, _ = leaf(issuing_ca)
    await asyncio.gather(
        store.async_provision_relay(NO_SESSION),
        store.async_install_manual_cert(HOST, chain, key),
    )
    validate_lr4_chain(store.server_cert_pem, store.server_key_pem, HOST)
    assert store.mode == "manual"


@pytest.mark.asyncio
async def test_manual_certificates_are_never_renewed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = await installed(days=5)
    assert await store.async_renew_if_needed(NO_SESSION) is False
    assert "needs attention" in caplog.text
    store = await installed()
    assert await store.async_renew_if_needed(NO_SESSION, force=True) is False


@pytest.mark.asyncio
async def test_stored_keys_of_the_wrong_kind_are_reported() -> None:
    main = InMemoryHAStore()
    await loaded(main)
    assert main.data is not None
    good = dict(main.data)

    main.data["identity_key_pem"] = key_pem(new_key())
    store = await loaded(main)
    with pytest.raises(CertProvisionError, match="Ed25519"):
        await store.async_provision_relay(NO_SESSION)

    main.data = {**good, "server_key_pem": "garbage"}
    store = await loaded(main)
    with pytest.raises(CertProvisionError, match="server key"):
        await store.async_provision_relay(NO_SESSION)

    main.data = {
        **good,
        "acme_directory": "https://acme.example.com/directory",
        "acme_account_key_pem": key_pem(new_key()),
    }
    store = await loaded(main)
    with pytest.raises(CertProvisionError, match="ACME account key"):
        await store.async_provision_aws_acme(
            NO_SESSION, HOST, "https://acme.example.com/directory"
        )


@pytest.mark.asyncio
async def test_renewal_without_saved_acme_settings_fails() -> None:
    main = InMemoryHAStore()
    await loaded(main)
    assert main.data is not None
    main.data["mode"] = "aws_acme"
    with pytest.raises(CertProvisionError, match="configuration"):
        await (await loaded(main)).async_renew_if_needed(NO_SESSION)


# --- AWS ACME through the store ---------------------------------------------


@pytest.mark.asyncio
async def test_acme_account_is_kept_for_renewals(
    server: CertServer, session: aiohttp.ClientSession  # noqa: F811
) -> None:
    main = InMemoryHAStore()
    store = await loaded(main)
    directory = f"{server.url}/directory"
    server.leaf_days = 10
    await store.async_provision_aws_acme(
        session, "Broker.Example.com.", directory, eab_kid="kid", eab_hmac=EAB_HMAC
    )
    assert store.mode == "aws_acme" and store.broker_host == HOST
    assert store.acme_directory == directory
    assert main.data is not None and "kid" not in main.data.values()

    server.leaf_days = 90
    assert await store.async_renew_if_needed(session) is True
    assert server.calls.count("/account") == 1


@pytest.mark.asyncio
async def test_acme_account_is_saved_even_when_issuing_fails(
    server: CertServer, session: aiohttp.ClientSession  # noqa: F811
) -> None:
    main = InMemoryHAStore()
    store = await loaded(main)
    directory = f"{server.url}/directory"
    server.reply("/order", 403, {"detail": "no"}, {"Replay-Nonce": "n"})
    with pytest.raises(CertProvisionError):
        await store.async_provision_aws_acme(
            session, HOST, directory, eab_kid="kid", eab_hmac=EAB_HMAC
        )
    assert main.data is not None and main.data["acme_account_url"]

    # EAB credentials are single-use: the retry must not register again.
    await store.async_provision_aws_acme(session, HOST, directory)
    assert server.calls.count("/account") == 1


@pytest.mark.asyncio
async def test_deleted_acme_account_is_replaced_with_new_credentials(
    server: CertServer, session: aiohttp.ClientSession  # noqa: F811
) -> None:
    store = await loaded()
    directory = f"{server.url}/directory"
    await store.async_provision_aws_acme(
        session, HOST, directory, eab_kid="kid", eab_hmac=EAB_HMAC
    )
    gone = {"type": "urn:ietf:params:acme:error:accountDoesNotExist"}

    server.reply("/order", 400, gone, {"Replay-Nonce": "n"})
    with pytest.raises(CertProvisionError) as err:
        await store.async_provision_aws_acme(session, HOST, directory)
    assert err.value.error_code == "acme_account_invalid"

    server.reply("/order", 400, gone, {"Replay-Nonce": "n"})
    await store.async_provision_aws_acme(
        session, HOST, directory, eab_kid="kid2", eab_hmac=EAB_HMAC
    )
    assert server.calls.count("/account") == 2


@pytest.mark.asyncio
async def test_failed_switch_of_directory_keeps_the_live_account(
    server: CertServer, session: aiohttp.ClientSession  # noqa: F811
) -> None:
    main = InMemoryHAStore()
    store = await loaded(main)
    directory = f"{server.url}/directory"
    await store.async_provision_aws_acme(
        session, HOST, directory, eab_kid="kid", eab_hmac=EAB_HMAC
    )
    before = dict(main.data or {})
    server.reply("/order", 403, {"detail": "no"}, {"Replay-Nonce": "n"})
    with pytest.raises(CertProvisionError):
        await store.async_provision_aws_acme(
            session, HOST, f"{directory}?other", eab_kid="k2", eab_hmac=EAB_HMAC
        )
    assert main.data == before


# --- TLS contexts and robot credentials -------------------------------------


@pytest.mark.asyncio
async def test_tls_contexts_load_keys_from_owner_only_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = await installed()
    modes: list[tuple[int, int]] = []
    paths: list[Path] = []
    real = ssl.SSLContext.load_cert_chain

    def spy(ctx: ssl.SSLContext, certfile: Any, keyfile: Any, **kw: Any) -> None:
        paths.append(Path(keyfile))
        modes.append(
            (
                os.stat(keyfile).st_mode & 0o777,
                os.stat(Path(keyfile).parent).st_mode & 0o777,
            )
        )
        real(ctx, certfile, keyfile, **kw)

    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", spy)
    mqtt = await store.async_build_mqtt_ssl_context()
    ota = await store.async_build_ota_https_ssl_context()
    assert mqtt.verify_mode == ssl.CERT_REQUIRED
    assert ota.verify_mode == ssl.CERT_NONE
    assert modes == [(0o600, 0o700)] * 2
    assert not any(path.parent.exists() for path in paths)


@pytest.mark.asyncio
async def test_tls_context_needs_a_certificate_and_a_device_ca() -> None:
    with pytest.raises(CertProvisionError, match="not provisioned"):
        (await loaded()).build_mqtt_ssl_context()
    store = await installed()
    store._data = {k: v for k, v in store._data.items() if k != "device_ca_cert_pem"}
    with pytest.raises(CertProvisionError, match="Device CA"):
        store.build_mqtt_ssl_context()


@pytest.mark.asyncio
async def test_robot_credentials_need_a_loaded_ca() -> None:
    with pytest.raises(CertProvisionError, match="not initialized"):
        PoobotsCertStore(InMemoryHAStore()).mint_robot_credentials("LR4S000001")
    store = PoobotsCertStore(InMemoryHAStore())
    cert_pem, _ = await store.async_mint_robot_credentials("LR4S000001")
    x509.load_pem_x509_certificate(cert_pem.encode()).verify_directly_issued_by(
        x509.load_pem_x509_certificate(store.device_ca_cert_pem.encode())
    )
