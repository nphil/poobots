"""A video of each visit: record the camera's stream while somebody is in, then cut it.

Recording only copies the stream (no decoding) into a `.ts` file next to the videos. When
the diary has written the visit and the recording is over, the visit's part is cut out,
cropped to the litter box and encoded.

The end of the recording is the clock: a camera server may send older video first. That is why
nothing is cut out of a file that still grows: ffmpeg needs seconds to open it, and by then its
end is another one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import re
import shutil
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .shelf import VIDEO
from .visits import Box, Visit

if TYPE_CHECKING:
    from .diary import Diary

_LOGGER = logging.getLogger(__name__)

# Allowed for a typed video address
SCHEMES = {"rtsp": True, "rtsps": True, "rtmp": True, "http": True, "https": True}
SOURCE_TIMEOUT_S = 10
OPEN_TIMEOUT_S = 30  # opens in 1 to 4 s, but is slow while Home Assistant starts
MAX_RECORD_S = 900
AFTER_LEFT_S = 35  # somebody back within 30 s is the same visit
KEEP_RECORDING_S = 180
END_TIMEOUT_S = 5
PAD_S = 5
LEAD_S = 20  # longer than any camera waits between two full pictures
MAX_VIDEO_S = 600
CUT_TIMEOUT_S = 300
MIN_FREE_BYTES = 2 * 1024**3
_LENGTH = re.compile(rb"Duration: (\d+):(\d+):([\d.]+)")


def _now() -> float:
    return dt_util.utcnow().timestamp()


async def async_start_process(
    args: list[str], stderr: int = asyncio.subprocess.DEVNULL
) -> asyncio.subprocess.Process:
    """Start a program, never through a shell. What it prints may hold the address: drop it."""
    null = asyncio.subprocess.DEVNULL
    return await asyncio.create_subprocess_exec(*args, stdin=null, stdout=null, stderr=stderr)


async def async_camera_source(hass: HomeAssistant, entity_id: str) -> str | None:
    """The address of the camera's video, when Home Assistant knows it."""
    from homeassistant.components import camera  # heavy, and only there with a camera

    try:
        async with asyncio.timeout(SOURCE_TIMEOUT_S):
            return await camera.async_get_stream_source(hass, entity_id)
    except Exception as err:  # noqa: BLE001 - any camera integration may fail in any way
        _LOGGER.debug("The camera gave no video address (%s)", type(err).__name__)
        return None


def _ffmpeg(hass: HomeAssistant) -> str:
    if "ffmpeg" in hass.config.components:
        from homeassistant.components.ffmpeg import get_ffmpeg_manager

        return get_ffmpeg_manager(hass).binary
    return "ffmpeg"


def _input(url: str) -> list[str]:
    tcp = ["-rtsp_transport", "tcp"] if urlsplit(url).scheme.lower() in ("rtsp", "rtsps") else []
    return [*tcp, "-i", url]


async def _async_finished(process: asyncio.subprocess.Process, seconds: float) -> int:
    """Wait for a program; kill it when it takes too long or nobody wants it any more."""
    try:
        async with asyncio.timeout(seconds):
            return await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def async_video_opens(hass: HomeAssistant, url: str) -> bool:
    """Whether one frame of the video can be decoded."""
    args = [_ffmpeg(hass), "-nostdin", "-loglevel", "error", *_input(url)]
    args += ["-map", "0:v:0", "-frames:v", "1", "-f", "null", "-"]
    try:
        return await _async_finished(await async_start_process(args), OPEN_TIMEOUT_S) == 0
    except (OSError, TimeoutError):
        return False


@dataclass(slots=True, eq=False)
class Recording:
    path: Path
    asked: float  # when somebody stepped in
    started: float | None = None
    ended: float | None = None
    over: asyncio.Event = field(default_factory=asyncio.Event)
    stopping: bool = False
    process: asyncio.subprocess.Process | None = None


class BoxVideos:
    """The recordings of one litter box."""

    def __init__(self, diary: Diary, box: Box) -> None:
        self.diary = diary
        self.hass = diary.hass
        self.box = box
        self.failures = 0
        self._current: Recording | None = None
        self._recordings: list[Recording] = []  # those whose file is still there
        self._number = 0
        self._tasks: set[asyncio.Task[None]] = set()
        self._cutting = asyncio.Lock()  # one cut at a time, and no delete during one
        self._stop_later: CALLBACK_TYPE | None = None
        self._closed = False

    def _run(self, job: Coroutine[Any, Any, None]) -> None:
        task = self.diary.entry.async_create_background_task(self.hass, job, "poobots video")
        if not task.done():
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def _failed(self, why: str) -> None:
        """One line, without the address: the log goes into the support report."""
        self.failures += 1
        _LOGGER.warning("No video of a litter box visit: %s", why)

    async def async_stop(self) -> None:
        """Kill ffmpeg and delete the recordings; cuts not yet done are given up."""
        self._closed = True
        self._cancel_stop()
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.diary.shelf.async_clear_leftovers(self.box.id)

    # --- Recording ---------------------------------------------------------------

    @callback
    def async_entered(self) -> None:
        """Somebody is in the box: record, unless that is already going on."""
        self._cancel_stop()
        current = self._current
        if self._closed or (current and current.ended is None and not current.stopping):
            return
        self._number += 1
        path = self.diary.shelf.folder(self.box.id) / f"raw-{self._number}.ts"
        self._current = recording = Recording(path, _now())
        self._recordings.append(recording)
        self._run(self._async_record(recording))

    @callback
    def async_left(self) -> None:
        if self._current and not self._stop_later and not self._closed:
            self._stop_later = async_call_later(self.hass, AFTER_LEFT_S, self._async_stop_due)

    @callback
    def _cancel_stop(self) -> None:
        if self._stop_later:
            self._stop_later()
            self._stop_later = None

    @callback
    def _async_stop_due(self, _now_at: object) -> None:
        self._stop_later = None
        if (recording := self._current) is None:
            return
        self._current = None
        recording.stopping = True
        if recording.process:
            self._run(self._async_end(recording.process))

    async def _async_end(self, process: asyncio.subprocess.Process) -> None:
        """Ask ffmpeg to stop; kill it when it does not."""
        if process.returncode is None:
            process.terminate()
        try:
            await _async_finished(process, END_TIMEOUT_S)
        except TimeoutError:
            _LOGGER.debug("ffmpeg had to be killed")

    async def _async_record(self, recording: Recording) -> None:
        try:
            await self._async_capture(recording)
        except Exception as err:  # noqa: BLE001 - a video is never worth an error
            self._failed(type(err).__name__)
        recording.ended = _now()
        recording.over.set()
        await asyncio.sleep(KEEP_RECORDING_S)
        async with self._cutting:
            self._recordings.remove(recording)
            try:
                await self.hass.async_add_executor_job(recording.path.unlink, True)
            except OSError as err:
                _LOGGER.warning("A recording could not be deleted: %s", err)

    def _free_bytes(self) -> int:
        folder = self.diary.shelf.folder(self.box.id)
        folder.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(folder).free

    async def _async_capture(self, recording: Recording) -> None:
        url = self.box.video_url or await async_camera_source(self.hass, self.box.camera or "")
        if not url:
            self._failed("the camera gives no video address")
            return
        if await self.hass.async_add_executor_job(self._free_bytes) < MIN_FREE_BYTES:
            self._failed("less than 2 GB are free on the disk")
            return
        if recording.stopping:
            return
        args = [_ffmpeg(self.hass), "-nostdin", "-loglevel", "error", *_input(url)]
        args += ["-map", "0:v:0", "-c", "copy", "-flush_packets", "1", "-t", str(MAX_RECORD_S)]
        args += ["-f", "mpegts", str(recording.path)]
        process = await async_start_process(args)
        recording.process, recording.started = process, _now()
        if recording.stopping:
            await self._async_end(process)
        try:
            code = await process.wait()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if code and not recording.stopping:
            self._failed(f"ffmpeg stopped recording with code {code}")

    # --- Cutting -----------------------------------------------------------------

    @callback
    def async_cut(self, visit: Visit) -> None:
        """Make the video of a visit out of the recording that covers its end."""
        end = visit.at / 1000
        for recording in reversed(self._recordings):
            if recording.asked <= end and (recording.ended is None or end <= recording.ended):
                if not self._closed:
                    self._run(self._async_cut(visit, recording))
                return

    async def _async_cut(self, visit: Visit, recording: Recording) -> None:
        video = self.diary.shelf.path(self.box.id, visit.id, VIDEO)
        partial = video.with_name(f"{visit.id}.tmp{VIDEO}")
        await recording.over.wait()
        async with self._cutting:
            if recording.started is None or recording.ended is None:
                return  # it never recorded, and that was said already
            try:
                first = recording.ended - await self._async_length(recording.path)
                stop = visit.at / 1000 + PAD_S
                start = first
                if visit.seconds is not None:
                    start = visit.at / 1000 - visit.seconds - PAD_S
                start = max(start, first, stop - MAX_VIDEO_S)
                await self._async_encode(recording.path, partial, start - first, stop - start)
                await self.hass.async_add_executor_job(os.replace, partial, video)
            except TimeoutError:
                self._failed("cutting took too long")
            except ChildProcessError as err:
                self._failed(str(err))
            except Exception as err:  # noqa: BLE001 - a video is never worth an error
                self._failed(type(err).__name__)
            else:
                self.diary.video_added(self.box.id, visit, video)
                return
            await self.hass.async_add_executor_job(partial.unlink, True)

    async def _async_length(self, source: Path) -> float:
        """How many seconds of video a recording holds."""
        args = [_ffmpeg(self.hass), "-nostdin", "-hide_banner", "-i", str(source)]
        process = await async_start_process(args, asyncio.subprocess.PIPE)
        assert process.stderr
        said, _ = await asyncio.gather(
            process.stderr.read(), _async_finished(process, CUT_TIMEOUT_S)
        )
        if not (found := _LENGTH.search(said)):
            raise ChildProcessError("nothing was recorded")
        hours, minutes, seconds = found.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)

    async def _async_encode(self, source: Path, target: Path, begin: float, length: float) -> None:
        """`length` seconds of `source`, from its second `begin` on."""
        area = {key: value / 100 for key, value in self.box.area.items()}
        crop = "crop=iw*{width:g}:ih*{height:g}:iw*{left:g}:ih*{top:g}".format(**area)
        scale = (
            "scale=w='min(960,iw)':h='min(960,ih)':force_original_aspect_ratio=decrease"
            ":force_divisible_by=2"
        )
        args = ["nice", "-n", "10", _ffmpeg(self.hass), "-nostdin", "-loglevel", "error"]
        # After a jump, pictures come only from the next full one on: jump short of the start
        # and drop what is before it.
        if (jump := begin - LEAD_S) > 0:
            args += ["-ss", f"{jump:.3f}"]
            begin = LEAD_S
        args += ["-i", str(source), "-ss", f"{begin:.3f}", "-t", f"{length:.3f}"]
        args += ["-map", "0:v:0", "-vf", f"{crop},{scale},fps=15"]
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-pix_fmt", "yuv420p"]
        args += ["-threads", "2", "-an", "-movflags", "+faststart", "-y", str(target)]
        if code := await _async_finished(await async_start_process(args), CUT_TIMEOUT_S):
            raise ChildProcessError(f"ffmpeg ended with code {code}")
