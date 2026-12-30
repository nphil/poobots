"""A video of each visit: with a pretend ffmpeg, and once with the real one."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.http.auth import async_sign_path
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.poobots.videos import async_camera_source, async_start_process
from custom_components.poobots.visits import visit_id
from tests.diary_helpers import (
    Clock,
    Robot,
    async_setup_diary,
    box,
    cat,
    diary_of,
    drain,
    jpeg,
    listen,
    of_type,
    until,
)
from tests.test_diary_flows import _fields, _start, _step, _suggested

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

LUNA = cat("Luna", 8.0)
CAMERA = "camera.litter_corner"
URL = "rtsp://user:secret@camera.example.com:8554/box"
AREA = {"left": 25.0, "top": 10.0, "width": 50.0, "height": 80.0}
OLDER_S = 6  # what the camera server sends first is older than the request


class FakeProcess:
    def __init__(self, code: int | None, obeys: bool = True) -> None:
        self.returncode: int | None = None
        self.stderr = asyncio.StreamReader()
        self.began = self.ended = datetime.now(UTC)
        self.terminated = self.killed = False
        self._obeys = obeys
        self._done = asyncio.Event()
        if code is not None:
            self._exit(code)

    def _exit(self, code: int) -> None:
        self.returncode = code
        self.ended = datetime.now(UTC)
        self.stderr.feed_eof()
        self._done.set()

    async def wait(self) -> int:
        await self._done.wait()
        assert self.returncode is not None
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if self._obeys:
            self._exit(255)

    def kill(self) -> None:
        self.killed = True
        self._exit(-9)


@dataclass
class FakeFfmpeg:
    """Stands in for starting a program; writes the file it was asked for."""

    check: str = "ok"
    record: str = "ok"
    cut: str = "ok"
    calls: list[list[str]] = field(default_factory=list)
    processes: list[FakeProcess] = field(default_factory=list)
    recordings: dict[str, FakeProcess] = field(default_factory=dict)

    async def __call__(self, args: list[str], stderr: int = 0) -> FakeProcess:
        self.calls.append(args)
        if "-hide_banner" in args:
            return self._look(args[-1])
        kind = "record" if "mpegts" in args else "cut" if "libx264" in args else "check"
        how = getattr(self, kind)
        if how == "missing":
            raise FileNotFoundError(args[0])
        if kind != "check":
            Path(args[-1]).write_bytes(kind.encode() * 100)
        if how == "fails":
            process = FakeProcess(1)
        elif how == "hangs":
            process = FakeProcess(None, obeys=False)
        else:
            process = FakeProcess(None if kind == "record" else 0)
        self.processes.append(process)
        if kind == "record":
            self.recordings[args[-1]] = process
        return process

    def _look(self, path: str) -> FakeProcess:
        """What ffmpeg prints about a file. One still being written has no length yet."""
        recording = self.recordings[path]
        assert recording.returncode is not None, "looked into a recording that still grows"
        length = recording.ended - recording.began + timedelta(seconds=OLDER_S)
        process = FakeProcess(None)
        process.stderr.feed_data(f"  Duration: {length}.00, start: 1.400000, bitrate:".encode())
        process.kill()
        return process

    def of(self, kind: str) -> list[list[str]]:
        mark = {"record": "mpegts", "cut": "libx264", "check": "null"}[kind]
        return [args for args in self.calls if mark in args]


@pytest.fixture
def ffmpeg() -> Generator[FakeFfmpeg]:
    fake = FakeFfmpeg()
    with patch("custom_components.poobots.videos.async_start_process", fake):
        yield fake


def _box(robot: Robot, **data: Any) -> dict[str, Any]:
    data = {
        "camera": CAMERA,
        "keep_pictures": False,
        "keep_videos": True,
        "video_url": URL,
        "area": AREA,
        **data,
    }
    return box(robot, **data)


async def _setup(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, **data: Any
) -> tuple[Clock, Robot, Any]:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    entry = await async_setup_diary(hass, LUNA, _box(robot, **data))
    await drain(hass)
    return clock, robot, entry


async def _inside(clock: Clock, robot: Robot, at: str, state: str) -> None:
    await clock.to(at)
    robot.set("inside", state)
    await drain(clock.hass)


async def _tell(clock: Clock, robot: Robot, left: str, told: str, seconds: int) -> None:
    await clock.to(told)
    robot.tell(Clock.time(left), 8.0, seconds)
    await clock.tick(3)
    await clock.tick(1)


def _folder(entry: Any) -> Path:
    return diary_of(entry).shelf.folder("BOX1")


def _files(entry: Any) -> list[str]:
    return sorted(path.name for path in _folder(entry).iterdir())


def _after(args: list[str], option: str) -> str:
    return args[args.index(option) + 1]


def _id(clock: Clock, at: str) -> str:
    return visit_id(clock.ms(at))


async def test_a_visit_gets_its_video(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock, robot, entry = await _setup(hass, freezer)
    heard = listen(hass)
    await _inside(clock, robot, "12:00:10", "on")
    (record,) = ffmpeg.of("record")
    raw = record[-1]
    assert record == [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", URL,
        "-map", "0:v:0", "-c", "copy", "-flush_packets", "1", "-t", "900", "-f", "mpegts", raw,
    ]  # fmt: skip
    assert Path(raw).parent == _folder(entry)
    await _inside(clock, robot, "12:00:40", "off")
    await clock.to("12:01:14")
    assert not ffmpeg.processes[0].terminated
    await clock.to("12:01:16")
    assert ffmpeg.processes[0].terminated
    await _tell(clock, robot, "12:00:40", "12:01:20", 30)

    (cut,) = ffmpeg.of("cut")
    visit = _id(clock, "12:00:40")
    video = _folder(entry) / f"{visit}.mp4"
    assert cut == [
        "nice", "-n", "10", "ffmpeg", "-nostdin", "-loglevel", "error",
        "-i", raw, "-ss", "1.000", "-t", "40.000", "-map", "0:v:0", "-vf",
        "crop=iw*0.5:ih*0.8:iw*0.25:ih*0.1,scale=w='min(960,iw)':h='min(960,ih)'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2,fps=15",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p",
        "-threads", "2", "-an", "-movflags", "+faststart", "-y",
        str(video.with_name(f"{visit}.tmp.mp4")),
    ]  # fmt: skip
    assert video.exists()
    told = [message["visit"]["video"] for message in of_type(heard, "visit")]
    assert told == [False, True]
    everything = diary_of(entry).everything(diary_of(entry).boxes["BOX1"])
    assert (everything["visits"][0]["video"], everything["visits"][0]["picture"]) == (True, False)
    assert diary_of(entry).summary()[0]["videos"] == 1

    # The recording is kept a while for other visits, then deleted.
    assert Path(raw).exists()
    await clock.tick(180)
    assert _files(entry) == [video.name]


async def test_back_within_half_a_minute_is_one_recording(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock, robot, _ = await _setup(hass, freezer)
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:30", "off")
    await _inside(clock, robot, "12:00:55", "on")
    await clock.to("12:01:20")
    assert not ffmpeg.processes[0].terminated
    await _inside(clock, robot, "12:01:20", "off")
    await _tell(clock, robot, "12:01:20", "12:02:00", 70)
    assert len(ffmpeg.of("record")) == 1
    assert len(ffmpeg.of("cut")) == 1
    assert _after(ffmpeg.of("cut")[0], "-t") == "80.000"


async def test_the_next_cat_before_the_last_visit_is_told(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock, robot, _ = await _setup(hass, freezer)
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:20", "off")
    await _inside(clock, robot, "12:01:00", "on")
    first, second = (args[-1] for args in ffmpeg.of("record"))
    assert first != second
    await _tell(clock, robot, "12:00:20", "12:01:05", 10)
    (cut,) = ffmpeg.of("cut")
    assert _after(cut, "-i") == first

    # A visit of unknown length starts where its recording does.
    await _inside(clock, robot, "12:01:10", "off")
    await clock.to("12:01:50")
    robot.tell(Clock.time("12:01:10"), 8.0, "unknown")
    await clock.tick(3)
    await clock.tick(1)
    cut = ffmpeg.of("cut")[1]
    assert [_after(cut, key) for key in ("-i", "-ss", "-t")] == [second, "0.000", "21.000"]

    # One from before every recording gets none.
    robot.tell(Clock.time("11:00:00"), 8.0, 20)
    await clock.tick(3)
    assert len(ffmpeg.of("cut")) == 2


async def test_nothing_is_cut_while_still_recording(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass, entities={"inside": ("binary_sensor", "Cat Detected")})
    robot.set("inside", "off")
    entry = await async_setup_diary(hass, LUNA, _box(robot))
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:30", "off")
    await clock.to("12:01:02")  # a robot without "last visit": the visit is written now
    assert len(diary_of(entry).visits["BOX1"]) == 1
    assert not ffmpeg.processes[0].terminated
    assert ffmpeg.of("cut") == []
    await clock.to("12:01:06")
    (cut,) = ffmpeg.of("cut")
    assert (_after(cut, "-ss"), _after(cut, "-t")) == ("1.000", "30.000")
    assert (_folder(entry) / f"{_id(clock, '12:00:30')}.mp4").exists()


@pytest.fixture(scope="module")
def filmed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """101 s of video like a camera's: a full picture only every 40, and it shows its own time.

    The left half gets brighter by 2 every second, the right half by 100, starting anew every 2 s.
    """
    path = tmp_path_factory.mktemp("filmed") / "clock.ts"
    shows = "geq=lum='if(lt(X,32),20+2*T,20+100*mod(T,2))':cb=128:cr=128"
    args = ["-f", "lavfi", "-i", f"color=s=64x64:r=15:d=101,format=yuv420p,{shows}"]
    args += ["-c:v", "libx264", "-g", "40", "-f", "mpegts", str(path)]
    subprocess.run(["ffmpeg", "-loglevel", "error", *args], check=True)
    return path


def _moments(video: Path) -> list[float]:
    """What the clock in each picture of a video says."""
    halves = ["-vf", "extractplanes=y,scale=2:1:flags=area", "-f", "rawvideo", "-"]
    args = ["ffmpeg", "-loglevel", "error", "-i", str(video), *halves]
    said = subprocess.run(args, check=True, capture_output=True).stdout
    moments = []
    for left, right in zip(said[::2], said[1::2], strict=True):
        fine = (right - 20) / 100
        moments.append(2 * round(((left - 20) / 2 - fine) / 2) + fine)
    return moments


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
async def test_a_video_shows_exactly_the_visit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, filmed: Path
) -> None:
    """Two visits in one recording, neither of them starting at a full picture of the camera."""
    camera = FakeFfmpeg()

    async def start(args: list[str], stderr: int = asyncio.subprocess.DEVNULL) -> Any:
        if "mpegts" not in args:
            return await async_start_process(args, stderr)
        process = await camera(args)
        shutil.copyfile(filmed, args[-1])
        return process

    with patch("custom_components.poobots.videos.async_start_process", start):
        clock, robot, entry = await _setup(hass, freezer)
        await _inside(clock, robot, "12:00:10", "on")
        await _inside(clock, robot, "12:00:20", "off")
        await _tell(clock, robot, "12:00:20", "12:00:50", 10)
        await _inside(clock, robot, "12:00:54", "on")  # just before the recording would stop
        await _inside(clock, robot, "12:01:10", "off")
        await _tell(clock, robot, "12:01:10", "12:01:41", 16)
        await clock.to("12:01:45")
        first, second = (
            _folder(entry) / f"{_id(clock, left)}.mp4" for left in ("12:00:20", "12:01:10")
        )
        await until(hass, lambda: first.exists() and second.exists())
    assert len(camera.recordings) == 1

    # The recording began 6 s before the first cat did: its first picture is from 12:00:04.
    for video, start_s, length in ((first, 1, 20), (second, 45, 26)):
        moments = _moments(video)
        assert moments[0] == pytest.approx(start_s, abs=0.1)
        assert moments[-1] == pytest.approx(start_s + length, abs=0.2)
        assert len(moments) == pytest.approx(length * 15, abs=1)


async def test_no_visit_came_of_it(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock, robot, entry = await _setup(hass, freezer)
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:20", "unavailable")
    await clock.to("12:00:56")
    assert ffmpeg.processes[0].terminated
    assert len(_files(entry)) == 1
    await clock.to("12:03:57")
    assert _files(entry) == []
    assert ffmpeg.of("cut") == []


@pytest.mark.parametrize(
    ("record", "cut", "why"),
    [
        ("missing", "ok", "FileNotFoundError"),
        ("fails", "ok", "ffmpeg stopped recording with code 1"),
        ("ok", "missing", "FileNotFoundError"),
        ("ok", "fails", "ffmpeg ended with code 1"),
        ("ok", "hangs", "cutting took too long"),
        ("hangs", "ok", ""),
    ],
)
async def test_ffmpeg_that_does_not_do_it(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    ffmpeg: FakeFfmpeg,
    caplog: pytest.LogCaptureFixture,
    record: str,
    cut: str,
    why: str,
) -> None:
    ffmpeg.record, ffmpeg.cut = record, cut
    clock, robot, entry = await _setup(hass, freezer)
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:20", "off")
    await clock.to("12:00:56")
    await clock.tick(6)  # one that ignores being asked to stop is killed
    await _tell(clock, robot, "12:00:20", "12:01:05", 10)
    if cut == "hangs":
        await clock.tick(301)
        assert ffmpeg.processes[-1].killed
    visit = diary_of(entry).everything(diary_of(entry).boxes["BOX1"])["visits"][0]
    assert visit["video"] is (not why)
    failures = 1 if why else 0
    assert diary_of(entry).summary()[0]["failed_recordings"] == failures
    assert caplog.text.count("No video of a litter box visit") == failures
    assert why in caplog.text
    assert "secret" not in caplog.text
    assert not list(_folder(entry).glob("*.tmp*"))
    if record == "hangs":
        assert ffmpeg.processes[0].killed


async def test_a_full_disk_records_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    ffmpeg: FakeFfmpeg,
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock, robot, entry = await _setup(hass, freezer)
    with patch("custom_components.poobots.videos.MIN_FREE_BYTES", 1 << 62):
        await _inside(clock, robot, "12:00:10", "on")
    assert ffmpeg.calls == []
    assert "less than 2 GB" in caplog.text
    await _inside(clock, robot, "12:00:20", "off")
    await _tell(clock, robot, "12:00:20", "12:01:00", 10)
    assert ffmpeg.calls == []
    assert diary_of(entry).summary()[0]["failed_recordings"] == 1


async def test_a_reload_in_the_middle(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    clock, robot, entry = await _setup(hass, freezer)
    await _inside(clock, robot, "12:00:10", "on")
    (leftover := _folder(entry) / "abc.tmp.mp4").write_bytes(b"half")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    assert ffmpeg.processes[0].killed
    assert not leftover.exists()
    # Somebody is still inside: recording goes on in a new file, the only one left.
    assert len(ffmpeg.of("record")) == 2
    assert _files(entry) == [Path(ffmpeg.of("record")[1][-1]).name]
    folder = _folder(entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert ffmpeg.processes[1].killed
    assert list(folder.iterdir()) == []


async def test_the_cameras_own_stream_and_home_assistants_ffmpeg(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, ffmpeg: FakeFfmpeg
) -> None:
    source = AsyncMock(return_value="http://camera.example.com/stream")
    manager = SimpleNamespace(get_ffmpeg_manager=lambda hass: SimpleNamespace(binary="/x/ffmpeg"))
    with (
        patch("custom_components.poobots.videos.async_camera_source", source),
        patch.dict(sys.modules, {"homeassistant.components.ffmpeg": manager}),
    ):
        clock, robot, _ = await _setup(hass, freezer, video_url=None)
        hass.config.components.add("ffmpeg")
        await _inside(clock, robot, "12:00:10", "on")
    (record,) = ffmpeg.of("record")
    assert record[:4] == ["/x/ffmpeg", "-nostdin", "-loglevel", "error"]
    assert "-rtsp_transport" not in record
    assert _after(record, "-i") == "http://camera.example.com/stream"
    source.assert_awaited_once_with(hass, CAMERA)


async def test_a_camera_that_gives_no_address(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    ffmpeg: FakeFfmpeg,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with patch(
        "custom_components.poobots.videos.async_camera_source", AsyncMock(return_value=None)
    ):
        clock, robot, _ = await _setup(hass, freezer, video_url=None)
        await _inside(clock, robot, "12:00:10", "on")
    assert ffmpeg.calls == []
    assert "no video address" in caplog.text


async def test_the_camera_is_asked_for_its_video(hass: HomeAssistant) -> None:
    get = AsyncMock(return_value=URL)
    camera = SimpleNamespace(async_get_stream_source=get)
    with patch.dict(sys.modules, {"homeassistant.components.camera": camera}):
        assert await async_camera_source(hass, CAMERA) == URL
        get.side_effect = RuntimeError(URL)
        assert await async_camera_source(hass, CAMERA) is None


async def test_files_put_there_by_hand_are_served_and_pruned(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    ffmpeg: FakeFfmpeg,
    hass_client: ClientSessionGenerator,
    hass_client_no_auth: ClientSessionGenerator,
) -> None:
    clock, robot, entry = await _setup(hass, freezer, keep_videos=False)
    await _tell(clock, robot, "12:00:00", "12:00:30", 20)
    visit = _id(clock, "12:00:00")
    (_folder(entry) / f"{visit}.mp4").write_bytes(b"0123456789")
    (_folder(entry) / f"{visit}.jpg").write_bytes(jpeg())
    (_folder(entry) / "notes.txt").write_text("mine")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    everything = diary_of(entry).everything(diary_of(entry).boxes["BOX1"])
    assert (everything["visits"][0]["video"], everything["visits"][0]["picture"]) == (True, True)

    path = f"/api/poobots/video/BOX1/{visit}"
    client = await hass_client()
    signed = async_sign_path(hass, path, timedelta(minutes=5))
    response = await client.get(signed, headers={"Range": "bytes=2-5"})
    assert (response.status, await response.read()) == (206, b"2345")
    assert response.headers["Content-Type"] == "video/mp4"
    assert response.headers["Cache-Control"].startswith("private")
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(path)).status == 401
    for missing in ("nope", "no.pe"):
        url = async_sign_path(hass, f"/api/poobots/video/BOX1/{missing}", timedelta(minutes=5))
        assert (await client.get(url)).status == 404

    heard = listen(hass)
    freezer.tick(timedelta(days=15))
    await diary_of(entry)._async_tidy()  # the daily one is due as well, and the slower one tells
    await until(hass, lambda: heard and not heard[-1]["visits"][0]["video"])
    assert _files(entry) == ["notes.txt"]


async def test_pictures_of_the_last_version_move_to_the_media_folder(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    old = Path(hass.config.path(".storage", "poobots", "visits", "BOX1"))
    old.mkdir(parents=True, exist_ok=True)
    visit = _id(clock, "11:00:00")
    (old / f"{visit}.jpg").write_bytes(b"picture")
    entry = await async_setup_diary(hass, LUNA, _box(Robot(hass)))
    assert (_folder(entry) / f"{visit}.jpg").read_bytes() == b"picture"
    assert not old.parent.parent.exists()
    assert diary_of(entry).shelf.root.name == "poobots"


async def test_a_folder_that_cannot_be_used_breaks_nothing(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    ffmpeg: FakeFfmpeg,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    (tmp_path / "poobots").write_text("a file where the folder belongs")
    hass.config.media_dirs = {"local": str(tmp_path)}
    old = Path(hass.config.path(".storage", "poobots", "visits", "BOX1"))
    old.mkdir(parents=True, exist_ok=True)
    (old / "abc.jpg").write_bytes(b"picture")
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    entry = await async_setup_diary(hass, LUNA, _box(robot), media=False)
    await _inside(clock, robot, "12:00:10", "on")
    await _inside(clock, robot, "12:00:20", "off")
    await _tell(clock, robot, "12:00:20", "12:01:00", 10)
    assert len(diary_of(entry).visits["BOX1"]) == 1
    assert (old / "abc.jpg").exists()  # not lost: it moves another time
    assert ffmpeg.of("record") == []
    assert "cannot be used" in caplog.text
    (old / "abc.jpg").unlink()


# --- The form ----------------------------------------------------------------


@pytest.fixture
def camera_picture() -> Generator[AsyncMock]:
    with patch(
        "custom_components.poobots.subentry_flows.async_camera_image",
        AsyncMock(return_value=jpeg()),
    ) as mock:
        yield mock


@pytest.fixture
def source() -> Generator[AsyncMock]:
    with patch(
        "custom_components.poobots.subentry_flows.async_camera_source",
        AsyncMock(return_value=URL),
    ) as mock:
        yield mock


async def _to_details(hass: HomeAssistant, entry: Any, robot: Robot) -> dict[str, Any]:
    result = await _start(hass, entry, "litter_box", "BOX1")
    data = {"device_id": robot.device_id, "camera": CAMERA, "recogniser": "weight"}
    return await _step(hass, result, data)


async def test_the_form_takes_the_cameras_own_video(
    hass: HomeAssistant,
    ffmpeg: FakeFfmpeg,
    camera_picture: AsyncMock,
    source: AsyncMock,
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, box(robot, camera=CAMERA, video_url=URL))
    result = await _to_details(hass, entry, robot)
    assert _fields(result) == ["keep_pictures", "keep_videos"]
    assert _suggested(result) == {}

    ffmpeg.check = "fails"
    result = await _step(hass, result, {"keep_videos": True})
    assert (result["step_id"], result["errors"]) == ("details", {"keep_videos": "no_video"})
    ffmpeg.check = "ok"
    result = await _step(hass, result, {"keep_videos": True})
    assert result["step_id"] == "area"
    assert ffmpeg.of("check")[-1] == [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", URL,
        "-map", "0:v:0", "-frames:v", "1", "-f", "null", "-",
    ]  # fmt: skip
    result = await _step(hass, result, {"left": 0, "top": 0, "width": 100, "height": 100})
    assert result["reason"] == "reconfigure_successful"
    data = entry.subentries["BOX1"].data
    assert data["keep_videos"] is True
    assert "video_url" not in data  # not needed any more


async def test_the_form_asks_for_an_address_the_camera_does_not_tell(
    hass: HomeAssistant,
    ffmpeg: FakeFfmpeg,
    camera_picture: AsyncMock,
    source: AsyncMock,
) -> None:
    source.return_value = None
    robot = Robot(hass)
    entry = await async_setup_diary(hass, box(robot, camera=CAMERA, video_url=URL))
    result = await _to_details(hass, entry, robot)
    result = await _step(hass, result, {"keep_videos": True})
    assert result["step_id"] == "video"
    assert _suggested(result) == {"video_url": URL}

    result = await _step(hass, result, {"video_url": "file:///etc/passwd"})
    assert result["errors"] == {"video_url": "bad_address"}
    assert ffmpeg.calls == []
    for how in ("fails", "missing"):
        ffmpeg.check = how
        result = await _step(hass, result, {"video_url": URL})
        assert result["errors"] == {"video_url": "no_video"}
    ffmpeg.check = "hangs"
    with patch("custom_components.poobots.videos.OPEN_TIMEOUT_S", 0.01):
        result = await _step(hass, result, {"video_url": URL})
    assert result["errors"] == {"video_url": "no_video"}
    assert ffmpeg.processes[-1].killed

    ffmpeg.check = "ok"
    result = await _step(hass, result, {"video_url": f" {URL} "})
    assert result["step_id"] == "area"
    result = await _step(hass, result, {"left": 0, "top": 0, "width": 100, "height": 100})
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries["BOX1"].data["video_url"] == URL
    await drain(hass)
    assert diary_of(entry).boxes["BOX1"].keep_videos


async def test_videos_are_off_unless_asked_for(
    hass: HomeAssistant, camera_picture: AsyncMock, source: AsyncMock
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, box(robot, camera=CAMERA))
    assert diary_of(entry).watchers["BOX1"].videos is None
    result = await _to_details(hass, entry, robot)
    result = await _step(hass, result, {})
    assert result["step_id"] == "area"
    result = await _step(hass, result, {"left": 0, "top": 0, "width": 100, "height": 100})
    assert result["type"] is FlowResultType.ABORT
    assert entry.subentries["BOX1"].data["keep_videos"] is False
    source.assert_not_awaited()
