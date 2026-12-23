"""The temporary HTTPS server and the whole over-the-air Stage 1 flash."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
import hashlib
import re
import socket
import ssl
from typing import Any

import aiohttp
import pytest

from custom_components.poobots import ota_manager
from custom_components.poobots.mqtt_server import PoobotsDevice
from custom_components.poobots.ota_manager import (
    CheckpointStore,
    LocalOtaHttpsServer,
    OtaSafetyAbortError,
    async_run_stage1_ota,
)
from tests.conftest import InMemoryHAStore
from tests.test_ota_guards import SERIAL, make_app_image, ready_device, tls_contexts

IMAGE = make_app_image("poobot-stage1", payload=256 * 1024)
DIGEST = hashlib.sha256(IMAGE).hexdigest()


@pytest.fixture
async def tls() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    return await tls_contexts()


@pytest.fixture(autouse=True)
def _fast_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ota_manager, "_POLL_S", 0.01)


def client(context: ssl.SSLContext) -> aiohttp.ClientSession:
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context, force_close=True))


async def download(url: str, context: ssl.SSLContext) -> bytes:
    async with client(context) as session, session.get(url) as resp:
        resp.raise_for_status()
        return await resp.read()


# ---------------------------------------------------------------------------
# The HTTPS server
# ---------------------------------------------------------------------------


def server(context: ssl.SSLContext, image: bytes = IMAGE, **kwargs: Any) -> LocalOtaHttpsServer:
    options: dict[str, Any] = {"host": "127.0.0.1", "port": 0, "chunk_delay_s": 0.0}
    return LocalOtaHttpsServer(image, context, **{**options, **kwargs})


async def test_server_serves_the_image_once_on_an_unguessable_path(
    tls: tuple[ssl.SSLContext, ssl.SSLContext],
) -> None:
    server_ssl, client_ssl = tls
    progress: list[int] = []
    async with server(
        server_ssl, expected_sha256=DIGEST, progress_cb=lambda _s, done, _t: progress.append(done)
    ) as srv:
        await srv.async_start()  # a second start is harmless
        assert re.fullmatch(r"/ota/[0-9a-f]{32}/firmware\.bin", srv.path)
        url = srv.url_for("localhost")
        assert await download(url, client_ssl) == IMAGE
        await asyncio.wait_for(srv.download_complete.wait(), 2)
        assert (srv.downloads_completed, srv.bytes_sent, progress[-1]) == (
            1,
            len(IMAGE),
            len(IMAGE),
        )
        async with client(client_ssl) as session:
            async with session.head(url) as head:
                assert head.status == 405
            async with session.get(url.rsplit("/", 2)[0] + "/guess/firmware.bin") as wrong:
                assert wrong.status == 404
    await srv.async_stop()  # safe to call twice
    with pytest.raises(aiohttp.ClientError):
        await download(url, client_ssl)


def test_server_refuses_images_the_robot_must_not_receive(
    tls_sync: ssl.SSLContext,
) -> None:
    for image in (IMAGE[:5000], make_app_image(flash_code=2), b"\xe9" * 4096):
        with pytest.raises(OtaSafetyAbortError) as err:
            server(tls_sync, image)
        assert err.value.code == "invalid_app_image"
    with pytest.raises(ValueError):
        server(tls_sync, chunk_size=0)
    with pytest.raises(ValueError):
        server(tls_sync, chunk_delay_s=-1)


@pytest.fixture
def tls_sync() -> ssl.SSLContext:
    return ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)


@pytest.mark.parametrize(
    ("hostname", "port", "expected"),
    [
        ("ha.example.test", 8443, "https://ha.example.test:8443"),
        ("ha.example.test", 443, "https://ha.example.test"),
        ("2001:db8::1", 8443, "https://[2001:db8::1]:8443"),
        ("192.0.2.10", 8443, "https://192.0.2.10:8443"),
    ],
)
def test_url_for_builds_a_valid_url(
    tls_sync: ssl.SSLContext, hostname: str, port: int, expected: str
) -> None:
    srv = server(tls_sync, port=port)
    assert srv.url_for(hostname) == expected + srv.path


@pytest.mark.parametrize("hostname", ["", "a b", "host/path", "user@host", "h\nx"])
def test_url_for_refuses_hostile_host_names(tls_sync: ssl.SSLContext, hostname: str) -> None:
    with pytest.raises(OtaSafetyAbortError) as err:
        server(tls_sync).url_for(hostname)
    assert err.value.code == "invalid_host"


async def test_a_closed_gate_stops_the_transfer(
    tls: tuple[ssl.SSLContext, ssl.SSLContext],
) -> None:
    server_ssl, client_ssl = tls
    reasons: list[str | None] = [None, None, "a cat arrived"]
    async with server(server_ssl) as srv:
        srv.gate = lambda: reasons.pop(0) if reasons else None
        with pytest.raises(aiohttp.ClientError):
            await download(srv.url_for("localhost"), client_ssl)
        assert srv.blocked_reason == "a cat arrived"
        assert srv.finished.is_set() and not srv.download_complete.is_set()
        # Once blocked it stays blocked, even if the sensor clears.
        with pytest.raises(aiohttp.ClientResponseError) as refused:
            await download(srv.url_for("localhost"), client_ssl)
        assert refused.value.status == 503


async def test_server_start_failure_raises(tls: tuple[ssl.SSLContext, ssl.SSLContext]) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(OSError):
            await server(tls[0], port=taken.getsockname()[1]).async_start()


# ---------------------------------------------------------------------------
# The whole flash
# ---------------------------------------------------------------------------


class FakeBroker:
    """A robot behind the MQTT broker: answers state requests and runs OTA jobs."""

    def __init__(self, client_ssl: ssl.SSLContext) -> None:
        self.device: PoobotsDevice = ready_device()
        self.devices = {SERIAL: self.device}
        self.client_ssl = client_ssl
        self.commands: list[str] = []
        self.jobs: list[tuple[str, str]] = []
        self.cleared: list[str] = []
        self.downloaded = b""
        self.robot: asyncio.Task[None] | None = None
        self.server: LocalOtaHttpsServer | None = None
        self.send_error: Exception | None = None
        self.publish_error: Exception | None = None
        self.on_state_request: Callable[[], None] = self._report_ready
        self.on_job: Callable[[str, str], Awaitable[None]] = self.install

    def _report_ready(self) -> None:
        self.device.state.status = "ready"

    def report_job(self, job_id: str, status: str) -> None:
        self.device.last_job_status = {
            "job_id": job_id,
            "status": status,
            "status_details": None,
            "timestamp": 0.0,
        }

    async def install(self, job_id: str, url: str) -> None:
        self.downloaded = await download(url, self.client_ssl)
        self.report_job(job_id, "SUCCEEDED")

    async def async_send_commands(self, serial: str, commands: Sequence[str]) -> None:
        if self.send_error is not None:
            raise self.send_error
        self.commands.extend(commands)
        self.on_state_request()

    async def async_publish_ota_job(self, serial: str, job_id: str, firmware_url: str) -> None:
        if self.publish_error is not None:
            raise self.publish_error
        self.jobs.append((job_id, firmware_url))

        async def act() -> None:
            await self.on_job(job_id, firmware_url)

        self.robot = asyncio.create_task(act())

    def clear_ota_job(self, serial: str) -> None:
        self.cleared.append(serial)

    @asynccontextmanager
    async def serve(self, srv: LocalOtaHttpsServer) -> AsyncIterator[None]:
        self.server = srv
        await srv.async_start()
        try:
            yield
        finally:
            await srv.async_stop()

    async def settle(self) -> None:
        if self.robot is not None:
            with suppress(aiohttp.ClientError):
                await self.robot


@pytest.fixture
async def broker(tls: tuple[ssl.SSLContext, ssl.SSLContext]) -> AsyncIterator[FakeBroker]:
    fake = FakeBroker(tls[1])
    yield fake
    await fake.settle()


@pytest.fixture
def flash(
    tls: tuple[ssl.SSLContext, ssl.SSLContext], broker: FakeBroker
) -> Callable[..., Awaitable[None]]:
    async def run(**changes: Any) -> None:
        options: dict[str, Any] = {
            "serial": SERIAL,
            "broker": broker,
            "image": IMAGE,
            "expected_sha256": DIGEST,
            "ssl_context": tls[0],
            "hostname": "localhost",
            "port": 0,
            "serve": broker.serve,
            "state_timeout_s": 1.0,
            "download_timeout_s": 60.0,  # a busy computer is slow; a test about running out of time sets its own
            "result_timeout_s": 2.0,
        }
        await async_run_stage1_ota(**{**options, **changes})

    return run


Flash = Callable[..., Awaitable[None]]


async def code_of(flash: Flash, **changes: Any) -> str:
    with pytest.raises(OtaSafetyAbortError) as err:
        await flash(**changes)
    return err.value.code


def assert_shut_down(broker: FakeBroker) -> None:
    assert broker.cleared == [SERIAL]
    assert broker.server is not None and broker.server.finished.is_set()


async def test_flash_delivers_the_image_and_records_the_step(
    flash: Flash, broker: FakeBroker
) -> None:
    store = CheckpointStore(store=InMemoryHAStore())
    await flash(checkpoint_store=store, serial=SERIAL.lower())
    assert broker.downloaded == IMAGE
    assert broker.commands == [ota_manager.MACRO_REQUEST_STATE]
    assert store.get(SERIAL).stage1_flashed
    assert_shut_down(broker)


async def test_flash_uses_the_default_server_context(flash: Flash, broker: FakeBroker) -> None:
    await flash(serve=ota_manager._serve_ota)
    assert broker.downloaded == IMAGE


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"expected_sha256": ""}, "invalid_sha256"),
        ({"expected_sha256": "0" * 64}, "sha256_mismatch"),
        (
            {"image": IMAGE[:4000], "expected_sha256": hashlib.sha256(IMAGE[:4000]).hexdigest()},
            "invalid_app_image",
        ),
        ({"hostname": "not a host"}, "invalid_host"),
    ],
)
async def test_bad_input_starts_nothing(
    flash: Flash, broker: FakeBroker, changes: dict[str, Any], expected: str
) -> None:
    assert await code_of(flash, **changes) == expected
    assert broker.server is None and broker.jobs == [] and broker.commands == []


def _cat(broker: FakeBroker) -> None:
    broker.device.state.status = "ready"
    broker.device.state.cat_detected = True


def _wrong_firmware(broker: FakeBroker) -> None:
    broker.device.state.status = "ready"
    broker.device.state.esp_version = "1.4.5"


@pytest.mark.parametrize("change", [_cat, _wrong_firmware])
async def test_telemetry_that_changed_since_the_dialog_blocks_the_job(
    flash: Flash, broker: FakeBroker, change: Callable[[FakeBroker], None]
) -> None:
    broker.on_state_request = lambda: change(broker)
    assert await code_of(flash) == "preflight_changed"
    assert broker.jobs == []
    assert broker.server is not None and broker.server.finished.is_set()


async def test_a_robot_that_does_not_answer_is_not_flashed(
    flash: Flash, broker: FakeBroker
) -> None:
    """An old "Ready" must not be reused when the robot stays silent."""
    broker.on_state_request = lambda: None
    assert await code_of(flash, state_timeout_s=0.1) == "stale_telemetry"
    assert broker.jobs == []
    assert broker.device.state.status == "ready"


async def test_a_disconnected_robot_is_not_flashed(flash: Flash, broker: FakeBroker) -> None:
    broker.device.connected = False
    assert await code_of(flash) == "preflight_changed"
    assert broker.jobs == []


@pytest.mark.parametrize("error", [ConnectionError(), ValueError()])
async def test_a_failing_state_request_is_reported(
    flash: Flash, broker: FakeBroker, error: Exception
) -> None:
    broker.send_error = error
    assert await code_of(flash) == "robot_unreachable"


async def test_a_failing_publish_withdraws_the_job(flash: Flash, broker: FakeBroker) -> None:
    broker.publish_error = ConnectionError()
    assert await code_of(flash) == "robot_unreachable"
    assert_shut_down(broker)


async def _ignore(_job_id: str, _url: str) -> None:
    return None


async def test_a_robot_that_never_downloads_times_out(flash: Flash, broker: FakeBroker) -> None:
    broker.on_job = _ignore
    assert await code_of(flash, download_timeout_s=0.1) == "download_timeout"
    assert_shut_down(broker)


async def test_a_job_refused_by_the_robot_fails_at_once(flash: Flash, broker: FakeBroker) -> None:
    async def refuse(job_id: str, _url: str) -> None:
        broker.report_job(job_id, "REJECTED")

    broker.on_job = refuse
    assert await code_of(flash) == "ota_job_failed"
    assert_shut_down(broker)


async def test_a_failure_after_the_download_is_not_success(
    flash: Flash, broker: FakeBroker
) -> None:
    async def fail_late(job_id: str, url: str) -> None:
        await download(url, broker.client_ssl)
        broker.report_job(job_id, "FAILED")

    broker.on_job = fail_late
    store = CheckpointStore(store=InMemoryHAStore())
    assert await code_of(flash, checkpoint_store=store) == "ota_job_failed"
    assert not store.get(SERIAL).stage1_flashed


async def test_a_status_for_another_job_is_ignored(flash: Flash, broker: FakeBroker) -> None:
    broker.report_job("poobots-stage1-older", "FAILED")
    await flash()
    assert broker.downloaded == IMAGE


@pytest.mark.parametrize("ending", ["silent", "disconnect"])
async def test_a_rebooting_robot_counts_as_success(
    flash: Flash, broker: FakeBroker, ending: str
) -> None:
    async def reboot(_job_id: str, url: str) -> None:
        await download(url, broker.client_ssl)
        if ending == "disconnect":
            broker.device.connected = False

    broker.on_job = reboot
    await flash(result_timeout_s=0.2)
    assert_shut_down(broker)


async def test_a_lost_mqtt_link_alone_does_not_stop_the_download(
    flash: Flash, broker: FakeBroker
) -> None:
    async def install(job_id: str, url: str) -> None:
        broker.device.connected = False
        await broker.install(job_id, url)

    broker.on_job = install
    await flash()
    assert broker.downloaded == IMAGE


async def test_a_cat_arriving_mid_download_aborts_the_transfer(
    flash: Flash, broker: FakeBroker
) -> None:
    received = 0

    async def interrupted(_job_id: str, url: str) -> None:
        nonlocal received
        async with client(broker.client_ssl) as session, session.get(url) as resp:
            async for chunk in resp.content.iter_any():
                received += len(chunk)
                broker.device.state.cat_detected = True

    broker.on_job = interrupted
    assert await code_of(flash) == "preflight_changed"
    await broker.settle()
    assert 0 < received < len(IMAGE)
    assert_shut_down(broker)


async def test_a_server_stopped_from_outside_ends_the_flash(
    flash: Flash, broker: FakeBroker
) -> None:
    async def unload(_job_id: str, _url: str) -> None:
        assert broker.server is not None
        await broker.server.async_stop()

    broker.on_job = unload
    assert await code_of(flash) == "ota_server_stopped"
    assert_shut_down(broker)


async def test_an_occupied_port_is_reported(flash: Flash, broker: FakeBroker) -> None:
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen()
        assert await code_of(flash, port=taken.getsockname()[1]) == "server_start_failed"
    assert broker.jobs == []


async def test_only_one_flash_per_robot_and_cancel_cleans_up(
    flash: Flash, broker: FakeBroker
) -> None:
    broker.on_job = _ignore
    running = asyncio.ensure_future(flash(download_timeout_s=30))
    while not broker.jobs:
        await asyncio.sleep(0.01)
    assert await code_of(flash) == "ota_in_progress"
    assert len(broker.jobs) == 1

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert_shut_down(broker)

    broker.on_job = broker.install
    await flash()
    assert broker.downloaded == IMAGE
