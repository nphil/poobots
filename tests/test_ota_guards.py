"""Allowlist, live preflight and ESP32 image guards of the wireless Stage 1 OTA.

Also home of the image and TLS builders shared by the other ``test_ota_*`` files.
"""

from __future__ import annotations

from functools import cache
import hashlib
import ssl
import struct
from typing import Any

import pytest

from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import (
    OTA_MAX_IMAGE_SIZE_BYTES,
    OTA_REQUIRED_FLASH_SIZE_BYTES,
)
from custom_components.poobots.mqtt_server import PoobotsDevice
from custom_components.poobots.ota_manager import (
    OtaSafetyAbortError,
    evaluate_device_preflight,
    evaluate_ota_preflight,
    validate_esp32_app_image,
    validate_firmware_image,
)
from tests.conftest import InMemoryHAStore, generate_test_amazon_chain

SERIAL = "LR4S000001"


def make_app_image(
    project: str = "litter-robot",
    *,
    payload: int = 4096,
    flash_code: int = 3,
    chip_id: int = 0,
    append_hash: bool = True,
) -> bytes:
    """A structurally complete ESP32 application image (header, segments, checksum, hash)."""
    descriptor = bytearray(256)
    descriptor[0:4] = b"\x32\x54\xcd\xab"
    descriptor[16 : 16 + 5] = b"1.4.4"
    descriptor[48 : 48 + len(project)] = project.encode()
    first = bytes(descriptor)
    second = bytes(range(256)) * (payload // 256) + bytes(payload % 256)
    header = bytearray(24)
    header[0:4] = bytes([0xE9, 2, 2, flash_code << 4])
    header[12:14] = chip_id.to_bytes(2, "little")
    header[23] = int(append_hash)
    image = bytearray(header)
    checksum = 0xEF
    for address, data in ((0x3F400020, first), (0x400D0020, second)):
        image += struct.pack("<II", address, len(data)) + data
        for byte in data:
            checksum ^= byte
    image += bytes((len(image) | 15) - len(image)) + bytes([checksum])
    if append_hash:
        image += hashlib.sha256(image).digest()
    return bytes(image)


PARTITIONS: tuple[tuple[int, int, int, int, str], ...] = (
    (1, 0x00, 0xD000, 0x2000, "otadata"),
    (1, 0x01, 0xF000, 0x1000, "phy_init"),
    (0, 0x10, 0x10000, 0x200000, "ota_0"),
    (0, 0x11, 0x210000, 0x200000, "ota_1"),
    (1, 0x02, 0x7E0000, 0x20000, "nvs"),
)


def make_partition_table(
    partitions: tuple[tuple[int, int, int, int, str], ...] = PARTITIONS,
    *,
    md5: bytes | None = None,
) -> bytes:
    """An ESP-IDF partition table sector with its MD5 entry."""
    entries = b"".join(
        b"\xaa\x50"
        + struct.pack("<BBII", kind, subtype, address, size)
        + label.encode().ljust(16, b"\0")
        + bytes(4)
        for kind, subtype, address, size, label in partitions
    )
    digest = md5 or hashlib.md5(entries, usedforsecurity=False).digest()
    table = entries + b"\xeb\xeb" + b"\xff" * 14 + digest
    return table + b"\xff" * (0xC00 - len(table))


def make_flash(
    *,
    stock: bytes | None = None,
    running: bytes | None = None,
    table: bytes | None = None,
) -> bytearray:
    """An 8 MiB dump of a robot with stock in ota_0 and Stage 1 running from ota_1."""
    flash = bytearray(b"\xff") * OTA_REQUIRED_FLASH_SIZE_BYTES
    flash[0x1000] = 0xE9
    table = table if table is not None else make_partition_table()
    flash[0x8000 : 0x8000 + len(table)] = table
    for offset, image in (
        (0x10000, stock if stock is not None else make_app_image()),
        (0x210000, running if running is not None else make_app_image("poobot-stage1")),
    ):
        flash[offset : offset + len(image)] = image
    return flash


@cache
def good_flash() -> bytes:
    """The default dump, built once."""
    return bytes(make_flash())


def stage1_info() -> dict[str, Any]:
    """What a healthy Stage 1 reports for :func:`good_flash`."""
    return {
        "app_version": "2026.12.2",
        "flash_size": OTA_REQUIRED_FLASH_SIZE_BYTES,
        "flash_physical_size": OTA_REQUIRED_FLASH_SIZE_BYTES,
        "running": {
            "label": "ota_1",
            "type": 0,
            "subtype": 17,
            "address": 0x210000,
            "size": 0x200000,
        },
        "next_ota": {
            "label": "ota_0",
            "type": 0,
            "subtype": 16,
            "address": 0x10000,
            "size": 0x200000,
        },
    }


def ready_device(serial: str = SERIAL) -> PoobotsDevice:
    """A connected, idle, supported robot that has reported every safety sensor."""
    device = PoobotsDevice(serial=serial)
    device.connected = True
    state = device.state
    state.esp_version = "1.4.4"
    state.mainboard_version = "1.1.2"
    state.status = "ready"
    state.cat_detected = False
    state.bonnet_removed = False
    state.fault_code_activity = 0
    return device


async def tls_contexts() -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """Server context for ``localhost`` and a client that trusts it."""
    fullchain_pem, key_pem, ca_pem = generate_test_amazon_chain("localhost")
    store = PoobotsCertStore(InMemoryHAStore())
    await store.async_load()
    await store.async_install_manual_cert("localhost", fullchain_pem, key_pem)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cadata=ca_pem)
    return store.build_ota_https_ssl_context(), client


def _abort_code(call: Any) -> str:
    with pytest.raises(OtaSafetyAbortError) as err:
        call()
    return err.value.code


# ---------------------------------------------------------------------------
# Allowlist and live preflight
# ---------------------------------------------------------------------------

_SAFE: dict[str, Any] = {
    "serial": SERIAL,
    "esp_version": "1.4.4",
    "mainboard_version": "1.1.2",
    "status": "ready",
    "cat_detected": False,
    "bonnet_removed": False,
    "fault": None,
    "connected": True,
}


def test_preflight_passes_safe_robot() -> None:
    result = evaluate_ota_preflight(**_SAFE)
    assert (result.allowed, result.blockers, result.warnings) == (True, [], [])


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"serial": "LR4C999999"}, "unsupported_hardware"),
        ({"serial": None}, "unsupported_hardware"),
        ({"esp_version": "1.4.5"}, "unsupported_esp_version"),
        ({"esp_version": None}, "unsupported_esp_version"),
        ({"status": "cleaning"}, "robot_not_ready"),
        ({"status": None}, "robot_not_ready"),
        ({"cat_detected": True}, "cat_detected"),
        ({"cat_detected": None}, "telemetry_unknown"),
        ({"bonnet_removed": True}, "bonnet_removed"),
        ({"bonnet_removed": None}, "telemetry_unknown"),
        ({"fault": "over_torque"}, "active_fault"),
        ({"fault": True}, "active_fault"),
        ({"connected": False}, "not_connected"),
    ],
)
def test_preflight_blocks_each_unsafe_condition(overrides: dict[str, Any], expected: str) -> None:
    result = evaluate_ota_preflight(**{**_SAFE, **overrides})
    assert not result.allowed
    assert [b["code"] for b in result.blockers] == [expected]


@pytest.mark.parametrize("fault", [False, "none", "OK", "0", "off", ""])
def test_preflight_ignores_inactive_fault_values(fault: str | bool) -> None:
    assert evaluate_ota_preflight(**{**_SAFE, "fault": fault}).allowed


def test_preflight_warns_without_mainboard_version() -> None:
    result = evaluate_ota_preflight(**{**_SAFE, "mainboard_version": None})
    assert result.allowed and len(result.warnings) == 1


def test_device_preflight_blocks_a_robot_that_never_reported_its_motor() -> None:
    """A missing fault reading must not count as "no fault"."""
    device = ready_device()
    device.state.fault_code_activity = None
    result = evaluate_device_preflight(SERIAL, device)
    assert [b["code"] for b in result.blockers] == ["telemetry_unknown"]


@pytest.mark.parametrize("sensor", ["cat_detected", "bonnet_removed"])
def test_device_preflight_blocks_unreported_sensors(sensor: str) -> None:
    device = ready_device()
    setattr(device.state, sensor, None)
    result = evaluate_device_preflight(SERIAL, device)
    assert [b["code"] for b in result.blockers] == ["telemetry_unknown"]


def test_device_preflight_blocks_a_missing_device_and_passes_a_ready_one() -> None:
    assert not evaluate_device_preflight(SERIAL, None).allowed
    assert evaluate_device_preflight(SERIAL, ready_device()).allowed


# ---------------------------------------------------------------------------
# Image validation
# ---------------------------------------------------------------------------


def test_validate_firmware_image_rejects_bad_input() -> None:
    good = make_app_image()
    digest = hashlib.sha256(good).hexdigest()
    assert validate_firmware_image(good, digest.upper()) == digest
    assert _abort_code(lambda: validate_firmware_image("text")) == "invalid_image_type"  # type: ignore[arg-type]
    assert _abort_code(lambda: validate_firmware_image(b"")) == "empty_image"
    assert _abort_code(lambda: validate_firmware_image(b"\0" * 64)) == "invalid_esp32_magic"
    oversized = b"\xe9" + bytes(OTA_MAX_IMAGE_SIZE_BYTES)
    assert _abort_code(lambda: validate_firmware_image(oversized)) == "image_too_large"
    assert _abort_code(lambda: validate_firmware_image(good, "0" * 64)) == "sha256_mismatch"


def test_app_image_is_parsed_even_with_flash_slack_behind_it() -> None:
    info = validate_esp32_app_image(make_app_image("litter-robot") + b"\xff" * 1000)
    assert (info.project_name, info.version, info.flash_size_code) == ("litter-robot", "1.4.4", 3)
    assert validate_esp32_app_image(make_app_image(append_hash=False)).project_name


def _patched(image: bytes, offset: int, value: int) -> bytes:
    changed = bytearray(image)
    changed[offset] = value
    return bytes(changed)


_IMAGE = make_app_image()
_PLAIN = make_app_image(append_hash=False)


@pytest.mark.parametrize(
    "damaged",
    [
        pytest.param(_IMAGE[:64], id="header-only"),
        pytest.param(_patched(_IMAGE, 0, 0), id="magic"),
        pytest.param(make_app_image(chip_id=9), id="other-chip"),
        pytest.param(_patched(_IMAGE, 1, 0), id="no-segments"),
        pytest.param(_patched(_IMAGE, 1, 17), id="too-many-segments"),
        pytest.param(_patched(_IMAGE, 1, 16), id="missing-segment-header"),
        pytest.param(_IMAGE[:2000], id="truncated-segment"),
        pytest.param(_PLAIN[:-1], id="truncated-checksum"),
        pytest.param(_patched(_IMAGE, 600, _IMAGE[600] ^ 1), id="bit-flip"),
        pytest.param(_IMAGE[:-1], id="truncated-hash"),
        pytest.param(_patched(_IMAGE, len(_IMAGE) - 1, _IMAGE[-1] ^ 1), id="wrong-hash"),
    ],
)
def test_app_image_rejects_damage(damaged: bytes) -> None:
    assert _abort_code(lambda: validate_esp32_app_image(damaged)) == "invalid_app_image"


def test_app_image_requires_an_application_descriptor() -> None:
    image = bytearray(make_app_image(append_hash=False))
    image[32] ^= 0x32  # break the descriptor magic and keep the checksum valid
    checksum_at = len(image) - 1
    image[checksum_at] ^= 0x32
    assert _abort_code(lambda: validate_esp32_app_image(image)) == "invalid_app_image"
