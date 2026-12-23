"""Live loopback tests of the mTLS MQTT broker, including hostile robots."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
from pathlib import Path
import ssl
import tempfile
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.poobots import mqtt_server as ms
from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import (
    AWS_JOBS_GET_ACCEPTED_FMT,
    AWS_JOBS_GET_FMT,
    AWS_JOBS_NOTIFY_NEXT_FMT,
    LR4_CMD_TOPIC_FMT,
    LR4_STATE_TOPIC_FMT,
    REFRESH_COMMANDS,
)
from custom_components.poobots.mqtt_server import PoobotsDevice, PoobotsMqttBroker
from custom_components.poobots.protocol import (
    MQTT_CONNACK,
    MQTT_PINGRESP,
    MQTT_PUBACK,
    MQTT_PUBCOMP,
    MQTT_PUBLISH,
    MQTT_PUBREC,
    MQTT_SUBACK,
    MQTT_UNSUBACK,
    UnsafeOpcodeError,
    build_mqtt_connect,
    build_mqtt_disconnect,
    build_mqtt_pingreq,
    build_mqtt_publish,
    build_mqtt_subscribe,
    build_mqtt_unsubscribe,
    parse_mqtt_publish,
    read_mqtt_packet,
)
from tests.conftest import (
    InMemoryHAStore,
    generate_self_signed_rsa_cert,
    generate_test_amazon_chain,
)


@pytest.mark.asyncio
async def test_disconnect_grace_timer_notifies_offline_and_cancels_on_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Grace expiry timer fires _notify_state once grace elapses, and cancels on reconnect."""
    from custom_components.poobots import mqtt_server as ms

    monkeypatch.setattr(ms, "RECONNECT_GRACE_S", 0.02)
    cert_store = PoobotsCertStore(InMemoryHAStore())
    broker = PoobotsMqttBroker(cert_store, bind_host="127.0.0.1", port=0)

    dev = broker.seed_device("LR4S000099")
    dev.connected = False
    dev.link_lost_at = ms.time.monotonic() - 1.0  # already past 0.02s grace

    notified = asyncio.Event()
    events: list[bool] = []

    def _on_state(d: PoobotsDevice) -> None:
        events.append(d.reachable)
        notified.set()

    broker.register_listener(_on_state)
    broker._schedule_grace_expiry(dev)
    assert "LR4S000099" in broker._grace_timers

    await asyncio.wait_for(notified.wait(), timeout=2.0)
    assert events == [False]
    assert "LR4S000099" not in broker._grace_timers

    # Scheduling then cancelling (as on reconnect/stop) prevents firing
    events.clear()
    broker._schedule_grace_expiry(dev)
    assert "LR4S000099" in broker._grace_timers
    broker._cancel_grace_timer("LR4S000099")
    assert "LR4S000099" not in broker._grace_timers
    await asyncio.sleep(0.05)
    assert events == []


def _build_client_ssl_ctx(
    ca_pem: str, client_cert_pem: str, client_key_pem: str
) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.load_verify_locations(cadata=ca_pem)
    with tempfile.TemporaryDirectory(prefix="poobots-test-client-") as tmp:
        cert_file = Path(tmp) / "client.crt"
        key_file = Path(tmp) / "client.key"
        cert_file.write_text(client_cert_pem, encoding="ascii")
        key_file.write_text(client_key_pem, encoding="ascii")
        ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    return ctx


@pytest.mark.asyncio
async def test_mtls_mqtt_broker_e2e_lifecycle() -> None:
    """Real loopback TLS 1.2+ mTLS broker test: auth, sync, state, and OTA job."""
    serial = "LR4S000001"
    fullchain_pem, server_key_pem, server_ca_pem = generate_test_amazon_chain(
        "broker.example.com"
    )
    cert_store = PoobotsCertStore(InMemoryHAStore())
    await cert_store.async_load()
    await cert_store.async_install_manual_cert(
        "broker.example.com", fullchain_pem, server_key_pem
    )
    client_cert_pem, client_key_pem = cert_store.mint_robot_credentials(serial)

    broker = PoobotsMqttBroker(cert_store, bind_host="127.0.0.1", port=0)
    state_events: list[PoobotsDevice] = []
    state_updated = asyncio.Event()

    def _on_state(dev: PoobotsDevice) -> None:
        state_events.append(dev)
        if dev.state.esp_version == "1.4.4" and dev.state.waste_drawer_level == 42:
            state_updated.set()

    unsub_listener = broker.register_listener(_on_state)

    job_events: list[tuple[str, str, dict[str, Any]]] = []
    job_received = asyncio.Event()

    def _on_job(j_serial: str, job_id: str, record: dict[str, Any]) -> None:
        job_events.append((j_serial, job_id, record))
        job_received.set()

    unsub_job = broker.add_job_listener(_on_job)

    await broker.async_start()
    try:
        assert broker.is_running
        assert broker.port > 0

        # 1. Untrusted self-signed client certificate MUST be rejected during mTLS handshake
        bad_cert_pem, bad_key_pem = generate_self_signed_rsa_cert("LR4S999999")
        bad_ctx = _build_client_ssl_ctx(server_ca_pem, bad_cert_pem, bad_key_pem)
        with pytest.raises((ssl.SSLError, ConnectionResetError, OSError)):
            r_bad, w_bad = await asyncio.open_connection(
                "127.0.0.1", broker.port, ssl=bad_ctx
            )
            try:
                # Some OpenSSL versions report TLS 1.3 cert alert on first read/write
                w_bad.write(build_mqtt_connect("LR4S999999"))
                await w_bad.drain()
                data = await asyncio.wait_for(r_bad.read(16), timeout=2.0)
                if data == b"":
                    raise ConnectionResetError("Server closed untrusted TLS connection")
            finally:
                w_bad.close()

        # 2. Trusted minted LR4S000001 client connects cleanly over TLS 1.2+ mTLS
        good_ctx = _build_client_ssl_ctx(server_ca_pem, client_cert_pem, client_key_pem)
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", broker.port, ssl=good_ctx
        )
        try:
            writer.write(build_mqtt_connect(serial))
            await writer.drain()
            pkt = await read_mqtt_packet(reader, timeout_s=5.0)
            assert pkt is not None and pkt[0] == MQTT_CONNACK
            assert pkt[2][1] == 0

            # 3. Subscribe to command topic -> SUBACK + automatic [0x02A00000, 0x02AE0000] sync
            cmd_topic = LR4_CMD_TOPIC_FMT.format(serial=serial)
            writer.write(build_mqtt_subscribe(1, [(cmd_topic, 1)]))
            await writer.drain()

            suback = await read_mqtt_packet(reader, timeout_s=5.0)
            assert suback is not None and suback[0] == MQTT_SUBACK

            sync_pkt = await read_mqtt_packet(reader, timeout_s=5.0)
            assert sync_pkt is not None and sync_pkt[0] == MQTT_PUBLISH
            sync_topic, _, _, sync_payload = parse_mqtt_publish(sync_pkt[1], sync_pkt[2])
            assert sync_topic == cmd_topic
            sync_doc = json.loads(sync_payload.decode("utf-8"))
            assert sync_doc == {
                "serial": serial,
                "data": list(REFRESH_COMMANDS),
            }

            # 4. Publish /state telemetry -> updates RobotState & triggers register_listener
            state_topic = LR4_STATE_TOPIC_FMT.format(serial=serial)
            telemetry = json.dumps(
                {
                    "serial": serial,
                    "espFirmware": "1.4.4",
                    "picFirmware": "1.1.2",
                    "robotStatus": "Ready",
                    "DFILevelPercent": 42,
                    "wifiRssi": -55,
                }
            ).encode("utf-8")
            writer.write(build_mqtt_publish(state_topic, telemetry, qos=1, packet_id=2))
            await writer.drain()
            # Consume PUBACK
            await read_mqtt_packet(reader, timeout_s=5.0)

            await asyncio.wait_for(state_updated.wait(), timeout=5.0)
            dev = broker.devices[serial]
            assert dev.connected is True
            assert dev.state.esp_version == "1.4.4"
            assert dev.state.waste_drawer_level == 42
            assert dev.state.status == "ready"
            assert len(state_events) >= 1

            # 5. Publish AWS IoT Job OTA -> verify both notify-next & $next/get/accepted delivered
            job_id = "poobots-ota-test-1"
            fw_url = "https://broker.example.com:8443/ota/0123456789abcdef0123456789abcdef/firmware.bin"
            await broker.async_publish_ota_job(serial, job_id, fw_url)

            ota_pkt_1 = await read_mqtt_packet(reader, timeout_s=5.0)
            ota_pkt_2 = await read_mqtt_packet(reader, timeout_s=5.0)
            assert ota_pkt_1 is not None and ota_pkt_1[0] == MQTT_PUBLISH
            assert ota_pkt_2 is not None and ota_pkt_2[0] == MQTT_PUBLISH

            t1, _, _, p1 = parse_mqtt_publish(ota_pkt_1[1], ota_pkt_1[2])
            t2, _, _, p2 = parse_mqtt_publish(ota_pkt_2[1], ota_pkt_2[2])
            assert t1 == AWS_JOBS_NOTIFY_NEXT_FMT.format(serial=serial)
            assert t2 == AWS_JOBS_GET_ACCEPTED_FMT.format(serial=serial)
            assert json.loads(p1)["execution"]["jobId"] == job_id
            assert json.loads(p1)["execution"]["jobDocument"]["firmware"] == fw_url
            assert json.loads(p2)["execution"]["jobDocument"]["firmware"] == fw_url

            # 6. Robot publishes job status update -> job listener fires & broker sends /update/accepted
            update_topic = f"$aws/things/{serial}/jobs/{job_id}/update"
            update_payload = json.dumps(
                {"status": "IN_PROGRESS", "statusDetails": {"progress": "50"}}
            ).encode("utf-8")
            writer.write(build_mqtt_publish(update_topic, update_payload, qos=0))
            await writer.drain()

            ack_pkt = await read_mqtt_packet(reader, timeout_s=5.0)
            assert ack_pkt is not None and ack_pkt[0] == MQTT_PUBLISH
            ack_topic, _, _, _ = parse_mqtt_publish(ack_pkt[1], ack_pkt[2])
            assert ack_topic == f"$aws/things/{serial}/jobs/{job_id}/update/accepted"

            await asyncio.wait_for(job_received.wait(), timeout=5.0)
            assert len(job_events) == 1
            j_serial, j_id, j_rec = job_events[0]
            assert j_serial == serial
            assert j_id == job_id
            assert j_rec["status"] == "IN_PROGRESS"

            writer.write(build_mqtt_disconnect())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        unsub_listener()
        unsub_job()
        await broker.async_stop()


class Robot:
    """A raw MQTT client with its own minted certificate."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer

    async def send(self, packet: bytes) -> None:
        self.writer.write(packet)
        await self.writer.drain()

    async def read(self) -> tuple[int, int, bytes] | None:
        return await read_mqtt_packet(self.reader, timeout_s=5.0)

    async def closed(self) -> bool:
        try:
            while await self.read() is not None:
                pass
        except (OSError, asyncio.IncompleteReadError):
            pass
        return True


class Bench:
    def __init__(self, broker: PoobotsMqttBroker, store: PoobotsCertStore, ca_pem: str) -> None:
        self.broker = broker
        self.store = store
        self.ca_pem = ca_pem
        self.writers: list[asyncio.StreamWriter] = []

    async def open(self, serial: str = "LR4S000001", *, connect: bool = True) -> Robot:
        cert, key = self.store.mint_robot_credentials(serial)
        context = _build_client_ssl_ctx(self.ca_pem, cert, key)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.broker.port, ssl=context)
        self.writers.append(writer)
        robot = Robot(reader, writer)
        if connect:
            await robot.send(build_mqtt_connect(serial))
            packet = await robot.read()
            assert packet is not None and packet[0] == MQTT_CONNACK and packet[2][1] == 0
        return robot


@pytest.fixture
async def bench() -> AsyncIterator[Bench]:
    fullchain, key, ca_pem = generate_test_amazon_chain("broker.example.com")
    store = PoobotsCertStore(InMemoryHAStore())
    await store.async_load()
    await store.async_install_manual_cert("broker.example.com", fullchain, key)
    broker = PoobotsMqttBroker(store, bind_host="127.0.0.1", port=0)
    await broker.async_start()
    result = Bench(broker, store, ca_pem)
    yield result
    for writer in result.writers:
        writer.close()
    await broker.async_stop()


async def eventually(predicate: Any) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_a_robot_cannot_subscribe_to_others_or_everything(bench: Bench) -> None:
    robot = await bench.open()
    await robot.send(
        build_mqtt_subscribe(1, [("#", 0), ("prod/LR4/LR4C000002/command", 1), ("prod/#", 1)])
    )
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_SUBACK
    assert packet[2][2:] == bytes([0x80, 0x80, 0x80])
    assert not bench.broker.devices["LR4S000001"].subscriptions


async def test_subscriptions_are_capped_and_can_be_dropped(bench: Bench) -> None:
    robot = await bench.open()
    topics = [(f"prod/LR4/LR4S000001/t{n}", 0) for n in range(33)]
    await robot.send(build_mqtt_subscribe(1, topics))
    packet = await robot.read()
    assert packet is not None
    assert packet[2][2:].count(0x80) == 1
    await robot.send(build_mqtt_unsubscribe(2, [topics[0][0]]))
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_UNSUBACK
    assert len(bench.broker.devices["LR4S000001"].subscriptions) == 31


async def test_identity_is_the_certificate_not_the_client_id(bench: Bench) -> None:
    robot = await bench.open("LR4S000001", connect=False)
    await robot.send(build_mqtt_connect("LR4C000002"))
    await robot.read()
    assert list(bench.broker.devices) == ["LR4S000001"]
    # A job update naming another robot is ignored.
    await robot.send(
        build_mqtt_publish("$aws/things/LR4C000002/jobs/x/update", b'{"status":"FAILED"}')
    )
    await robot.send(build_mqtt_pingreq())
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PINGRESP
    assert bench.broker.devices["LR4S000001"].last_job_status is None


async def test_first_packet_must_be_connect(bench: Bench) -> None:
    robot = await bench.open(connect=False)
    await robot.send(build_mqtt_pingreq())
    assert await robot.closed()
    assert not bench.broker.devices


async def test_oversized_and_malformed_packets_end_only_that_session(bench: Bench) -> None:
    other = await bench.open("LR4C000002")
    for junk in (b"\x30\xff\xff\xff\x7f", b"\x30\xff\xff\xff\xff\x01", b"\x82\x01\x00"):
        robot = await bench.open()
        await robot.send(junk)
        assert await robot.closed()
    await other.send(build_mqtt_pingreq())
    packet = await other.read()
    assert packet is not None and packet[0] == MQTT_PINGRESP


async def test_hostile_payloads_leave_the_session_up(bench: Bench) -> None:
    robot = await bench.open()
    topic = LR4_STATE_TOPIC_FMT.format(serial="LR4S000001")
    for payload in (b"\xff\xfe", b"[" * 30000, b"[1]", b'{"wifiRssi": Infinity}'):
        await robot.send(build_mqtt_publish(topic, payload))
    await robot.send(build_mqtt_publish("prod/LR4/LR4C000002/state", b'{"wifiRssi": -1}'))
    await robot.send(build_mqtt_pingreq())
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PINGRESP
    assert bench.broker.devices["LR4S000001"].state.rssi is None


async def test_qos_handshakes_are_answered(bench: Bench) -> None:
    robot = await bench.open()
    topic = LR4_STATE_TOPIC_FMT.format(serial="LR4S000001")
    await robot.send(build_mqtt_publish(topic, b"{}", qos=1, packet_id=5))
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PUBACK
    await robot.send(b"\x34" + bytes([len(topic) + 6]) + len(topic).to_bytes(2, "big")
                     + topic.encode() + b"\x00\x06{}")
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PUBREC
    await robot.send(b"\x62\x02\x00\x06")
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PUBCOMP


async def test_reconnect_takes_over_and_the_old_socket_is_dropped(bench: Bench) -> None:
    old = await bench.open()
    old_session = bench.broker.devices["LR4S000001"].session
    new = await bench.open()
    dev = bench.broker.devices["LR4S000001"]
    assert dev.session is not old_session
    assert await old.closed()
    assert dev.connected
    await new.send(build_mqtt_pingreq())
    packet = await new.read()
    assert packet is not None and packet[0] == MQTT_PINGRESP


async def test_sessions_are_capped(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ms, "_MAX_SESSIONS", 1)
    await bench.open()
    with pytest.raises((OSError, asyncio.IncompleteReadError, AssertionError, ssl.SSLError)):
        await bench.open("LR4C000002")


async def test_a_stuck_robot_is_dropped_instead_of_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ms, "_WRITE_TIMEOUT_S", 0.01)

    class Stuck:
        aborted = False

        def is_closing(self) -> bool:
            return self.aborted

        def write(self, data: bytes) -> None:
            pass

        async def drain(self) -> None:
            await asyncio.sleep(10)

        @property
        def transport(self) -> Stuck:
            return self

        def abort(self) -> None:
            self.aborted = True

    session = ms._Session(Stuck())  # type: ignore[arg-type]
    with pytest.raises(ConnectionError):
        await session.send(b"x")
    with pytest.raises(ConnectionError):
        await session.send(b"x")


async def test_commands_are_checked_before_the_connection(bench: Bench) -> None:
    with pytest.raises(UnsafeOpcodeError):
        await bench.broker.async_send_commands("LR4S000001", ["0x02A30000"])
    with pytest.raises(ConnectionError):
        await bench.broker.async_send_commands("LR4S000001", ["0x02A00000"])
    bench.broker.seed_device("LR4S000001")
    with pytest.raises(ConnectionError):
        await bench.broker.async_send_commands("LR4S000001", ["0x02A00000"])


async def test_an_ended_or_withdrawn_job_is_not_offered_again(bench: Bench) -> None:
    robot = await bench.open()
    serial = "LR4S000001"
    url = "https://broker.example.com:8443/fw.bin"

    async def poll(topic: str) -> dict[str, Any]:
        await robot.send(build_mqtt_publish(topic, b""))
        while True:
            packet = await robot.read()
            assert packet is not None
            if packet[0] == MQTT_PUBLISH:
                name, _, _, payload = parse_mqtt_publish(packet[1], packet[2])
                if name.endswith("accepted"):
                    return json.loads(payload)

    async def published() -> None:
        await bench.broker.async_publish_ota_job(serial, "job-1", url)
        for _ in range(2):
            await robot.read()

    get = AWS_JOBS_GET_FMT.format(serial=serial)
    start = f"$aws/things/{serial}/jobs/start-next"
    await published()
    assert (await poll(get))["execution"]["jobId"] == "job-1"
    assert (await poll(start))["execution"]["jobDocument"] == {"firmware": url, "operation": "esp"}
    bench.broker.clear_ota_job(serial)
    assert await poll(get) == {}
    assert await poll(start) == {}
    await published()
    await robot.send(
        build_mqtt_publish(f"$aws/things/{serial}/jobs/job-1/update", b'{"status":"FAILED"}')
    )
    assert await poll(get) == {}


@pytest.mark.parametrize(
    ("serial", "job", "url"),
    [("", "j", "https://h/f"), ("LR4S000001", " ", "https://h/f"), ("LR4S000001", "j", "http://h/f")],
)
async def test_ota_jobs_are_validated(bench: Bench, serial: str, job: str, url: str) -> None:
    with pytest.raises(ValueError):
        await bench.broker.async_publish_ota_job(serial, job, url)


async def test_ota_job_needs_a_connected_robot(bench: Bench) -> None:
    with pytest.raises(ConnectionError):
        await bench.broker.async_publish_ota_job("LR4S000001", "j", "https://h/f")


async def test_tls_reload_keeps_sessions_and_accepts_new_ones(bench: Bench) -> None:
    robot = await bench.open()
    await bench.broker.async_reload_tls()
    await robot.send(build_mqtt_pingreq())
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PINGRESP
    await bench.open("LR4C000002")


async def test_stop_marks_robots_unreachable_and_leaves_no_task(bench: Bench) -> None:
    await bench.open()
    events: list[bool] = []
    bench.broker.register_listener(lambda dev: events.append(dev.reachable))
    await bench.broker.async_stop()
    assert events == [False]
    assert not bench.broker._tasks and not bench.broker._writers
    assert not bench.broker.is_running


async def test_one_broken_listener_does_not_end_the_session(bench: Bench) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError("listener bug")

    bench.broker.register_listener(broken)
    unsubscribe = bench.broker.add_job_listener(broken)
    robot = await bench.open()
    await robot.send(
        build_mqtt_publish("$aws/things/LR4S000001/jobs/j/update", b'{"status":"IN_PROGRESS"}')
    )
    packet = await robot.read()
    assert packet is not None and packet[0] == MQTT_PUBLISH
    unsubscribe()
    await robot.send(build_mqtt_disconnect())
    dev = bench.broker.devices["LR4S000001"]
    await eventually(lambda: not dev.connected)
    assert dev.reachable
    bench.broker.forget_device("LR4S000001")
    assert "LR4S000001" not in bench.broker.devices
    assert not bench.broker._grace_timers


async def test_serials_are_not_logged_in_full(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG", logger="custom_components.poobots")
    await bench.open()
    assert "LR4S000001" not in caplog.text


async def test_certificate_without_a_common_name_is_refused(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ms, "_extract_peer_cn", lambda _ssl: "")
    robot = await bench.open(connect=False)
    await robot.send(build_mqtt_connect("LR4S000001"))
    packet = await robot.read()
    assert packet is not None and packet[2][1] == 5
    assert not bench.broker.devices


async def test_common_name_is_read_only_from_a_verified_certificate() -> None:
    class Peer:
        def __init__(self, cert: Any) -> None:
            self.cert = cert

        def getpeercert(self) -> Any:
            return self.cert

    assert ms._extract_peer_cn(None) == ""
    assert ms._extract_peer_cn(Peer({})) == ""
    assert ms._extract_peer_cn(Peer({"subject": ("x", (("organizationName", "o"),))})) == ""
    assert ms._extract_peer_cn(Peer({"subject": ((("commonName", " a "),),)})) == "a"


async def test_an_idle_robot_is_dropped_and_listed_unreachable(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ms, "DEFAULT_CLIENT_IDLE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(ms, "RECONNECT_GRACE_S", 0.01)
    robot = await bench.open(connect=False)
    await robot.send(build_mqtt_connect("LR4S000001", keepalive=0))
    assert await robot.closed()
    dev = bench.broker.devices["LR4S000001"]
    await eventually(lambda: dev.unavailable_logged)
    assert not dev.reachable
    again = await bench.open()
    await again.send(build_mqtt_pingreq())
    assert await again.read() is not None
    assert not dev.unavailable_logged


async def test_an_unexpected_session_error_is_logged_and_contained(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    robot = await bench.open()
    monkeypatch.setattr(bench.broker, "_handle_packet", AsyncMock(side_effect=RuntimeError))
    await robot.send(build_mqtt_pingreq())
    assert await robot.closed()
    assert "Unexpected error" in caplog.text
    assert bench.broker.is_running


def test_topic_filters() -> None:
    assert ms._topic_matches_filter("a/#", "a/b/c")
    assert ms._topic_matches_filter("a/+/c", "a/b/c")
    assert not ms._topic_matches_filter("a/+/c", "a/b/d")
    assert not ms._topic_matches_filter("a/b/c", "a/b")


def test_stored_versions_fill_only_blank_fields() -> None:
    broker = PoobotsMqttBroker(PoobotsCertStore(InMemoryHAStore()), port=0)
    broker.seed_device("LR4S000001", esp_version="1.4.4")
    dev = broker.seed_device("LR4S000001", esp_version="0", mainboard_version="1.1.2")
    assert (dev.state.esp_version, dev.state.mainboard_version) == ("1.4.4", "1.1.2")
