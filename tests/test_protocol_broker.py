"""Tests for LR4 MQTT protocol safety guards, decoders, and live mTLS broker E2E."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import ssl
import tempfile
from typing import Any

import pytest

from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import (
    AWS_JOBS_GET_ACCEPTED_FMT,
    AWS_JOBS_NOTIFY_NEXT_FMT,
    LR4_CMD_TOPIC_FMT,
    LR4_STATE_TOPIC_FMT,
    MACRO_REQUEST_STATE,
    MACRO_REQUEST_VERSIONS,
    UNSAFE_WRITE_OPCODES,
)
from custom_components.poobots.mqtt_server import PoobotsDevice, PoobotsMqttBroker
from custom_components.poobots.protocol import (
    MQTT_CONNACK,
    MQTT_PUBLISH,
    MQTT_SUBACK,
    RobotState,
    UnsafeOpcodeError,
    apply_lr4_activity_payload,
    apply_lr4_state_payload,
    build_command_payload,
    build_mqtt_connect,
    build_mqtt_disconnect,
    build_mqtt_publish,
    build_mqtt_subscribe,
    build_register_read,
    build_register_write,
    parse_mqtt_publish,
    read_mqtt_packet,
)

from tests.conftest import (
    InMemoryHAStore,
    generate_self_signed_rsa_cert,
    generate_test_amazon_chain,
)


@pytest.mark.parametrize("opcode", sorted(UNSAFE_WRITE_OPCODES))
def test_unsafe_opcodes_blocked_in_write_and_command_payload(opcode: int) -> None:
    """Every unsafe opcode (0xA3, 0xA4, 0xAC, 0xAD) raises UnsafeOpcodeError."""
    assert UNSAFE_WRITE_OPCODES == frozenset({0xA3, 0xA4, 0xAC, 0xAD})

    with pytest.raises(UnsafeOpcodeError):
        build_register_write(opcode, 0x0001)

    cmd_hex = f"0x02{opcode:02X}0001"
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload("LR4S000001", [cmd_hex])

    # Lowercase variant must also be blocked
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload("LR4S000001", [cmd_hex.lower()])


@pytest.mark.parametrize(
    "bad_cmd",
    [
        "",
        "0x0201",
        "0x0201020100",
        "02010201",
        "0x03010201",  # unsupported op_type 0x03
        "0x00010201",  # unsupported op_type 0x00
        "0x02GGGG01",
        "not-a-command",
    ],
)
def test_malformed_hex_commands_rejected(bad_cmd: str) -> None:
    """Malformed hex commands and invalid types are rejected with UnsafeOpcodeError."""
    with pytest.raises(UnsafeOpcodeError):
        build_command_payload("LR4S000001", [bad_cmd])


def test_safe_commands_and_payload_builder() -> None:
    """Valid safe read/write commands serialize cleanly."""
    assert build_register_read(0x4E) == "0x014E0000"
    assert build_register_write(0x38, 1) == "0x02380001"
    raw = build_command_payload("LR4S000001", ["0x02010201", "0x02a00000"])
    parsed = json.loads(raw.decode("utf-8"))
    assert parsed == {
        "serial": "LR4S000001",
        "data": ["0x02010201", "0x02A00000"],
    }


def test_apply_lr4_state_and_activity_payload_decoders() -> None:
    """Decodes both named JSON fields and 0xRRVVVV register echoes accurately."""
    state = RobotState()
    apply_lr4_state_payload(
        state,
        {
            "serial": "LR4S000001",
            "espFirmware": "1.4.4",
            "picFirmware": "1.1.2",
            "tofFirmware": "1.0.5",
            "robotStatus": "Ready",
            "DFILevelPercent": 35,
            "litterLevel": 82,
            "catWeight": 11.4,
            "cycleCount": 247,
            "wifiRssi": -58,
            "isBonnetRemoved": False,
            "isCatDetected": False,
            "isDFIFull": False,
            "isMotorFault": "none",
            "isLaserDirty": False,
            "sleepModeActive": True,
            "isKeypadLockout": True,
            "nightLightMode": "MODE_AUTO",
            "nightLightLevel": 75,
            "panelBrightness": "medium",
            "cleanCycleWaitTimeMinutes": 7,
            "isHopperConnected": True,
            "isHopperEmpty": False,
            "hopperStatus": "ENABLED",
            "hopperLevel": 90,
        },
    )

    assert state.serial == "LR4S000001"
    assert state.esp_version == "1.4.4"
    assert state.mainboard_version == "1.1.2"
    assert state.tof_version == "1.0.5"
    assert state.status == "Ready"
    assert state.waste_drawer_level == 35
    assert state.litter_level == 82
    assert state.pet_weight == 11.4
    assert state.clean_cycles == 247
    assert state.rssi == -58
    assert state.bonnet_removed is False
    assert state.cat_detected is False
    assert state.drawer_full is False
    assert state.motor_fault is False
    assert state.laser_dirty is False
    assert state.sleep_mode is True
    assert state.control_lock is True
    assert state.night_light_mode == "auto"
    assert state.night_light_brightness == 75
    assert state.panel_brightness == 50
    assert state.wait_time == 7
    assert state.hopper_connected is True
    assert state.hopper_empty is False
    assert state.hopper_status == "ENABLED"
    assert state.hopper_level == 90

    # Incremental /activity with 0xRRVVVV register echoes
    apply_lr4_activity_payload(
        state,
        {
            "serial": "LR4S000001",
            "data": [
                "0x43003C",  # DFI level = 60%
                "0x380001",  # USB port power = 1
                "0x4E0004",  # cycle_phase = 4
                "0x4F0002",  # cycle_sub_status = 2
                "0x54012C",  # globe_motor_current raw = 300
                "0x550064",  # hopper_motor_current raw = 100
                "0x57007D",  # weight decilbs = 125 -> 12.5 lbs
            ],
        },
    )

    assert state.waste_drawer_level == 60
    assert state.pet_weight == 12.5
    assert state.raw_registers[0x43] == 0x003C
    assert state.raw_registers[0x38] == 0x0001
    assert state.raw_registers[0x4E] == 0x0004
    assert state.raw_registers[0x4F] == 0x0002
    assert state.raw_registers[0x54] == 0x012C
    assert state.raw_registers[0x55] == 0x0064
    assert state.raw_registers[0x57] == 0x007D


def test_hopper_enabled_decoding_json_and_register_echo() -> None:
    """state.hopper_enabled decodes from isHopperEnabled, hopperEnabled, hopperStatus, and 0x0C echo."""
    # 1. From hopperStatus ENABLED / DISABLED when explicit flag absent
    s1 = RobotState()
    apply_lr4_state_payload(s1, {"hopperStatus": "ENABLED"})
    assert s1.hopper_enabled is True
    apply_lr4_state_payload(s1, {"hopperStatus": "DISABLED"})
    assert s1.hopper_enabled is False

    # 2. Explicit isHopperEnabled / hopperEnabled takes precedence over hopperStatus
    s2 = RobotState()
    apply_lr4_state_payload(
        s2, {"isHopperEnabled": False, "hopperStatus": "ENABLED"}
    )
    assert s2.hopper_enabled is False
    apply_lr4_state_payload(s2, {"hopperEnabled": True})
    assert s2.hopper_enabled is True

    # 3. 0x0C register echo sets bool(val & 0x01)
    s3 = RobotState()
    apply_lr4_activity_payload(s3, {"data": ["0x0C0001"]})
    assert s3.hopper_enabled is True
    apply_lr4_activity_payload(s3, {"data": ["0x0C0103"]})
    assert s3.hopper_enabled is True
    apply_lr4_activity_payload(s3, {"data": ["0x0C0000"]})
    assert s3.hopper_enabled is False
    apply_lr4_activity_payload(s3, {"data": ["0x0C0002"]})
    assert s3.hopper_enabled is False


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

    broker.add_state_listener(_on_state)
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
                "data": [MACRO_REQUEST_STATE, MACRO_REQUEST_VERSIONS],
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
            assert dev.state.status == "Ready"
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
