"""Tests for Litter-Robot 4 BLE Protocomm wire codec, Wi-Fi scan, and provisioning."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
from typing import Any

import pytest

from custom_components.poobots import ble_provisioning as bp
from custom_components.poobots.ble_provisioning import (
    CertificateType,
    EndpointType,
    LR4BleProvisionError,
    REASON_WIFI_AUTH_FAILED,
    USER_DESC_UUID,
    WifiConnectFailedReason,
    WifiStationState,
    async_provision_lr4,
    async_scan_robot_wifi,
    chunk_pem_writes,
    encode_varint,
    field_message,
    field_string,
    field_varint,
    mqtt_apply_config,
    mqtt_cert_write,
    mqtt_endpoint_write,
    parse_device_mac,
    parse_wifi_scan_results,
    parse_wifi_status,
    read_fields,
    whisker_device_id_request,
    whisker_device_id_set,
    whisker_reboot,
    wifi_apply_config,
    wifi_get_status,
    wifi_set_config,
)
from custom_components.poobots.const import LR4_PROV_SERVICE_UUID


# ---------------------------------------------------------------------------
# Proto3 Wire Round-Trip Tests
# ---------------------------------------------------------------------------


def test_proto3_whisker_device_id_set_roundtrip() -> None:
    """whisker_device_id_set encodes msg=5 and serial inside arm 14."""
    frame = whisker_device_id_set("LR4S000001")
    top = read_fields(frame)
    assert top[1] == [5]
    inner = read_fields(top[14][0])
    assert inner[1] == [b"LR4S000001"]


def test_proto3_wifi_set_config_roundtrip() -> None:
    """wifi_set_config encodes msg=2 with SSID & passphrase in arm 12."""
    frame = wifi_set_config("ExampleWifi24", "TestPassphrase123")
    top = read_fields(frame)
    assert top[1] == [2]
    inner = read_fields(top[12][0])
    assert inner[1] == [b"ExampleWifi24"]
    assert inner[2] == [b"TestPassphrase123"]


def test_proto3_mqtt_endpoint_and_cert_write_roundtrips() -> None:
    """mqtt_endpoint_write and mqtt_cert_write encode exact proto3 fields."""
    ep_frame = mqtt_endpoint_write(EndpointType.HOST, "broker.example.com")
    top = read_fields(ep_frame)
    assert top[1] == [2]
    inner = read_fields(top[12][0])
    assert inner[1] == [int(EndpointType.HOST)]
    assert inner[2] == [b"broker.example.com"]

    cert_frame = mqtt_cert_write(
        CertificateType.CERT_DEVICE_CERT,
        "-----BEGIN CERTIFICATE-----\n",
        total_size=512,
        offset=100,
        size=28,
    )
    c_top = read_fields(cert_frame)
    # msg=0 is proto3 default so field 1 is omitted
    assert 1 not in c_top
    c_inner = read_fields(c_top[10][0])
    assert c_inner[1] == [int(CertificateType.CERT_DEVICE_CERT)]
    assert c_inner[2] == [b"-----BEGIN CERTIFICATE-----\n"]
    assert c_inner[3] == [512]
    assert c_inner[4] == [100]
    assert c_inner[5] == [28]


def _make_wifi_status_connected(ip4: str) -> bytes:
    connected_state = field_string(1, ip4)
    resp = field_message(11, connected_state)
    return field_varint(1, 1) + field_message(11, resp)


def _make_wifi_status_failed(reason: WifiConnectFailedReason) -> bytes:
    # Note: AUTH_ERROR is 0, so include field 10 explicitly as varint 0 (non-omitted)
    # matching ESP-IDF proto3 oneof encoding
    fail_field = bytes([(10 << 3) | 0]) + encode_varint(int(reason))
    resp = field_varint(2, int(WifiStationState.CONNECTION_FAILED)) + fail_field
    return field_varint(1, 1) + field_message(11, resp)


def test_proto3_parse_wifi_status_all_states() -> None:
    """parse_wifi_status decodes CONNECTED with IP, AUTH_ERROR, and NETWORK_NOT_FOUND."""
    conn = parse_wifi_status(_make_wifi_status_connected("192.0.2.10"))
    assert conn is not None
    assert conn.state is WifiStationState.CONNECTED
    assert conn.ip4 == "192.0.2.10"
    assert conn.fail_reason is None

    auth_err = parse_wifi_status(_make_wifi_status_failed(WifiConnectFailedReason.AUTH_ERROR))
    assert auth_err is not None
    assert auth_err.state is WifiStationState.CONNECTION_FAILED
    assert auth_err.fail_reason is WifiConnectFailedReason.AUTH_ERROR

    not_found = parse_wifi_status(
        _make_wifi_status_failed(WifiConnectFailedReason.NETWORK_NOT_FOUND)
    )
    assert not_found is not None
    assert not_found.state is WifiStationState.CONNECTION_FAILED
    assert not_found.fail_reason is WifiConnectFailedReason.NETWORK_NOT_FOUND


def _make_scan_result_page(entries: list[tuple[str, int, int, int]]) -> bytes:
    body = bytearray()
    for ssid, channel, rssi, auth in entries:
        # Proto3 encodes negative int32/int64 as 64-bit two's complement varint
        unsigned_rssi = rssi & ((1 << 64) - 1)
        entry = (
            field_string(1, ssid)
            + field_varint(2, channel)
            + field_varint(3, unsigned_rssi)
            + field_varint(5, auth)
        )
        body.extend(field_message(1, entry))
    return field_varint(1, 5) + field_message(15, bytes(body))


def test_proto3_parse_wifi_scan_results_and_device_mac() -> None:
    """parse_wifi_scan_results handles negative RSSI; parse_device_mac formats 6 bytes."""
    page = _make_scan_result_page(
        [
            ("ExampleNet-24", 6, -54, 3),
            ("GuestOpen", 11, -78, 0),
        ]
    )
    nets = parse_wifi_scan_results(page)
    assert len(nets) == 2
    assert nets[0].ssid == "ExampleNet-24"
    assert nets[0].channel == 6
    assert nets[0].rssi == -54
    assert nets[0].secured is True
    assert nets[1].ssid == "GuestOpen"
    assert nets[1].rssi == -78
    assert nets[1].secured is False

    mac_bytes = bytes.fromhex("AABBCCDDEEFF")
    mac_resp = field_varint(1, 2) + field_message(11, field_message(1, mac_bytes))
    assert parse_device_mac(mac_resp) == "aa:bb:cc:dd:ee:ff"


def test_chunk_pem_writes_strict_100_byte_monotonic_chunks() -> None:
    """chunk_pem_writes chunks PEM strictly at 100 bytes with exact offsets & sizes."""
    pem = "-----BEGIN CERTIFICATE-----\n" + ("A" * 245) + "\n-----END CERTIFICATE-----\n"
    chunks = chunk_pem_writes(CertificateType.CERT_AWS_ROOT_CERT, pem)

    expected_total = len(pem.encode("utf-8"))
    assert len(chunks) == (expected_total + 99) // 100

    running_offset = 0
    reassembled = []
    for idx, ch in enumerate(chunks):
        assert ch.cert_type is CertificateType.CERT_AWS_ROOT_CERT
        assert ch.total_size == expected_total
        assert ch.offset == running_offset
        if idx < len(chunks) - 1:
            assert ch.size == 100
        else:
            assert 1 <= ch.size <= 100
        assert len(ch.chunk.encode("utf-8")) == ch.size

        # Verify wire payload matches metadata
        inner = read_fields(read_fields(ch.payload)[10][0])
        assert inner[3] == [expected_total]
        if ch.offset > 0:
            assert inner[4] == [ch.offset]
        assert inner[5] == [ch.size]

        running_offset += ch.size
        reassembled.append(ch.chunk)

    assert running_offset == expected_total
    assert "".join(reassembled) == pem


# ---------------------------------------------------------------------------
# Mock BleakClient GATT Server for Scan & Provisioning E2E
# ---------------------------------------------------------------------------


@dataclass
class _FakeDescriptor:
    uuid: str
    handle: int


@dataclass
class _FakeChar:
    uuid: str
    descriptors: list[_FakeDescriptor]


@dataclass
class _FakeService:
    uuid: str
    characteristics: list[_FakeChar]


class _FakeLR4GattClient:
    """In-memory BleakClient double implementing LR4 Protocomm GATT endpoints."""

    def __init__(
        self,
        *,
        scan_networks: list[tuple[str, int, int, int]] | None = None,
        wifi_status_reply: bytes | None = None,
    ) -> None:
        self.is_connected = True
        self.disconnected = False
        self.scan_networks = scan_networks or []
        self.wifi_status_reply = wifi_status_reply or _make_wifi_status_connected("192.0.2.10")

        endpoint_names = [
            bp.EP_WHISKER,
            bp.EP_PROV_CONFIG,
            bp.EP_PROV_SCAN,
            bp.EP_MQTT,
        ]
        self._handle_to_name: dict[int, str] = {}
        self._char_to_name: dict[str, str] = {}
        chars: list[_FakeChar] = []
        for idx, ep in enumerate(endpoint_names, 1):
            cuuid = f"0000ff0{idx}-0000-1000-8000-00805f9b34fb"
            desc = _FakeDescriptor(uuid=USER_DESC_UUID, handle=idx)
            self._handle_to_name[idx] = ep
            self._char_to_name[cuuid] = ep
            chars.append(_FakeChar(uuid=cuuid, descriptors=[desc]))

        self.services = [_FakeService(uuid=LR4_PROV_SERVICE_UUID, characteristics=chars)]
        self.writes: list[tuple[str, bytes]] = []
        self.scan_pages_requested: list[tuple[int, int]] = []
        self._last_response: dict[str, bytes] = {}

    async def read_gatt_descriptor(self, handle: int) -> bytes:
        return self._handle_to_name[handle].encode("utf-8")

    async def write_gatt_char(self, char: _FakeChar, payload: bytes, response: bool = True) -> None:
        ep = self._char_to_name[char.uuid]
        self.writes.append((ep, bytes(payload)))

        if ep == bp.EP_PROV_SCAN:
            top = read_fields(payload)
            msg_type = top.get(1, [0])[0]
            if msg_type == 0:  # CmdScanStart
                self._last_response[ep] = field_varint(1, 1)
            elif msg_type == 2:  # CmdScanStatus
                inner = field_varint(1, 1) + field_varint(2, len(self.scan_networks))
                self._last_response[ep] = field_varint(1, 3) + field_message(13, inner)
            elif msg_type == 4:  # CmdScanResult
                req = read_fields(top[14][0])
                start = int(req.get(1, [0])[0])
                count = int(req.get(2, [0])[0])
                self.scan_pages_requested.append((start, count))
                slice_nets = self.scan_networks[start : start + count]
                self._last_response[ep] = _make_scan_result_page(slice_nets)
        elif ep == bp.EP_WHISKER:
            top = read_fields(payload)
            msg_type = top.get(1, [0])[0]
            if msg_type == 1:  # DEVICE_ID_REQUEST -> 6-byte MAC
                mac_raw = bytes.fromhex("AABBCCDDEEFF")
                self._last_response[ep] = field_varint(1, 2) + field_message(
                    11, field_message(1, mac_raw)
                )
            else:
                self._last_response[ep] = b""  # status 0 OK
        elif ep == bp.EP_PROV_CONFIG:
            top = read_fields(payload)
            msg_type = top.get(1, [0])[0]
            if msg_type == 0 and 10 in top:  # CmdGetStatus
                self._last_response[ep] = self.wifi_status_reply
            else:
                self._last_response[ep] = b""
        elif ep == bp.EP_MQTT:
            self._last_response[ep] = b""  # status 0 OK

    async def read_gatt_char(self, char: _FakeChar) -> bytes:
        ep = self._char_to_name[char.uuid]
        return self._last_response.get(ep, b"")

    async def disconnect(self) -> None:
        self.is_connected = False
        self.disconnected = True


@pytest.fixture(autouse=True)
def _connect_to_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests pass a fake GATT client where a BLEDevice would go."""

    async def connect(ble_device: _FakeLR4GattClient) -> _FakeLR4GattClient:
        return ble_device

    monkeypatch.setattr(bp, "_async_connect_ble", connect)


@pytest.mark.asyncio
async def test_async_scan_robot_wifi_page_clamping_10_networks() -> None:
    """10 visible APs are read in strictly clamped pages of 4, 4, 2."""
    nets = [(f"TestNet-{i:02d}", 1 + (i % 11), -50 - i, 3) for i in range(10)]
    fake_client = _FakeLR4GattClient(scan_networks=nets)

    results = await async_scan_robot_wifi(fake_client, timeout=5.0)
    assert fake_client.scan_pages_requested == [(0, 4), (4, 4), (8, 2)]
    assert len(results) == 10
    assert results[0].ssid == "TestNet-00"
    assert results[-1].ssid == "TestNet-09"
    assert fake_client.disconnected is True


@pytest.mark.asyncio
async def test_async_provision_lr4_exact_8_step_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """async_provision_lr4 executes the exact 8-step onboarding sequence."""
    monkeypatch.setattr(bp, "WIFI_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(bp, "WIFI_SETTLE_S", 0.0)
    monkeypatch.setattr(
        bp,
        "_LAN_NETWORKS",
        (ipaddress.IPv4Network("192.0.2.0/24"),),
    )

    fake_client = _FakeLR4GattClient(
        wifi_status_reply=_make_wifi_status_connected("192.0.2.10")
    )
    ca_pem = "-----BEGIN CERTIFICATE-----\n" + ("C" * 180) + "\n-----END CERTIFICATE-----\n"
    dev_cert_pem = "-----BEGIN CERTIFICATE-----\n" + ("D" * 160) + "\n-----END CERTIFICATE-----\n"
    dev_key_pem = "-----BEGIN RSA PRIVATE KEY-----\n" + ("K" * 170) + "\n-----END RSA PRIVATE KEY-----\n"

    progress: list[str] = []
    res = await async_provision_lr4(
        fake_client,
        serial="LR4S000001",
        wifi_ssid="ExampleWifi24",
        wifi_password="TestPassword123",
        broker_host="broker.example.com",
        ca_cert_pem=ca_pem,
        client_cert_pem=dev_cert_pem,
        client_key_pem=dev_key_pem,
        progress_cb=progress.append,
        wifi_timeout=5.0,
    )

    assert res.success is True
    assert res.serial == "LR4S000001"
    assert res.device_mac == "aa:bb:cc:dd:ee:ff"
    assert res.wifi_ip == "192.0.2.10"
    assert fake_client.disconnected is True

    # Classify each BLE write to verify strict 8-step ordering
    ops: list[str] = []
    for ep, payload in fake_client.writes:
        if ep == bp.EP_WHISKER and payload == whisker_device_id_request():
            ops.append("MAC_READ")
        elif ep == bp.EP_WHISKER and payload == whisker_device_id_set("LR4S000001"):
            ops.append("DEVICE_ID_SET")
        elif ep == bp.EP_PROV_CONFIG and payload == wifi_set_config(
            "ExampleWifi24", "TestPassword123"
        ):
            ops.append("WIFI_SET")
        elif ep == bp.EP_PROV_CONFIG and payload == wifi_apply_config():
            ops.append("WIFI_APPLY")
        elif ep == bp.EP_PROV_CONFIG and payload == wifi_get_status():
            ops.append("WIFI_STATUS")
        elif ep == bp.EP_MQTT and payload == mqtt_apply_config():
            ops.append("MQTT_APPLY")
        elif ep == bp.EP_MQTT:
            top = read_fields(payload)
            if top.get(1) == [2]:
                ep_type = EndpointType(read_fields(top[12][0])[1][0])
                ops.append(f"MQTT_EP_{ep_type.name}")
            elif 10 in top:
                cert_type = CertificateType(read_fields(top[10][0])[1][0])
                ops.append(f"CERT_{cert_type.name}")
        elif ep == bp.EP_WHISKER and payload == whisker_reboot():
            ops.append("REBOOT")

    # Collapse consecutive identical cert chunks while preserving exact phase order
    collapsed: list[str] = []
    for op in ops:
        if not collapsed or collapsed[-1] != op:
            collapsed.append(op)

    assert collapsed == [
        "MAC_READ",
        "DEVICE_ID_SET",
        "WIFI_SET",
        "WIFI_APPLY",
        "WIFI_STATUS",
        "MQTT_EP_HOST",
        "MQTT_EP_CLOUD_ENDPOINT",
        "MQTT_EP_DEVICE_ENDPOINT",
        "CERT_CERT_AWS_ROOT_CERT",
        "CERT_CERT_DEVICE_CERT",
        "CERT_CERT_DEVICE_KEY",
        "MQTT_APPLY",
        "REBOOT",
    ]

    # Verify each PEM was written in multiple <=100B chunks
    assert ops.count("CERT_CERT_AWS_ROOT_CERT") == len(
        chunk_pem_writes(CertificateType.CERT_AWS_ROOT_CERT, ca_pem)
    )
    assert ops.count("CERT_CERT_DEVICE_CERT") == len(
        chunk_pem_writes(CertificateType.CERT_DEVICE_CERT, dev_cert_pem)
    )
    assert ops.count("CERT_CERT_DEVICE_KEY") == len(
        chunk_pem_writes(CertificateType.CERT_DEVICE_KEY, dev_key_pem)
    )


@pytest.mark.asyncio
async def test_async_provision_lr4_aborts_on_wifi_auth_failed_before_mqtt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Early abort on wifi_auth_failed leaves robot MQTT config completely untouched."""
    monkeypatch.setattr(bp, "WIFI_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(bp, "WIFI_SETTLE_S", 0.0)

    fake_client = _FakeLR4GattClient(
        wifi_status_reply=_make_wifi_status_failed(WifiConnectFailedReason.AUTH_ERROR)
    )
    ca_pem = "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n"

    with pytest.raises(LR4BleProvisionError) as exc_info:
        await async_provision_lr4(
            fake_client,
            serial="LR4S000001",
            wifi_ssid="ExampleWifi24",
            wifi_password="WrongPassword",
            broker_host="broker.example.com",
            ca_cert_pem=ca_pem,
            wifi_timeout=5.0,
        )

    assert exc_info.value.reason == REASON_WIFI_AUTH_FAILED
    assert "ExampleWifi24" not in str(exc_info.value)
    assert "ExampleWifi24" not in exc_info.value.message
    assert fake_client.disconnected is True
    # Zero writes to mqtt-config AND no reboot sent
    mqtt_writes = [w for w in fake_client.writes if w[0] == bp.EP_MQTT]
    reboot_writes = [
        w for w in fake_client.writes if w[0] == bp.EP_WHISKER and w[1] == whisker_reboot()
    ]
    assert mqtt_writes == []
    assert reboot_writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_reply", "expected_reason"),
    [
        (
            _make_wifi_status_failed(WifiConnectFailedReason.AUTH_ERROR),
            bp.REASON_WIFI_AUTH_FAILED,
        ),
        (
            _make_wifi_status_failed(WifiConnectFailedReason.NETWORK_NOT_FOUND),
            bp.REASON_WIFI_NOT_FOUND,
        ),
        (
            field_varint(1, 1)
            + field_message(11, field_varint(2, int(WifiStationState.CONNECTING))),
            bp.REASON_WIFI_TIMEOUT,
        ),
    ],
)
async def test_wifi_join_failures_never_leak_ssid(
    monkeypatch: pytest.MonkeyPatch,
    status_reply: bytes,
    expected_reason: str,
) -> None:
    """Failed Wi-Fi joins (auth, not found, timeout) never include the raw SSID."""
    monkeypatch.setattr(bp, "WIFI_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(bp, "WIFI_SETTLE_S", 0.0)

    secret_ssid = "SuperSecretHomeWiFi24"
    fake_client = _FakeLR4GattClient(wifi_status_reply=status_reply)
    ca_pem = "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n"

    with pytest.raises(LR4BleProvisionError) as exc_info:
        await async_provision_lr4(
            fake_client,
            serial="LR4S000001",
            wifi_ssid=secret_ssid,
            wifi_password="WrongPassword",
            broker_host="broker.example.com",
            ca_cert_pem=ca_pem,
            wifi_timeout=0.02,
        )

    assert exc_info.value.reason == expected_reason
    assert secret_ssid not in str(exc_info.value)
    assert secret_ssid not in exc_info.value.message
