"""BLE failure paths: link release, error codes, strict decoding and input checks."""

from __future__ import annotations

import asyncio
import logging
import sys
import types
from typing import Any

from bleak.exc import BleakError
import pytest

from custom_components.poobots import ble_provisioning as bp
from custom_components.poobots.ble_provisioning import (
    LR4BleProvisionError,
    field_message,
    field_varint,
    read_fields,
)
from custom_components.poobots.const import LR4_ADVERTISER_NAME, LR4_PROV_SERVICE_UUID
from tests.test_ble_provisioning import _FakeLR4GattClient

_REAL_CONNECT = bp._async_connect_ble

SSID = "ExampleWifi24"
PASSWORD = "TestPassword123"
SERIAL = "LR4S000001"
CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n"

# APPLY_CONFIG is msg 4 on mqtt-config.
_IS_APPLY = (bp.EP_MQTT, 4)


def _msg_type(payload: bytes) -> int:
    return int(read_fields(payload).get(1, [0])[0])


class ScriptedRobot(_FakeLR4GattClient):
    """Fake robot whose replies and link can be made to fail per request.

    ``script[(endpoint, msg_type)]`` holds reply bytes, an exception to raise,
    "drop" (link lost) or "hang" (no answer).
    """

    def __init__(self, script: dict[tuple[str, int], Any] | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.script = script or {}
        self.disconnect_calls = 0
        self.disconnect_delay = 0.0
        self._pending: Any = None

    async def write_gatt_char(self, char: Any, payload: bytes, response: bool = True) -> None:
        endpoint = self._char_to_name[char.uuid]
        self._pending = self.script.get((endpoint, _msg_type(payload)))
        if self._pending == "drop":
            self.is_connected = False
            raise BleakError("disconnected")
        if self._pending == "hang":
            await asyncio.sleep(3600)
        if isinstance(self._pending, BaseException):
            raise self._pending
        await super().write_gatt_char(char, payload, response)

    async def read_gatt_char(self, char: Any) -> bytes:
        if isinstance(self._pending, bytes):
            return self._pending
        return await super().read_gatt_char(char)

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        await asyncio.sleep(self.disconnect_delay)
        await super().disconnect()


@pytest.fixture(autouse=True)
def _fast_fake_link(monkeypatch: pytest.MonkeyPatch) -> None:
    async def connect(ble_device: Any) -> Any:
        return ble_device

    monkeypatch.setattr(bp, "_async_connect_ble", connect)
    monkeypatch.setattr(bp, "WIFI_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(bp, "WIFI_SETTLE_S", 0.0)
    monkeypatch.setattr(bp, "WIFI_LEASE_WAIT_S", 0.0)
    monkeypatch.setattr(bp, "SCAN_POLL_INTERVAL_S", 0.0)


async def provision(robot: Any, **kw: Any) -> bp.ProvisionResult:
    args: dict[str, Any] = {
        "serial": SERIAL,
        "wifi_ssid": SSID,
        "wifi_password": PASSWORD,
        "broker_host": "broker.example.com",
        "ca_cert_pem": CA_PEM,
        "wifi_timeout": 1.0,
    }
    args.update(kw)
    return await asyncio.wait_for(bp.async_provision_lr4(robot, **args), 5)


async def reason_of(robot: Any, **kw: Any) -> str:
    with pytest.raises(LR4BleProvisionError) as err:
        await provision(robot, **kw)
    return err.value.reason


def mqtt_writes(robot: ScriptedRobot) -> list[bytes]:
    return [p for ep, p in robot.writes if ep == bp.EP_MQTT]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ({(bp.EP_WHISKER, 1): "drop"}, bp.REASON_CONNECTION_LOST),
        ({(bp.EP_PROV_CONFIG, 2): BleakError("gatt 133")}, bp.REASON_CONNECTION_LOST),
        ({(bp.EP_PROV_CONFIG, 0): "drop"}, bp.REASON_CONNECTION_LOST),
        ({(bp.EP_MQTT, 0): "drop"}, bp.REASON_CONNECTION_LOST),
        ({_IS_APPLY: "drop"}, bp.REASON_APPLY_UNCONFIRMED),
        ({_IS_APPLY: EOFError()}, bp.REASON_APPLY_UNCONFIRMED),
        ({_IS_APPLY: b"\x10"}, bp.REASON_APPLY_UNCONFIRMED),
        ({_IS_APPLY: field_varint(2, 1)}, bp.REASON_APPLY_FAILED),
        # A truncated answer used to read as "status 0", i.e. success.
        ({(bp.EP_MQTT, 2): b"\x10"}, bp.REASON_APPLY_FAILED),
        ({(bp.EP_MQTT, 0): field_varint(2, 3)}, bp.REASON_CERT_WRITE_FAILED),
        (
            {(bp.EP_PROV_CONFIG, 2): field_message(13, field_varint(1, 1))},
            bp.REASON_WIFI_CONFIG_REJECTED,
        ),
        (
            {(bp.EP_PROV_CONFIG, 4): field_message(15, field_varint(1, 2))},
            bp.REASON_WIFI_CONFIG_REJECTED,
        ),
        ({(bp.EP_PROV_CONFIG, 2): b"\x6a\x05"}, bp.REASON_WIFI_CONFIG_REJECTED),
        (
            {(bp.EP_PROV_CONFIG, 0): field_message(11, field_varint(10, 7))},
            bp.REASON_WIFI_FAILED,
        ),
        (
            {(bp.EP_PROV_CONFIG, 0): field_message(11, field_varint(2, 3))},
            bp.REASON_WIFI_FAILED,
        ),
    ],
)
async def test_failures_have_a_reason_and_release_the_link(
    script: dict[tuple[str, int], Any], reason: str
) -> None:
    robot = ScriptedRobot(script)
    assert await reason_of(robot) == reason
    assert robot.disconnect_calls == 1
    if reason.startswith("wifi"):
        assert mqtt_writes(robot) == []


@pytest.mark.asyncio
async def test_silent_robot_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bp, "GATT_TIMEOUT_S", 0.05)
    robot = ScriptedRobot({(bp.EP_WHISKER, 1): "hang"})
    assert await reason_of(robot) == bp.REASON_CONNECTION_LOST
    assert robot.disconnect_calls == 1


@pytest.mark.asyncio
async def test_a_single_failed_status_read_does_not_abort_the_join() -> None:
    class Flaky(ScriptedRobot):
        failures = 1

        async def read_gatt_char(self, char: Any) -> bytes:
            if self.writes[-1][1] == bp.wifi_get_status() and self.failures:
                self.failures -= 1
                raise BleakError("busy")
            return await super().read_gatt_char(char)

    robot = Flaky()
    assert (await provision(robot)).success


@pytest.mark.asyncio
async def test_link_drop_after_commit_is_success() -> None:
    robot = ScriptedRobot({(bp.EP_WHISKER, 3): "drop"})
    assert (await provision(robot)).success
    assert robot.disconnect_calls == 1


@pytest.mark.asyncio
async def test_device_id_warning_does_not_abort(
    caplog: pytest.LogCaptureFixture,
) -> None:
    for reply in (field_varint(2, 1), b"\x10"):
        robot = ScriptedRobot({(bp.EP_WHISKER, 5): reply})
        assert (await provision(robot, reboot=False)).success
    assert caplog.text.count("DEVICE_ID_SET") == 2


@pytest.mark.asyncio
async def test_cancellation_releases_the_link() -> None:
    robot = ScriptedRobot({(bp.EP_WHISKER, 1): "hang"})
    robot.disconnect_delay = 0.05
    task = asyncio.create_task(provision(robot))
    await asyncio.sleep(0.02)
    task.cancel()
    await asyncio.sleep(0.01)
    task.cancel()  # a second cancel must not abandon the disconnect
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.1)
    assert robot.disconnected


@pytest.mark.asyncio
async def test_disconnect_errors_and_stale_links(monkeypatch: pytest.MonkeyPatch) -> None:
    # The backend frees its connection slot in disconnect(), even if already dropped.
    robot = ScriptedRobot()
    robot.is_connected = False
    await bp._async_disconnect_ble(robot)  # type: ignore[arg-type]
    assert robot.disconnect_calls == 1

    async def broken() -> None:
        raise BleakError("already gone")

    robot.disconnect = broken  # type: ignore[method-assign]
    assert (await provision(robot, reboot=False)).success

    monkeypatch.setattr(bp, "DISCONNECT_TIMEOUT_S", 0.01)
    stuck = ScriptedRobot()
    stuck.disconnect_delay = 60
    await asyncio.wait_for(bp._async_disconnect_ble(stuck), 1)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_wrong_device_and_missing_endpoints() -> None:
    robot = ScriptedRobot()
    robot.services[0].uuid = "0000180f-0000-1000-8000-00805f9b34fb"
    assert await reason_of(robot) == bp.REASON_MISSING_ENDPOINTS
    assert robot.writes == [] and robot.disconnect_calls == 1

    robot = ScriptedRobot()
    del robot.services[0].characteristics[3]  # mqtt-config
    robot.services[0].characteristics[0].descriptors = []  # whisker-config
    assert await reason_of(robot) == bp.REASON_MISSING_ENDPOINTS
    assert robot.writes == []


@pytest.mark.asyncio
async def test_unreadable_descriptors() -> None:
    class Unreadable(ScriptedRobot):
        drop = False

        async def read_gatt_descriptor(self, handle: int) -> bytes:
            if handle == 3:  # prov-scan, not needed to provision
                self.is_connected = not self.drop
                raise BleakError("read failed")
            return await super().read_gatt_descriptor(handle)

    assert (await provision(Unreadable(), reboot=False)).success

    robot = Unreadable()
    robot.drop = True
    assert await reason_of(robot) == bp.REASON_CONNECTION_LOST
    assert robot.disconnect_calls == 1


@pytest.mark.asyncio
async def test_ssid_is_sent_exactly_as_entered() -> None:
    robot = ScriptedRobot()
    await provision(robot, wifi_ssid=" Spaced Net ")
    assert bp.wifi_set_config(" Spaced Net ", PASSWORD) in [p for _, p in robot.writes]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"wifi_ssid": "   "},
        {"wifi_ssid": "é" * 17},
        {"wifi_password": "p" * 65},
        {"broker_host": " "},
        {"ca_cert_pem": "nope"},
        {"client_cert_pem": CA_PEM},
        {"client_cert_pem": "nope", "client_key_pem": "PRIVATE KEY"},
        {"client_cert_pem": CA_PEM, "client_key_pem": "nope"},
    ],
)
async def test_bad_input_is_refused_before_connecting(bad: dict[str, str]) -> None:
    robot = ScriptedRobot()
    assert await reason_of(robot, **bad) == bp.REASON_INVALID_INPUT
    assert robot.writes == [] and robot.disconnect_calls == 0


@pytest.mark.parametrize(
    "serial", ["", "LR3S000001", "LR4-0002-01-US", "LR4S1", "LR4ABCDEFG", "LR4S0000 1"]
)
def test_bad_serials(serial: str) -> None:
    with pytest.raises(LR4BleProvisionError) as err:
        bp.normalize_lr4_serial(serial)
    assert err.value.reason == bp.REASON_INVALID_SERIAL
    if serial:
        assert serial not in str(err.value)


@pytest.mark.asyncio
async def test_logs_carry_no_secrets(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    robot = ScriptedRobot(scan_networks=[("NeighbourNet", 1, -40, 3)])
    await bp.async_scan_robot_wifi(robot)  # type: ignore[arg-type]
    await provision(ScriptedRobot())
    for secret in (SSID, PASSWORD, "NeighbourNet"):
        assert secret not in caplog.text
        assert secret.encode().hex() not in caplog.text
    info = "\n".join(
        r.getMessage() for r in caplog.records if r.levelno >= logging.INFO
    )
    assert SERIAL not in info and "aa:bb:cc" not in info


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ({(bp.EP_PROV_SCAN, 0): field_varint(2, 4)}, bp.REASON_SCAN_FAILED),
        ({(bp.EP_PROV_SCAN, 0): b"\x10"}, bp.REASON_SCAN_FAILED),
        ({(bp.EP_PROV_SCAN, 2): b""}, bp.REASON_SCAN_FAILED),  # never finishes
        ({(bp.EP_PROV_SCAN, 4): "hang"}, bp.REASON_SCAN_FAILED),
        ({(bp.EP_PROV_SCAN, 4): "drop"}, bp.REASON_CONNECTION_LOST),
    ],
)
async def test_scan_failures(script: dict[tuple[str, int], Any], reason: str) -> None:
    robot = ScriptedRobot(script, scan_networks=[("Net", 1, -40, 3)])
    with pytest.raises(LR4BleProvisionError) as err:
        await asyncio.wait_for(bp.async_scan_robot_wifi(robot, timeout=0.1), 5)  # type: ignore[arg-type]
    assert err.value.reason == reason
    assert robot.disconnect_calls == 1


@pytest.mark.asyncio
async def test_scan_without_scan_endpoint() -> None:
    robot = ScriptedRobot()
    del robot.services[0].characteristics[2]
    with pytest.raises(LR4BleProvisionError) as err:
        await bp.async_scan_robot_wifi(robot)  # type: ignore[arg-type]
    assert err.value.reason == bp.REASON_MISSING_ENDPOINTS


@pytest.mark.asyncio
async def test_scan_ignores_an_absurd_result_count() -> None:
    finished = field_message(13, field_varint(1, 1) + field_varint(2, 10**9))
    robot = ScriptedRobot({(bp.EP_PROV_SCAN, 2): finished})
    assert await bp.async_scan_robot_wifi(robot) == []  # type: ignore[arg-type]
    assert len(robot.scan_pages_requested) == bp.MAX_SCAN_RESULTS / 4


@pytest.mark.asyncio
async def test_scan_keeps_the_strongest_of_each_network() -> None:
    nets = [("Net", 1, -70, 3), ("Net", 6, -40, 3), ("Net", 11, -60, 3)]
    robot = ScriptedRobot(scan_networks=nets)
    (found,) = await bp.async_scan_robot_wifi(robot)  # type: ignore[arg-type]
    assert (found.rssi, found.channel, found.bars) == (-40, 6, 4)


@pytest.mark.parametrize(
    "data",
    [
        b"\x10",  # field without value
        b"\x12\x05ab",  # length past the end
        b"\x15\x00",  # short fixed32
        b"\x00\x00",  # field number 0
        b"\x0b",  # group wire type
        b"\x08" + b"\xff" * 11,  # over-long varint
    ],
)
def test_malformed_protobuf_is_never_success(data: bytes) -> None:
    with pytest.raises(ValueError):
        bp.parse_status(data)
    assert bp.parse_wifi_status(data) is None
    assert bp.parse_wifi_scan_status(data) is None
    assert bp.parse_wifi_scan_results(data) == []
    assert bp.parse_device_mac(data) is None


def test_parsers_tolerate_unexpected_shapes() -> None:
    assert bp.read_fields(b"\x0d\x00\x00\x00\x00\x09" + bytes(8)) == {}
    with pytest.raises(ValueError):
        bp.parse_status(field_message(2, b"x"))
    assert bp.parse_wifi_status(field_message(11, b"")) is None
    unknown = field_message(11, field_varint(10, 9))
    status = bp.parse_wifi_status(unknown)
    assert status is not None and status.fail_reason is None
    bad_ssid = field_message(1, field_message(1, b"\xff") + field_varint(3, 1))
    nameless = field_message(1, field_varint(2, 1))
    empty = field_message(1, field_message(1, b""))
    page = field_message(15, bad_ssid + nameless + empty)
    assert bp.parse_wifi_scan_results(page) == []
    assert bp.parse_device_mac(field_message(11, field_message(1, b"text\0"))) == "text"
    assert bp.parse_device_mac(field_message(11, b"")) is None


@pytest.mark.asyncio
async def test_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    import bleak_retry_connector

    with pytest.raises(LR4BleProvisionError) as err:
        await _REAL_CONNECT(None)
    assert err.value.reason == bp.REASON_NOT_FOUND

    client = object()

    async def establish(*args: Any, **kwargs: Any) -> object:
        return client

    monkeypatch.setattr(bleak_retry_connector, "establish_connection", establish)
    device: Any = types.SimpleNamespace(name=None)
    assert await _REAL_CONNECT(device) is client

    async def refuse(*args: Any, **kwargs: Any) -> object:
        raise BleakError("no slot")

    monkeypatch.setattr(bleak_retry_connector, "establish_connection", refuse)
    with pytest.raises(LR4BleProvisionError) as err:
        await _REAL_CONNECT(device)
    assert err.value.reason == bp.REASON_CONNECT_FAILED


@pytest.mark.asyncio
async def test_discovery_picks_lr4_robots_strongest_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def info(address: str, rssi: int | None, name: str = "", uuids: tuple[str, ...] = ()) -> Any:
        return types.SimpleNamespace(
            address=address,
            rssi=rssi,
            name=name,
            service_uuids=list(uuids),
            advertisement=types.SimpleNamespace(local_name=None),
            device=None,
            source="proxy",
        )

    seen = [
        info("aa:00", -80, uuids=(LR4_PROV_SERVICE_UUID.upper(),)),
        info("aa:00", -50, name=LR4_ADVERTISER_NAME),
        info("aa:00", None, name=LR4_ADVERTISER_NAME),
        info("bb:00", None, name=LR4_ADVERTISER_NAME),
        info("cc:00", -30, name="Toothbrush"),
    ]
    module = types.ModuleType("homeassistant.components.bluetooth")
    module.async_discovered_service_info = lambda hass, connectable: seen  # type: ignore[attr-defined]
    import homeassistant.components

    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(homeassistant.components, "bluetooth", module, raising=False)

    found = await bp.async_discover_lr4(None)  # type: ignore[arg-type]
    assert [(d.address, d.rssi) for d in found] == [("AA:00", -50), ("BB:00", None)]

    monkeypatch.setitem(sys.modules, module.__name__, None)
    monkeypatch.delattr(homeassistant.components, "bluetooth")
    with pytest.raises(LR4BleProvisionError) as err:
        await bp.async_discover_lr4(None)  # type: ignore[arg-type]
    assert err.value.reason == bp.REASON_NOT_FOUND
