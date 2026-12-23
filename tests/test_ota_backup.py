"""Stage 1 audit, verified 8 MiB backup, /boot-stock, /unlock-ota and the Stage 2 gate."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import stat
from typing import Any

import aiohttp
from aiohttp import web
import pytest

from custom_components.poobots import ota_manager
from custom_components.poobots.const import OTA_MIN_SLOT_SIZE_BYTES, OTA_REQUIRED_FLASH_SIZE_BYTES
from custom_components.poobots.ota_manager import (
    BackupResult,
    OtaSafetyAbortError,
    RobotCheckpoint,
    async_backup_and_verify_stage1,
    async_trigger_boot_stock,
    audit_stage1_info,
    verify_backup_gate,
)
from tests.test_ota_guards import (
    PARTITIONS,
    SERIAL,
    good_flash,
    make_app_image,
    make_flash,
    make_partition_table,
    stage1_info,
)

TOKEN = "0123456789abcdef0123456789abcdef"


@dataclass
class MockStage1:
    """The HTTP API of a Stage 1 robot."""

    info: Any = field(default_factory=stage1_info)
    dumps: list[bytes] = field(default_factory=lambda: [good_flash()])
    info_status: int = 200
    flash_status: int = 200
    boot_stock: tuple[int, Any] = (200, {"rebooting_to": "ota_0"})
    unlock: tuple[int, Any] = (200, {"ota_unlocked": True})
    drop_flash_after: int | None = None
    hang_flash: asyncio.Event | None = None
    calls: list[str] = field(default_factory=list)
    port: int = 0
    _reads: int = 0

    async def _info(self, request: web.Request) -> web.Response:
        self.calls.append("info")
        if isinstance(self.info, bytes):
            return web.Response(status=self.info_status, body=self.info)
        return web.json_response(self.info, status=self.info_status)

    async def _flash(self, request: web.Request) -> web.StreamResponse:
        self.calls.append("flash")
        if self.flash_status != 200:
            return web.Response(status=self.flash_status)
        dump = self.dumps[min(self._reads, len(self.dumps) - 1)]
        self._reads += 1
        response = web.StreamResponse()
        response.enable_chunked_encoding()
        await response.prepare(request)
        if self.hang_flash is not None:
            await response.write(dump[:4096])
            await self.hang_flash.wait()
        if self.drop_flash_after is not None:
            await response.write(dump[: self.drop_flash_after])
            assert request.transport is not None
            request.transport.close()
            return response
        await response.write(dump)
        await response.write_eof()
        return response

    async def _boot_stock(self, request: web.Request) -> web.Response:
        self.calls.append("boot-stock")
        status, body = self.boot_stock
        return web.json_response(body, status=status)

    async def _unlock(self, request: web.Request) -> web.Response:
        self.calls.append("unlock-ota")
        status, body = self.unlock
        return web.json_response(body, status=status)

    async def serve(self) -> web.AppRunner:
        app = web.Application()
        app.router.add_get("/info", self._info)
        app.router.add_get("/flash.bin", self._flash)
        app.router.add_post("/boot-stock", self._boot_stock)
        app.router.add_post("/unlock-ota", self._unlock)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.2)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        self.port = int(runner.addresses[0][1])
        return runner


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


@pytest.fixture
async def mock() -> AsyncIterator[MockStage1]:
    stage1 = MockStage1()
    runner = await stage1.serve()
    try:
        yield stage1
    finally:
        if stage1.hang_flash is not None:
            stage1.hang_flash.set()
        await runner.cleanup()


async def run_backup(
    session: aiohttp.ClientSession, mock: MockStage1, backup_dir: Path, **kwargs: Any
) -> BackupResult:
    return await async_backup_and_verify_stage1(
        session, "127.0.0.1", mock.port, TOKEN, backup_dir, SERIAL, **kwargs
    )


async def abort(
    session: aiohttp.ClientSession, mock: MockStage1, backup_dir: Path
) -> OtaSafetyAbortError:
    with pytest.raises(OtaSafetyAbortError) as err:
        await run_backup(session, mock, backup_dir)
    return err.value


def saved_files(backup_dir: Path) -> list[str]:
    return sorted(p.name for p in backup_dir.iterdir()) if backup_dir.exists() else []


# ---------------------------------------------------------------------------
# The successful path
# ---------------------------------------------------------------------------


async def test_backup_is_private_verified_and_unlocks_ota_last(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    backup_dir = tmp_path / "backups"
    progress: list[tuple[str, int, int]] = []

    async def on_progress(stage: str, done: int, total: int) -> None:
        progress.append((stage, done, total))

    result = await run_backup(session, mock, backup_dir, progress_cb=on_progress)

    path = Path(result.path)
    assert path.read_bytes() == good_flash()
    assert result.sha256 == hashlib.sha256(good_flash()).hexdigest()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(backup_dir.stat().st_mode) == 0o700
    assert mock.calls == ["info", "flash", "flash", "unlock-ota"]
    assert {p[0] for p in progress} == {"backup_read_1", "backup_read_2"}
    assert progress[-1][1:] == (OTA_REQUIRED_FLASH_SIZE_BYTES, OTA_REQUIRED_FLASH_SIZE_BYTES)


async def test_a_second_backup_never_overwrites_a_different_one(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    """The first dump may be the only copy of the pristine stock firmware."""
    first = await run_backup(session, mock, tmp_path)
    changed = make_flash(stock=make_app_image("litter-robot", payload=8192))
    mock.dumps = [bytes(changed)]
    mock._reads = 0
    (tmp_path / f".{SERIAL}_backup_stale.tmp").write_bytes(b"x")
    second = await run_backup(session, mock, tmp_path)

    kept = tmp_path / f"{SERIAL}_esp144_8mb.{first.sha256[:12]}.bin"
    assert kept.read_bytes() == good_flash()
    assert Path(second.path).read_bytes() == changed
    assert saved_files(tmp_path) == sorted([kept.name, Path(second.path).name])


async def test_a_stage1_without_the_unlock_route_is_accepted(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    mock.unlock = (404, {})
    assert (await run_backup(session, mock, tmp_path)).size == OTA_REQUIRED_FLASH_SIZE_BYTES


@pytest.mark.parametrize("reply", [(500, {}), (200, {"ota_unlocked": False}), (200, [1])])
async def test_a_failed_unlock_is_reported(
    tmp_path: Path,
    session: aiohttp.ClientSession,
    mock: MockStage1,
    reply: tuple[int, Any],
) -> None:
    mock.unlock = reply
    assert (await abort(session, mock, tmp_path)).code == "unlock_failed"


# ---------------------------------------------------------------------------
# Untrustworthy reads
# ---------------------------------------------------------------------------


async def test_differing_reads_save_nothing_and_stay_locked(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    other = bytearray(good_flash())
    other[0x7E0000] = 0x55
    mock.dumps = [good_flash(), bytes(other)]
    assert (await abort(session, mock, tmp_path)).code == "backup_double_read_mismatch"
    assert saved_files(tmp_path) == []
    assert "unlock-ota" not in mock.calls


@pytest.mark.parametrize(
    "size", [OTA_REQUIRED_FLASH_SIZE_BYTES - 1, OTA_REQUIRED_FLASH_SIZE_BYTES + 1]
)
async def test_a_dump_of_the_wrong_size_is_refused(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1, size: int
) -> None:
    mock.dumps = [(good_flash() + b"\xff")[:size]]
    assert (await abort(session, mock, tmp_path)).code == "backup_size_invalid"
    assert saved_files(tmp_path) == []


@pytest.mark.parametrize("fault", ["status", "drop"])
async def test_a_failing_flash_read_is_refused(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1, fault: str
) -> None:
    if fault == "status":
        mock.flash_status = 503
    else:
        mock.drop_flash_after = 100_000
    error = await abort(session, mock, tmp_path)
    assert error.code == "flash_read_failed"
    assert TOKEN not in error.message
    assert saved_files(tmp_path) == []


async def test_one_backup_per_robot_at_a_time_and_cancel_releases_it(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    mock.hang_flash = asyncio.Event()
    running = asyncio.create_task(run_backup(session, mock, tmp_path))
    while "flash" not in mock.calls:
        await asyncio.sleep(0.01)
    assert (await abort(session, mock, tmp_path)).code == "ota_in_progress"

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert saved_files(tmp_path) == []

    mock.hang_flash.set()
    mock.hang_flash = None
    assert (await run_backup(session, mock, tmp_path)).verified_double_read


async def test_an_unwritable_backup_directory_is_reported_and_stays_locked(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    blocked = tmp_path / "file"
    blocked.write_bytes(b"")
    assert (await abort(session, mock, blocked)).code == "backup_write_failed"
    assert "unlock-ota" not in mock.calls


async def test_a_full_disk_leaves_no_partial_backup(
    tmp_path: Path,
    session: aiohttp.ClientSession,
    mock: MockStage1,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def full(_descriptor: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    error = await abort(session, mock, tmp_path)
    assert error.code == "backup_write_failed"
    assert saved_files(tmp_path) == []
    assert "unlock-ota" not in mock.calls


@pytest.mark.parametrize("serial", ["../LR4S000001", "LR4S/00001", "", "L" * 40])
async def test_an_unsafe_serial_never_becomes_a_filename(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1, serial: str
) -> None:
    with pytest.raises(OtaSafetyAbortError) as err:
        await async_backup_and_verify_stage1(
            session, "127.0.0.1", mock.port, TOKEN, tmp_path, serial
        )
    assert err.value.code == "invalid_serial"
    assert mock.calls == []


# ---------------------------------------------------------------------------
# A layout that cannot be restored from or flashed safely
# ---------------------------------------------------------------------------


def _without(label: str) -> tuple[tuple[int, int, int, int, str], ...]:
    return tuple(p for p in PARTITIONS if p[4] != label)


_NO_BOOTLOADER = make_flash()
_NO_BOOTLOADER[0x1000] = 0xFF


@pytest.mark.parametrize(
    "dump",
    [
        pytest.param(_NO_BOOTLOADER, id="no-bootloader"),
        pytest.param(make_flash(table=b"\xff" * 0xC00), id="no-table"),
        pytest.param(make_flash(table=make_partition_table(md5=bytes(16))), id="bad-md5"),
        pytest.param(
            make_flash(table=b"\x12\x34" + make_partition_table()[2:]), id="damaged-entry"
        ),
        pytest.param(
            make_flash(table=make_partition_table((*PARTITIONS, PARTITIONS[0]))),
            id="duplicate-address",
        ),
        pytest.param(
            make_flash(table=make_partition_table((*PARTITIONS, (1, 4, 0x400000, 0x1000, "x")))),
            id="overlap",
        ),
        pytest.param(make_flash(table=make_partition_table(_without("nvs"))), id="no-nvs"),
        pytest.param(make_flash(table=make_partition_table(_without("otadata"))), id="no-otadata"),
        pytest.param(make_flash(table=make_partition_table(_without("ota_0"))), id="info-mismatch"),
    ],
)
async def test_an_unusable_layout_is_saved_nowhere_and_reverted(
    tmp_path: Path,
    session: aiohttp.ClientSession,
    mock: MockStage1,
    dump: bytearray,
) -> None:
    mock.dumps = [bytes(dump)]
    error = await abort(session, mock, tmp_path)
    assert error.code in ("invalid_partition_table", "invalid_bootloader")
    assert error.reverted_to_stock
    assert mock.calls[-1] == "boot-stock"
    assert saved_files(tmp_path) == []


@pytest.mark.parametrize(
    "dump",
    [
        pytest.param(make_flash(stock=b""), id="slot-empty"),
        pytest.param(make_flash(stock=make_app_image()[:3000]), id="stock-truncated"),
        pytest.param(make_flash(stock=make_app_image("poobot")), id="other-slot-is-esphome"),
        pytest.param(make_flash(stock=make_app_image("poobot-stage1")), id="stage1-twice"),
    ],
)
async def test_a_missing_stock_app_keeps_stage1_running_and_locked(
    tmp_path: Path,
    session: aiohttp.ClientSession,
    mock: MockStage1,
    dump: bytearray,
) -> None:
    """Booting the other slot would brick the robot, so nothing may reboot or unlock."""
    mock.dumps = [bytes(dump)]
    error = await abort(session, mock, tmp_path)
    assert error.code == "stock_app_missing"
    assert not error.reverted_to_stock
    assert "boot-stock" not in mock.calls and "unlock-ota" not in mock.calls


def _info(**changes: Any) -> dict[str, Any]:
    return {**stage1_info(), **changes}


def _slot(key: str, **changes: Any) -> dict[str, Any]:
    return _info(**{key: {**stage1_info()[key], **changes}})


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        (None, "invalid_stage1_info"),
        (_info(flash_size="8MB"), "invalid_flash_size"),
        (_info(flash_size=True), "invalid_flash_size"),
        (_info(flash_physical_size=None), "invalid_flash_size"),
        (_info(flash_size=4 * 1024 * 1024), "unexpected_flash_size"),
        (_info(flash_physical_size=4 * 1024 * 1024), "unexpected_flash_size"),
        (_info(running=None), "missing_ota_partitions"),
        (_slot("next_ota", type=1), "invalid_ota_partitions"),
        (_slot("next_ota", subtype=0x82), "invalid_ota_partitions"),
        (_slot("running", address=-1), "invalid_ota_partitions"),
        (_slot("running", size=OTA_MIN_SLOT_SIZE_BYTES - 1), "running_slot_too_small"),
        (_slot("next_ota", size=OTA_MIN_SLOT_SIZE_BYTES - 1), "next_slot_too_small"),
        (_slot("next_ota", address=0x700000), "ota_slot_out_of_bounds"),
        (_slot("next_ota", address=0x210000), "identical_ota_slots"),
        (_slot("next_ota", address=0x200000), "overlapping_ota_slots"),
    ],
)
def test_audit_rejects_each_unsafe_geometry(info: Any, expected: str) -> None:
    with pytest.raises(OtaSafetyAbortError) as err:
        audit_stage1_info(info)
    assert err.value.code == expected


async def test_a_bad_info_reverts_before_any_flash_read(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    mock.info = _info(flash_size=4 * 1024 * 1024)
    error = await abort(session, mock, tmp_path)
    assert (error.code, error.reverted_to_stock) == ("unexpected_flash_size", True)
    assert mock.calls == ["info", "boot-stock"]


async def test_a_failed_revert_is_not_reported_as_reverted(
    tmp_path: Path, session: aiohttp.ClientSession, mock: MockStage1
) -> None:
    mock.info = _info(flash_size=4 * 1024 * 1024)
    mock.boot_stock = (409, {})
    error = await abort(session, mock, tmp_path)
    assert (error.code, error.reverted_to_stock) == ("unexpected_flash_size", False)
    assert "Power-cycle" in error.message


# ---------------------------------------------------------------------------
# The Stage 1 client
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, b"{}"),
        (200, b"not json"),
        (200, b"[1]"),
        (200, b"{" + b" " * 70_000 + b"}"),
        (200, b"[" * 60_000),
    ],
)
async def test_a_broken_info_reply_is_refused(
    tmp_path: Path,
    session: aiohttp.ClientSession,
    mock: MockStage1,
    status: int,
    body: bytes,
) -> None:
    mock.info, mock.info_status = body, status
    assert (await abort(session, mock, tmp_path)).code == "stage1_info_failed"
    assert mock.calls == ["info"]


@pytest.mark.parametrize("reply", [(200, {"reverted": True}), (409, {}), (200, [])])
async def test_boot_stock_needs_an_explicit_confirmation(
    session: aiohttp.ClientSession, mock: MockStage1, reply: tuple[int, Any]
) -> None:
    mock.boot_stock = reply
    with pytest.raises(OtaSafetyAbortError) as err:
        await async_trigger_boot_stock(session, "127.0.0.1", mock.port, TOKEN)
    assert err.value.code == "boot_stock_failed"


@pytest.mark.parametrize(
    ("host", "port", "token", "expected"),
    [
        ("127.0.0.1", 0, TOKEN, "invalid_host"),
        ("evil.example/path?", 80, TOKEN, "invalid_host"),
        ("127.0.0.1", 80, "", "invalid_token"),
        ("127.0.0.1", 80, "a b&c", "invalid_token"),
        ("127.0.0.1", 1, TOKEN, "boot_stock_failed"),
    ],
)
async def test_boot_stock_validates_its_target(
    session: aiohttp.ClientSession, host: str, port: int, token: str, expected: str
) -> None:
    with pytest.raises(OtaSafetyAbortError) as err:
        await async_trigger_boot_stock(session, host, port, token)
    assert err.value.code == expected
    assert TOKEN not in err.value.message and err.value.__cause__ is None


# ---------------------------------------------------------------------------
# Stage 2 gate
# ---------------------------------------------------------------------------


def checkpoint_for(path: Path, **changes: Any) -> RobotCheckpoint:
    values: dict[str, Any] = {
        "backup_verified": True,
        "backup_path": str(path),
        "backup_sha256": hashlib.sha256(path.read_bytes()).hexdigest()
        if path.is_file()
        else "0" * 64,
    }
    return RobotCheckpoint(serial=SERIAL, **{**values, **changes})


@pytest.fixture
def backup(tmp_path: Path) -> Path:
    directory = tmp_path / "backups"
    directory.mkdir()
    path = directory / "dump.bin"
    path.write_bytes(good_flash())
    return path


def gate_code(checkpoint: Any, backup_dir: Path) -> str:
    with pytest.raises(OtaSafetyAbortError) as err:
        verify_backup_gate(checkpoint, backup_dir)
    return err.value.code


def test_gate_accepts_the_verified_backup(backup: Path) -> None:
    checkpoint = checkpoint_for(backup)
    assert verify_backup_gate(checkpoint, backup.parent) == backup.resolve()
    assert verify_backup_gate(checkpoint.to_dict(), backup.parent) == backup.resolve()


def test_gate_requires_a_verified_complete_checkpoint(backup: Path) -> None:
    directory = backup.parent
    assert (
        gate_code(checkpoint_for(backup, backup_verified=False), directory) == "backup_not_verified"
    )
    assert (
        gate_code(checkpoint_for(backup, backup_path=None), directory) == "backup_metadata_missing"
    )
    assert (
        gate_code(checkpoint_for(backup, backup_sha256=""), directory) == "backup_metadata_missing"
    )
    assert gate_code(None, directory) == "invalid_checkpoint"


def test_gate_refuses_paths_that_leave_the_backup_directory(backup: Path, tmp_path: Path) -> None:
    directory = backup.parent
    outside = tmp_path / "outside.bin"
    outside.write_bytes(good_flash())
    link = directory / "link.bin"
    link.symlink_to(outside)
    traversal = directory / ".." / "outside.bin"
    for path in (outside, link, traversal):
        assert gate_code(checkpoint_for(path), directory) == "backup_path_outside_dir"


def test_gate_refuses_missing_altered_or_truncated_files(backup: Path) -> None:
    checkpoint = checkpoint_for(backup)
    directory = backup.parent
    altered = bytearray(good_flash())
    altered[-1] ^= 1
    backup.write_bytes(altered)
    assert gate_code(checkpoint, directory) == "backup_sha256_mismatch"
    backup.write_bytes(good_flash()[:-1])
    assert gate_code(checkpoint, directory) == "backup_size_invalid"
    altered = bytearray(good_flash())
    altered[0x8000] = 0
    backup.write_bytes(altered)
    assert gate_code(checkpoint, directory) == "invalid_partition_table"
    backup.unlink()
    assert gate_code(checkpoint, directory) == "backup_file_missing"


def test_gate_does_not_hang_on_a_pipe(backup: Path) -> None:
    backup.unlink()
    os.mkfifo(backup)
    assert gate_code(checkpoint_for(backup), backup.parent) == "backup_file_missing"


def test_gate_reports_an_unreadable_file(backup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkpoint = checkpoint_for(backup)

    def denied(*_args: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(ota_manager.os, "open", denied)
    assert gate_code(checkpoint, backup.parent) == "backup_unreadable"
