"""Certificate relay and AWS ACME client against a local, scriptable server."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
import hashlib
import hmac
import json
from typing import Any

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
import pytest
import pytest_asyncio

from custom_components.poobots import acme
from custom_components.poobots.acme import (
    AwsAcmeClient,
    CertProvisionError,
    b64u_decode,
    derive_relay_hostname,
    generate_account_key,
    request_relay_certificate,
)
from tests.test_acme_chain import Authority, authority, new_key, pem

BASE_DOMAIN = "relay.example.com"
HOST = "broker.example.com"
EAB_HMAC = base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")


class CertServer:
    """Relay and ACME endpoints; `script[path]` queues replies that replace the defaults."""

    def __init__(self, ca: Authority) -> None:
        self.ca = ca
        self.url = ""
        self.script: dict[str, list[tuple[int, bytes, dict[str, str]]]] = {}
        self.calls: list[str] = []
        self.accounts: dict[str, ec.EllipticCurvePublicKey] = {}
        self.leaf_days = 90
        self.csr: x509.CertificateSigningRequest | None = None
        self.order_status = "ready"

    def reply(
        self,
        path: str,
        status: int,
        body: Any = b"",
        headers: dict[str, str] | None = None,
    ) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.script.setdefault(path, []).append((status, raw, headers or {}))

    def chain(self, csr: x509.CertificateSigningRequest) -> str:
        sans = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        hosts = tuple(sans.value.get_values_for_type(x509.DNSName))
        cert = self.ca.issue(
            csr.public_key(), csr.subject, hosts=hosts, end=self.leaf_days
        )
        return pem(cert)

    async def handle(self, request: web.Request) -> web.Response:
        path = request.path
        self.calls.append(path)
        raw = await request.read()
        if queued := self.script.get(path):
            status, body, headers = queued.pop(0)
            return web.Response(status=status, body=body, headers=headers)
        if path.startswith("/v1/"):
            return self._relay(path, json.loads(raw))
        return self._acme(request.method, path, raw)

    def _relay(self, path: str, body: dict[str, Any]) -> web.Response:
        raw_key = b64u_decode(body["public_key_b64"])
        if path == "/v1/hostname":
            return web.json_response(
                {
                    "hostname": derive_relay_hostname(raw_key, BASE_DOMAIN),
                    "base_domain": BASE_DOMAIN,
                    "signature_prefix": "openix-issue",
                }
            )
        csr = x509.load_pem_x509_csr(body["csr_pem"].encode())
        digest = hashlib.sha256(csr.public_bytes(serialization.Encoding.DER))
        ed25519.Ed25519PublicKey.from_public_bytes(raw_key).verify(
            b64u_decode(body["signature_b64"]),
            f"openix-issue:{body['timestamp']}:{digest.hexdigest()}".encode(),
        )
        return web.json_response({"fullchain_pem": self.chain(csr)})

    def _acme(self, method: str, path: str, raw: bytes) -> web.Response:
        nonce = {"Replay-Nonce": "nonce"}
        base = self.url
        if path == "/directory":
            return web.json_response(
                {
                    "newNonce": f"{base}/nonce",
                    "newAccount": f"{base}/account",
                    "newOrder": f"{base}/order",
                }
            )
        if method == "HEAD":
            return web.Response(headers=nonce)
        jws = json.loads(raw)
        protected = json.loads(b64u_decode(jws["protected"]))
        payload = json.loads(b64u_decode(jws["payload"])) if jws["payload"] else None
        self._verify(jws, protected)
        order = {"status": self.order_status, "finalize": f"{base}/finalize"}
        if path == "/account":
            eab = payload.get("externalAccountBinding")
            if eab:
                expected = hmac.new(
                    b"k" * 32,
                    f"{eab['protected']}.{eab['payload']}".encode(),
                    hashlib.sha256,
                ).digest()
                assert b64u_decode(eab["signature"]) == expected
            account = f"{base}/account/{len(self.accounts) + 1}"
            jwk = protected["jwk"]
            numbers = ec.EllipticCurvePublicNumbers(
                int.from_bytes(b64u_decode(jwk["x"])),
                int.from_bytes(b64u_decode(jwk["y"])),
                ec.SECP256R1(),
            )
            self.accounts[account] = numbers.public_key()
            return web.json_response(
                {}, status=201, headers={**nonce, "Location": account}
            )
        if path == "/order":
            return web.json_response(
                order, status=201, headers={**nonce, "location": f"{base}/order/1"}
            )
        if path == "/finalize":
            self.csr = x509.load_der_x509_csr(b64u_decode(payload["csr"]))
            return web.json_response({"status": "processing"}, headers=nonce)
        if path == "/order/1":
            return web.json_response(
                {"status": "valid", "certificate": f"{base}/cert"}, headers=nonce
            )
        assert path == "/cert" and self.csr is not None
        return web.Response(text=self.chain(self.csr), headers=nonce)

    def _verify(self, jws: dict[str, str], protected: dict[str, Any]) -> None:
        if "kid" not in protected:
            return
        signature = b64u_decode(jws["signature"])
        self.accounts[protected["kid"]].verify(
            encode_dss_signature(
                int.from_bytes(signature[:32]), int.from_bytes(signature[32:])
            ),
            f"{jws['protected']}.{jws['payload']}".encode(),
            ec.ECDSA(hashes.SHA256()),
        )


@pytest.fixture
def issuing_ca(monkeypatch: pytest.MonkeyPatch) -> Authority:
    ca = authority("Stand-in Root CA")
    monkeypatch.setattr(acme, "_trust_anchors", lambda: [ca.cert])
    return ca


@pytest_asyncio.fixture
async def server(issuing_ca: Authority) -> AsyncIterator[CertServer]:
    fake = CertServer(issuing_ca)
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", fake.handle)
    async with TestServer(app) as running:
        fake.url = str(running.make_url("")).rstrip("/")
        yield fake


@pytest_asyncio.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


@pytest.fixture(autouse=True)
def _no_poll_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acme, "_retry_after", lambda headers: 0.0)


async def relay(session: aiohttp.ClientSession, url: str) -> acme.IssuedCertResult:
    return await request_relay_certificate(
        session, url, ed25519.Ed25519PrivateKey.generate(), new_key()
    )


async def relay_code(session: aiohttp.ClientSession, url: str) -> CertProvisionError:
    with pytest.raises(CertProvisionError) as err:
        await relay(session, url)
    return err.value


@pytest.mark.asyncio
async def test_relay_issues_a_chain_for_the_derived_hostname(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    result = await relay(session, server.url + "/")
    assert result.hostname.startswith("u-")
    assert result.hostname.endswith(f".{BASE_DOMAIN}")
    assert result.fullchain_pem.startswith("-----BEGIN CERTIFICATE-----")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (429, b"slow down", "relay_rate_limited"),
        (500, {"error": "boom\nINJECTED"}, "relay_error"),
        (502, b"<html>bad gateway</html>", "relay_error"),
        (200, b"<html>captive portal</html>", "relay_error"),
        (200, b"[1, 2]", "relay_error"),
        (200, b"[" * 60000, "relay_error"),
        (200, b" " * (acme.MAX_RESPONSE_BYTES + 1), "relay_error"),
        (200, {"hostname": "no spaces allowed.example.com"}, "relay_error"),
        (200, {"hostname": "localhost"}, "relay_error"),
        (200, {"hostname": "a." * 200 + "com"}, "relay_error"),
        (200, {"hostname": "u-0.example.com", "base_domain": "example.com"}, "relay_error"),
        (200, {"hostname": HOST, "signature_prefix": "né"}, "relay_error"),
    ],
)
async def test_relay_treats_answers_as_untrusted(
    server: CertServer,
    session: aiohttp.ClientSession,
    status: int,
    body: Any,
    code: str,
) -> None:
    server.reply("/v1/hostname", status, body)
    error = await relay_code(session, server.url)
    assert error.error_code == code
    assert "\n" not in str(error)
    assert len(str(error)) < 500
    assert "/v1/issue" not in server.calls


@pytest.mark.asyncio
async def test_relay_issue_response_must_carry_a_usable_chain(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    server.reply("/v1/issue", 200, {"status": "ok"})
    assert (await relay_code(session, server.url)).error_code == "relay_error"

    other = server.ca.issue(new_key().public_key(), server.ca.name, hosts=(HOST,))
    server.reply("/v1/issue", 200, {"fullchain_pem": pem(other)})
    assert (await relay_code(session, server.url)).error_code == "key_mismatch"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://127.0.0.1:1", "not a url"])
async def test_relay_unreachable(session: aiohttp.ClientSession, url: str) -> None:
    assert (await relay_code(session, url)).error_code == "relay_unreachable"


def acme_client(
    session: aiohttp.ClientSession, server: CertServer, url: str | None = None
) -> AwsAcmeClient:
    return AwsAcmeClient(
        session, url or f"{server.url}/directory", generate_account_key()
    )


async def acme_code(client: AwsAcmeClient, **kwargs: Any) -> CertProvisionError:
    kwargs.setdefault("eab_kid", "kid")
    kwargs.setdefault("eab_hmac", EAB_HMAC)
    with pytest.raises(CertProvisionError) as err:
        await client.issue_certificate(HOST, new_key(), **kwargs)
    return err.value


@pytest.mark.asyncio
async def test_acme_full_order_with_bad_nonce_retry(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    server.reply(
        "/order", 400, {"type": "urn:ietf:params:acme:error:badNonce"}, {}
    )
    client = acme_client(session, server)
    result = await client.issue_certificate(
        HOST, new_key(), eab_kid="kid", eab_hmac=EAB_HMAC
    )
    assert result.hostname == HOST
    assert result.account_url == f"{server.url}/account/1"
    assert server.calls.count("/order") == 2
    assert server.calls[-1] == "/cert"
    # A registered account is not registered twice.
    assert await client.ensure_account() == result.account_url
    assert server.calls.count("/account") == 1


@pytest.mark.asyncio
async def test_acme_order_already_processing_is_polled(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    client = acme_client(session, server)
    await client.ensure_account()
    csr_key = new_key()
    server.csr = acme.build_rsa_csr(csr_key, HOST)
    server.order_status = "processing"
    result = await client.issue_certificate(HOST, csr_key)
    assert result.hostname == HOST
    assert "/finalize" not in server.calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "status", "body", "code"),
    [
        ("/directory", 200, {"meta": {}}, "acme_error"),
        ("/directory", 200, b"<html>", "acme_error"),
        ("/directory", 500, b"down", "acme_error"),
        ("/account", 401, {"detail": "bad binding"}, "acme_auth_failed"),
        ("/account", 201, {}, "acme_error"),
        (
            "/order",
            429,
            {"type": "urn:ietf:params:acme:error:rateLimited"},
            "acme_rate_limited",
        ),
        (
            "/order",
            400,
            {"type": "urn:ietf:params:acme:error:accountDoesNotExist"},
            "acme_account_invalid",
        ),
        ("/order", 403, {"detail": "nope"}, "acme_order_failed"),
        ("/order", 201, b"[]", "acme_order_failed"),
        ("/order", 201, {"status": "pending"}, "acme_domain_pending"),
        ("/order", 201, {"status": "ready"}, "acme_order_failed"),
        ("/order", 201, {"status": "processing"}, "acme_error"),
        ("/order", 201, {"status": "valid"}, "acme_order_failed"),
        ("/order", 201, {"status": "invalid", "error": "CAA"}, "acme_order_failed"),
        ("/finalize", 403, {"detail": "bad csr"}, "acme_order_failed"),
        ("/order/1", 500, b"oops", "acme_order_failed"),
        ("/cert", 404, b"gone", "acme_order_failed"),
        ("/cert", 200, b"\xff\xfe", "invalid_cert_pem"),
        ("/cert", 200, b"x" * (acme.MAX_RESPONSE_BYTES + 1), "acme_error"),
    ],
)
async def test_acme_failures_map_to_codes(
    server: CertServer,
    session: aiohttp.ClientSession,
    path: str,
    status: int,
    body: Any,
    code: str,
) -> None:
    server.reply(path, status, body, {"Replay-Nonce": "n"})
    assert (await acme_code(acme_client(session, server))).error_code == code


@pytest.mark.asyncio
async def test_acme_poll_gives_up(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    error = await acme_code(acme_client(session, server), poll_timeout_s=0.0)
    assert error.error_code == "acme_timeout"


@pytest.mark.asyncio
async def test_acme_rejects_bad_inputs(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    # urlsafe_b64decode silently drops such characters and would sign with a wrong key.
    error = await acme_code(acme_client(session, server), eab_hmac="abc def!ghij")
    assert error.error_code == "acme_auth_failed"
    assert "/account" not in server.calls

    with pytest.raises(CertProvisionError) as err:
        await acme_client(session, server).issue_certificate("nodot", new_key())
    assert err.value.error_code == "cert_hostname_mismatch"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://127.0.0.1:1/directory", "not a url"])
async def test_acme_directory_unreachable(
    server: CertServer, session: aiohttp.ClientSession, url: str
) -> None:
    error = await acme_code(acme_client(session, server, url))
    assert error.error_code == "acme_unreachable"


@pytest.mark.asyncio
async def test_acme_unreachable_endpoints_and_missing_nonce(
    server: CertServer, session: aiohttp.ClientSession
) -> None:
    dead = "http://127.0.0.1:1/x"
    server.reply(
        "/directory",
        200,
        {"newNonce": dead, "newAccount": dead, "newOrder": dead},
    )
    error = await acme_code(acme_client(session, server))
    assert error.error_code == "acme_unreachable"

    server.reply(
        "/directory",
        200,
        {"newNonce": f"{server.url}/nonce", "newAccount": dead, "newOrder": dead},
    )
    error = await acme_code(acme_client(session, server))
    assert error.error_code == "acme_unreachable"

    server.reply("/nonce", 200)
    error = await acme_code(acme_client(session, server))
    assert error.error_code == "acme_error"


def test_retry_after_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert acme._retry_after({}) == 2.0
    assert acme._retry_after({"Retry-After": "0"}) == 1.0
    assert acme._retry_after({"Retry-After": "86400"}) == 10.0
    assert acme._retry_after({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}) == 2.0
