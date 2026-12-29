"""The files of visits: `<media dir>/poobots/<box id>/<visit id>.jpg` and `.mp4`.

The files are the truth, the diary stores no flags: what lies there is listed when the
integration loads, so a file put there by hand counts too. It is the media folder because
Home Assistant's backups leave that out unless asked.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
import logging
import os
from pathlib import Path
import shutil

from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

KEEP_DAYS = 14
PICTURE = ".jpg"
VIDEO = ".mp4"
_KINDS = {PICTURE: True, VIDEO: True}


def _visit_files(folder: Path) -> Iterator[Path]:
    """Pictures and videos, not half-written files or recordings."""
    for path in folder.glob("*"):
        if path.suffix in _KINDS and path.stem.isascii() and path.stem.isalnum():
            yield path


class Shelf:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        media = hass.config.media_dirs
        base = media.get("local") or next(iter(media.values()), None) or hass.config.path("media")
        self.root = Path(base, DOMAIN)
        self._old = Path(hass.config.path(".storage", DOMAIN))  # pictures of 0.7.0
        self._files: dict[str, set[str]] = {}

    def folder(self, box_id: str) -> Path:
        return self.root / box_id

    def path(self, box_id: str, visit_id: str, kind: str) -> Path:
        return self.folder(box_id) / f"{visit_id}{kind}"

    def has(self, box_id: str, visit_id: str, kind: str) -> bool:
        return f"{visit_id}{kind}" in self._files.get(box_id, ())

    def added(self, box_id: str, path: Path) -> None:
        self._files.setdefault(box_id, set()).add(path.name)

    def videos(self, box_id: str) -> int:
        return sum(name.endswith(VIDEO) for name in self._files.get(box_id, ()))

    async def async_load(self, box_ids: Iterable[str]) -> None:
        """Take over old pictures, clear what was left half done and list what is there."""
        boxes = list(box_ids)

        def _load() -> None:
            self._move_old()
            for box_id in boxes:
                self.folder(box_id).mkdir(parents=True, exist_ok=True)
                self._clear_leftovers(box_id)
                self._files[box_id] = {path.name for path in _visit_files(self.folder(box_id))}

        try:
            await self.hass.async_add_executor_job(_load)
        except OSError as err:
            _LOGGER.warning("The folder of visit pictures and videos cannot be used: %s", err)

    def _move_old(self) -> None:
        old = self._old / "visits"
        if not old.is_dir():
            return
        try:
            for path in old.glob(f"*/*{PICTURE}"):
                target = self.path(path.parent.name, path.stem, PICTURE)
                target.parent.mkdir(parents=True, exist_ok=True)
                partial = target.with_suffix(".tmp")
                shutil.copyfile(path, partial)
                os.replace(partial, target)
                path.unlink()
        except OSError as err:  # the rest moves another time
            _LOGGER.warning("Old visit pictures could not be moved: %s", err)
            return
        shutil.rmtree(self._old, ignore_errors=True)

    def _clear_leftovers(self, box_id: str) -> None:
        for pattern in ("*.ts", "*.tmp*"):
            for path in self.folder(box_id).glob(pattern):
                path.unlink(missing_ok=True)

    async def async_clear_leftovers(self, box_id: str) -> None:
        try:
            await self.hass.async_add_executor_job(self._clear_leftovers, box_id)
        except OSError as err:
            _LOGGER.warning("Unfinished recordings could not be deleted: %s", err)

    async def async_save_picture(self, box_id: str, visit_id: str, content: bytes) -> None:
        path = self.path(box_id, visit_id, PICTURE)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".tmp")
            partial.write_bytes(content)
            os.replace(partial, path)

        try:
            await self.hass.async_add_executor_job(_write)
        except OSError as err:
            _LOGGER.warning("A visit's picture could not be saved: %s", err)
            return
        self.added(box_id, path)

    async def async_prune(self, older_than_s: int) -> bool:
        """Delete what is from before `older_than_s`; True when something was."""

        def _prune() -> list[Path]:
            old = [p for p in _visit_files_of(self.root) if int(p.stem, 36) < older_than_s]
            for path in old:
                path.unlink(missing_ok=True)
            return old

        try:
            removed = await self.hass.async_add_executor_job(_prune)
        except OSError as err:
            _LOGGER.warning("Old visit pictures and videos could not be deleted: %s", err)
            return False
        for path in removed:
            self._files.get(path.parent.name, set()).discard(path.name)
        return bool(removed)

    async def async_delete_box(self, box_id: str) -> None:
        self._files.pop(box_id, None)
        await self.hass.async_add_executor_job(shutil.rmtree, self.folder(box_id), True)

    async def async_delete_all(self) -> None:
        self._files.clear()
        for folder in (self.root, self._old):
            await self.hass.async_add_executor_job(shutil.rmtree, folder, True)


def _visit_files_of(root: Path) -> Iterator[Path]:
    for folder in root.glob("*"):
        yield from _visit_files(folder)
