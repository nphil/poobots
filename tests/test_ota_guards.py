"""Tests for all six anti-brick Option B wireless ESPHome OTA guards."""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import re
import ssl
import stat
from typing import Any

import aiohttp
from aiohttp import web
import pytest

from custom_components.poobots.certs import PoobotsCertStore
from custom_components.poobots.const import (
    ESP32_IMAGE_MAGIC,
    ESP32_PART_ENTRY_MAGIC,
    ESP32_PART_TABLE_OFFSET,
    OTA_MAX_IMAGE_SIZE_BYTES,
    OTA_MIN_SLOT_SIZE_BYTES,
    OTA_REQUIRED_FLASH_SIZE_BYTES,
)
from custom_components.poobots.ota_manager import (
    CheckpointStore,
    LocalOtaHttpsServer,
    OtaSafetyAbortError,
    RobotCheckpoint,
    _yaml_quote,
    async_backup_and_verify_stage1,
    audit_stage1_info,
    evaluate_ota_preflight,
    generate_stage2_yaml,
    validate_firmware_image,
    verify_backup_gate,
)

from tests.conftest import InMemoryHAStore, generate_test_amazon_chain


# ---------------------------------------------------------------------------
# Guards 1 & 2 — Hardware/Firmware Allowlist & Live Safety Preflight
# ---------------------------------------------------------------------------


def test_preflight_passes_safe_lr4s_144_ready() -> None:
    """Guard 1 & 2 pass when LR4S + ESP 1.4.4 + Ready + connected + clear interlocks."""
    res = evaluate_ota_preflight(
        serial="LR4S000001",
        esp_version="1.4.4",
        mainboard_version="1.1.2",
        status="ready",
        cat_detected=False,
        bonnet_removed=False,
        fault=None,
        connected=True,
    )
    assert res.allowed is True
    assert res.blockers == []
    assert res.warnings == []


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"serial": "LR4C999999"}, "unsupported_hardware"),
        ({"esp_version": "1.4.5"}, "unsupported_esp_version"),
        ({"esp_version": None}, "unsupported_esp_version"),
        ({"status": "cleaning"}, "robot_not_ready"),
        ({"cat_detected": True}, "cat_detected"),
        ({"bonnet_removed": True}, "bonnet_removed"),
        ({"fault": "over_torque"}, "active_fault"),
        ({"connected": False}, "not_connected"),
    ],
)
def test_preflight_blocks_every_unsafe_condition_individually(
    overrides: dict[str, Any], expected_code: str
) -> None:
    """Every single unsafe preflight condition individually blocks Stage 1 OTA."""
    params: dict[str, Any] = {
        "serial": "LR4S000001",
        "esp_version": "1.4.4",
        "mainboard_version": "1.1.2",
        "status": "ready",
        "cat_detected": False,
        "bonnet_removed": False,
        "fault": None,
        "connected": True,
    }
    params.update(overrides)
    res = evaluate_ota_preflight(**params)
    assert res.allowed is False
    codes = [b["code"] for b in res.blockers]
    assert codes == [expected_code]


# ---------------------------------------------------------------------------
# Guard 3 — ESP32 Firmware Image Validation
# ---------------------------------------------------------------------------


def test_validate_firmware_image_accepts_valid_and_rejects_bad() -> None:
    """Guard 3 validates 0xE9 magic, size limit, non-empty bytes, and SHA-256."""
    good_img = bytes([ESP32_IMAGE_MAGIC]) + b"\x02\x02\x20" + (b"\xAA" * 4092)
    expected_sha = hashlib.sha256(good_img).hexdigest()
    assert validate_firmware_image(good_img, expected_sha) == expected_sha

    with pytest.raises(OtaSafetyAbortError) as exc_empty:
        validate_firmware_image(b"")
    assert exc_empty.value.code == "empty_image"

    with pytest.raises(OtaSafetyAbortError) as exc_magic:
        validate_firmware_image(b"\x00" + b"\xFF" * 1024)
    assert exc_magic.value.code == "invalid_esp32_magic"

    oversized = bytes([ESP32_IMAGE_MAGIC]) + (b"\x00" * OTA_MAX_IMAGE_SIZE_BYTES)
    assert len(oversized) == OTA_MAX_IMAGE_SIZE_BYTES + 1
    with pytest.raises(OtaSafetyAbortError) as exc_size:
        validate_firmware_image(oversized)
    assert exc_size.value.code == "image_too_large"

    with pytest.raises(OtaSafetyAbortError) as exc_sha:
        validate_firmware_image(good_img, "0" * 64)
    assert exc_sha.value.code == "sha256_mismatch"


# ---------------------------------------------------------------------------
# Guard 4 — Real Local HTTPS OTA Server
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_local_ota_https_server_serves_image_and_signals_complete() -> None:
    """Guard 4 serves validated firmware over TLS at random 32-hex path and sets download_complete."""
    fw_bytes = bytes([ESP32_IMAGE_MAGIC]) + bytes(range(256)) * 32  # 8,193 B
    fw_sha = hashlib.sha256(fw_bytes).hexdigest()

    fullchain_pem, server_key_pem, ca_pem = generate_test_amazon_chain("localhost")
    cert_store = PoobotsCertStore(InMemoryHAStore())
    await cert_store.async_load()
    await cert_store.async_install_manual_cert("localhost", fullchain_pem, server_key_pem)
    server_ssl = cert_store.build_ota_https_ssl_context()

    client_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_ssl.minimum_version = ssl.TLSVersion.TLSv1_2
    client_ssl.load_verify_locations(cadata=ca_pem)

    async with LocalOtaHttpsServer(
        fw_bytes,
        server_ssl,
        expected_sha256=fw_sha,
        host="127.0.0.1",
        port=0,
        chunk_size=2048,
        chunk_delay_s=0.0,
    ) as srv:
        assert re.fullmatch(r"/ota/[0-9a-f]{32}/firmware\.bin", srv.path)
        assert not srv.download_complete.is_set()
        url = srv.url_for("localhost")

        connector = aiohttp.TCPConnector(ssl=client_ssl)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(url) as resp:
                assert resp.status == 200
                assert int(resp.headers["Content-Length"]) == len(fw_bytes)
                downloaded = await resp.read()

        assert downloaded == fw_bytes
        await asyncio.wait_for(srv.download_complete.wait(), timeout=2.0)
        assert srv.download_complete.is_set()
        assert srv.download_complete_event.is_set()
        assert srv.downloads_completed == 1
        assert srv.bytes_sent == len(fw_bytes)


# ---------------------------------------------------------------------------
# Guard 5 — Stage 1 Partition Audit, Auto-Revert & Double-Read 8 MiB Backup
# ---------------------------------------------------------------------------


def _make_valid_8mib_flash(*, include_pt_magic: bool = True, byte_override: tuple[int, int] | None = None) -> bytes:
    buf = bytearray(OTA_REQUIRED_FLASH_SIZE_BYTES)
    buf[0] = ESP32_IMAGE_MAGIC
    if include_pt_magic:
        buf[ESP32_PART_TABLE_OFFSET : ESP32_PART_TABLE_OFFSET + 2] = ESP32_PART_ENTRY_MAGIC
    if byte_override is not None:
        pos, val = byte_override
        buf[pos] = val
    return bytes(buf)


def _valid_stage1_info() -> dict[str, Any]:
    return {
        "flash_size": OTA_REQUIRED_FLASH_SIZE_BYTES,
        "flash_physical_size": OTA_REQUIRED_FLASH_SIZE_BYTES,
        "running": {"label": "ota_1", "address": 0x210000, "size": 0x200000},
        "next_ota": {"label": "ota_0", "address": 0x010000, "size": 0x200000},
        "app_version": "stage1-1.0.0",
    }


async def _start_mock_stage1_server(
    info_payload: dict[str, Any],
    flash_reads: list[bytes],
    boot_stock_calls: list[str],
) -> tuple[web.AppRunner, int]:
    read_idx = {"n": 0}

    async def handle_info(request: web.Request) -> web.Response:
        return web.json_response(info_payload)

    async def handle_boot_stock(request: web.Request) -> web.Response:
        boot_stock_calls.append(request.query.get("token", ""))
        return web.json_response({"reverted": True})

    async def handle_flash(request: web.Request) -> web.Response:
        idx = min(read_idx["n"], len(flash_reads) - 1)
        read_idx["n"] += 1
        return web.Response(body=flash_reads[idx], content_type="application/octet-stream")

    app = web.Application()
    app.router.add_get("/info", handle_info)
    app.router.add_post("/boot-stock", handle_boot_stock)
    app.router.add_get("/flash.bin", handle_flash)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host="127.0.0.1", port=0)
    await site.start()
    bound_port = int(site._server.sockets[0].getsockname()[1])
    return runner, bound_port


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bad_info", "expected_code"),
    [
        (
            {
                **_valid_stage1_info(),
                "flash_size": 4 * 1024 * 1024,
            },
            "unexpected_flash_size",
        ),
        (
            {
                **_valid_stage1_info(),
                "next_ota": {"label": "ota_0", "address": 0x010000, "size": OTA_MIN_SLOT_SIZE_BYTES - 0x1000},
            },
            "next_slot_too_small",
        ),
    ],
)
async def test_guard5_bad_info_auto_triggers_boot_stock_revert(
    tmp_path: Path,
    bad_info: dict[str, Any],
    expected_code: str,
) -> None:
    """Bad Stage 1 /info automatically calls POST /boot-stock?token=... and raises reverted_to_stock=True."""
    with pytest.raises(OtaSafetyAbortError) as audit_exc:
        audit_stage1_info(bad_info)
    assert audit_exc.value.code == expected_code

    boot_stock_calls: list[str] = []
    runner, port = await _start_mock_stage1_server(bad_info, [], boot_stock_calls)
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(OtaSafetyAbortError) as exc_info:
                await async_backup_and_verify_stage1(
                    session,
                    host="127.0.0.1",
                    port=port,
                    token="testtoken123",
                    backup_dir=tmp_path,
                    serial="LR4S000001",
                )
        assert exc_info.value.code == expected_code
        assert exc_info.value.reverted_to_stock is True
        assert boot_stock_calls == ["testtoken123"]
        assert list(tmp_path.iterdir()) == []
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_guard5_double_read_mismatch_aborts_and_leaves_no_backup(tmp_path: Path) -> None:
    """Double-read mismatch raises OtaSafetyAbortError and does NOT save corrupt backup."""
    dump1 = _make_valid_8mib_flash(include_pt_magic=True)
    dump2 = _make_valid_8mib_flash(include_pt_magic=True, byte_override=(0x12345, 0x77))

    boot_stock_calls: list[str] = []
    runner, port = await _start_mock_stage1_server(_valid_stage1_info(), [dump1, dump2], boot_stock_calls)
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(OtaSafetyAbortError) as exc_info:
                await async_backup_and_verify_stage1(
                    session,
                    host="127.0.0.1",
                    port=port,
                    token="testtoken123",
                    backup_dir=tmp_path,
                    serial="LR4S000001",
                )
        assert exc_info.value.code == "backup_hash_mismatch"
        assert list(tmp_path.iterdir()) == []
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_guard5_missing_partition_magic_aborts_and_triggers_boot_stock(
    tmp_path: Path,
) -> None:
    """Missing 0xAA50 partition table magic at 0x8000 triggers /boot-stock and aborts."""
    bad_dump = _make_valid_8mib_flash(include_pt_magic=False)

    boot_stock_calls: list[str] = []
    runner, port = await _start_mock_stage1_server(_valid_stage1_info(), [bad_dump, bad_dump], boot_stock_calls)
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(OtaSafetyAbortError) as exc_info:
                await async_backup_and_verify_stage1(
                    session,
                    host="127.0.0.1",
                    port=port,
                    token="testtoken123",
                    backup_dir=tmp_path,
                    serial="LR4S000001",
                )
        assert exc_info.value.code == "invalid_partition_table"
        assert exc_info.value.reverted_to_stock is True
        assert boot_stock_calls == ["testtoken123"]
        assert list(tmp_path.iterdir()) == []
    finally:
        await runner.cleanup()


@pytest.mark.parametrize(
    ("bad_running", "bad_next", "expected_code"),
    [
        (
            {"label": "ota_1", "address": -0x1000, "size": 0x200000},
            {"label": "ota_0", "address": 0x010000, "size": 0x200000},
            "invalid_ota_partitions",
        ),
        (
            {"label": "ota_1", "address": 0x210000, "size": 0x200000},
            {"label": "ota_0", "address": -0x10000, "size": 0x200000},
            "invalid_ota_partitions",
        ),
        (
            {"label": "ota_1", "address": 0x700000, "size": 0x200000},
            {"label": "ota_0", "address": 0x010000, "size": 0x200000},
            "ota_slot_out_of_bounds",
        ),
        (
            {"label": "ota_1", "address": 0x210000, "size": 0x200000},
            {"label": "ota_0", "address": 0x650000, "size": 0x200000},
            "ota_slot_out_of_bounds",
        ),
        (
            {"label": "ota_1", "address": 0x110000, "size": 0x200000},
            {"label": "ota_0", "address": 0x010000, "size": 0x200000},
            "overlapping_ota_slots",
        ),
        (
            {"label": "ota_1", "address": 0x010000, "size": 0x200000},
            {"label": "ota_0", "address": 0x1F0000, "size": 0x200000},
            "overlapping_ota_slots",
        ),
    ],
)
def test_audit_stage1_info_rejects_negative_oob_and_overlapping_slots(
    bad_running: dict[str, Any],
    bad_next: dict[str, Any],
    expected_code: str,
) -> None:
    """audit_stage1_info rejects negative, out-of-bounds, and overlapping OTA slots."""
    info = {
        **_valid_stage1_info(),
        "running": bad_running,
        "next_ota": bad_next,
    }
    with pytest.raises(OtaSafetyAbortError) as exc_info:
        audit_stage1_info(info)
    assert exc_info.value.code == expected_code

    # Adjacent non-overlapping slots remain accepted
    ok = audit_stage1_info(_valid_stage1_info())
    assert ok.running_address == 0x210000
    assert ok.next_ota_address == 0x010000


@pytest.mark.asyncio
async def test_guard5_and_guard6_valid_backup_writes_0600_and_unlocks_gate(tmp_path: Path) -> None:
    """Valid double-read 8 MiB flash writes 0600 file, verifies SHA-256, and unlocks Guard 6."""
    good_dump = _make_valid_8mib_flash(include_pt_magic=True)
    expected_sha = hashlib.sha256(good_dump).hexdigest()

    boot_stock_calls: list[str] = []
    runner, port = await _start_mock_stage1_server(_valid_stage1_info(), [good_dump, good_dump], boot_stock_calls)
    try:
        async with aiohttp.ClientSession() as session:
            result = await async_backup_and_verify_stage1(
                session,
                host="127.0.0.1",
                port=port,
                token="testtoken123",
                backup_dir=tmp_path,
                serial="LR4S000001",
            )
    finally:
        await runner.cleanup()

    backup_path = Path(result.path)
    assert backup_path.is_file()
    assert result.size == OTA_REQUIRED_FLASH_SIZE_BYTES
    assert result.sha256 == expected_sha
    assert result.verified_double_read is True
    assert stat.S_IMODE(os.stat(backup_path).st_mode) == 0o600

    # Guard 6: Unlocks when checkpoint matches on-disk verified backup
    cp = RobotCheckpoint(
        serial="LR4S000001",
        stage1_flashed=True,
        backup_verified=True,
        backup_path=str(backup_path),
        backup_sha256=expected_sha,
    )
    verified_path = verify_backup_gate(cp, tmp_path)
    assert verified_path == backup_path.resolve()

    # Guard 6 blocks if backup_verified=False
    cp_unverified = RobotCheckpoint(
        serial="LR4S000001",
        backup_verified=False,
        backup_path=str(backup_path),
        backup_sha256=expected_sha,
    )
    with pytest.raises(OtaSafetyAbortError) as exc_unverified:
        verify_backup_gate(cp_unverified, tmp_path)
    assert exc_unverified.value.code == "backup_not_verified"

    # Guard 6 blocks if on-disk file is tampered (SHA-256 mismatch)
    tampered_bytes = bytearray(backup_path.read_bytes())
    tampered_bytes[0x20000] ^= 0xFF
    backup_path.write_bytes(bytes(tampered_bytes))
    with pytest.raises(OtaSafetyAbortError) as exc_tampered:
        verify_backup_gate(cp, tmp_path)
    assert exc_tampered.value.code == "backup_sha256_mismatch"

    # Guard 6 blocks if file is missing
    backup_path.unlink()
    with pytest.raises(OtaSafetyAbortError) as exc_missing:
        verify_backup_gate(cp, tmp_path)
    assert exc_missing.value.code == "backup_file_missing"


# ---------------------------------------------------------------------------
# Guard 6 — Checkpoint Persistence & Stage 2 YAML Generator
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_checkpoint_store_persistence_roundtrip() -> None:
    """CheckpointStore persists and reloads per-serial migration checkpoints."""
    backing = InMemoryHAStore()
    store1 = CheckpointStore(store=backing)
    await store1.async_load()
    await store1.async_update(
        "lr4s000001",
        hub_ready=True,
        ble_paired=True,
        mqtt_connected=True,
        stage1_flashed=True,
        backup_verified=True,
        backup_path="/tmp/LR4S000001_esp144_8mb.bin",
        backup_sha256="a" * 64,
        esp_version="1.4.4",
    )

    store2 = CheckpointStore(store=backing)
    loaded = await store2.async_load()
    assert "LR4S000001" in loaded
    cp = loaded["LR4S000001"]
    assert cp.hub_ready is True
    assert cp.ble_paired is True
    assert cp.mqtt_connected is True
    assert cp.stage1_flashed is True
    assert cp.backup_verified is True
    assert cp.backup_sha256 == "a" * 64
    assert cp.esp_version == "1.4.4"
    assert cp.updated_at is not None


@pytest.mark.asyncio
async def test_checkpoint_store_peek_non_mutating_and_stage1_port_roundtrip() -> None:
    """CheckpointStore.peek() does not create entries and RobotCheckpoint persists stage1_port."""
    backing = InMemoryHAStore()
    store = CheckpointStore(store=backing)
    await store.async_load()

    assert store.peek("LR4S999999") is None
    assert store.peek("") is None
    assert store.all() == {}

    await store.async_update(
        "lr4s000002",
        stage1_flashed=True,
        stage1_ip="192.0.2.50",
        stage1_port=8123,
        stage1_token="token-abc-1234567890",
    )
    cp = store.peek("lr4s000002")
    assert cp is not None
    assert cp.stage1_port == 8123
    assert store.peek("UNKNOWN123") is None
    assert list(store.all().keys()) == ["LR4S000002"]

    reloaded = CheckpointStore(store=backing)
    await reloaded.async_load()
    cp2 = reloaded.peek("LR4S000002")
    assert cp2 is not None
    assert cp2.stage1_port == 8123


def test_yaml_quote_escapes_newlines_and_prevents_injection() -> None:
    """_yaml_quote escapes CR/LF so multiline friendly names cannot inject YAML keys."""
    import yaml

    quoted = _yaml_quote('Poobot\nweb_server:\n  port: 80\r\n"quoted"')
    assert "\n" not in quoted
    assert "\r" not in quoted
    assert quoted == '"Poobot\\nweb_server:\\n  port: 80\\r\\n\\"quoted\\""'

    # Full Stage 2 YAML with a hostile friendly_name stays valid YAML with no injected key
    yaml_text = generate_stage2_yaml(
        name="poobot",
        friendly_name="Poobot\nweb_server:\n  port: 80",
        enable_ble_proxy=False,
        enable_stm32_controls=False,
    )
    # Strip !secret tags so yaml.safe_load can parse the generated document
    sanitized = re.sub(r"!secret\s+\S+", '"REDACTED"', yaml_text)
    parsed = yaml.safe_load(sanitized)
    assert isinstance(parsed, dict)
    assert "web_server" not in parsed
    assert parsed["substitutions"]["friendly_name"] == "Poobot\nweb_server:\n  port: 80"


def test_generate_stage2_yaml_with_ble_proxy_and_stm32_controls() -> None:
    """generate_stage2_yaml includes BLE proxy, STM32 controls, and omits web_server."""
    yaml_text = generate_stage2_yaml(
        name="poobot-test",
        friendly_name="Test Poobot",
        enable_ble_proxy=True,
        enable_stm32_controls=True,
    )
    assert "bluetooth_proxy:" in yaml_text
    assert "release_ble_after_api_loss" in yaml_text
    assert "cycle_phase" in yaml_text
    assert "usb_port_power" in yaml_text
    assert "power_save_mode: none" in yaml_text
    assert "enable_rrm: true" in yaml_text
    assert "enable_btm: true" in yaml_text

    # Ensure no active web_server: block exists (comments mentioning omitting it are fine)
    active_lines = [
        line.strip()
        for line in yaml_text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert not any(line.startswith("web_server:") for line in active_lines)
