"""The diary: every litter box visit, who it was, and who hears about it.

It owns the visits of all litter boxes, keeps them in `.storage/poobots.diary`, works out
each cat's usual weight, tells the card (websocket subscribers) and the entities, and on a
box's first start reads what the recorder still has. `watcher.py` turns the robot's entities
into visits.
"""

from __future__ import annotations

import bisect
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
import itertools
import logging
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import (
    DOMAIN,
    NOBODY,
    RECOGNISER_WEIGHT,
    STORAGE_DIARY_KEY,
    STORAGE_VERSION,
    SUBENTRY_BOX,
    SUBENTRY_CAT,
    WHOLE_PICTURE,
)
from .roles import find_roles, number, pounds, timestamp
from .shelf import KEEP_DAYS, PICTURE, VIDEO, Shelf
from .visits import (
    Box,
    Cat,
    Visit,
    believable,
    cat_by_weight,
    now_ms,
    usual_weights,
)
from .watcher import RECOGNISER_ISSUE, Watcher

if TYPE_CHECKING:
    from .hub import PoobotsConfigEntry

_LOGGER = logging.getLogger(__name__)

DIARY_DAYS = 400
CARD_DAYS = 35
SERIES_DAYS = 365
IMPORT_DAYS = 14
SAVE_DELAY_S = 10
NAME_WITHIN_MS = 60_000


@dataclass(frozen=True, slots=True, eq=False)
class Subscriber:
    """A card listening to one box (`device_id`), or to the first one."""

    device_id: str | None
    send: Callable[[dict[str, Any]], None]


# Outlives the entry: subscribers hear from the next diary after a reload.
SUBSCRIBERS: HassKey[set[Subscriber]] = HassKey(f"{DOMAIN}_subscribers")


class Diary:
    """The visits of every litter box of the loaded entry."""

    def __init__(self, hass: HomeAssistant, entry: PoobotsConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        subentries = entry.subentries.values()
        self.cats = {
            sub.subentry_id: Cat.from_subentry(sub)
            for sub in subentries
            if sub.subentry_type == SUBENTRY_CAT
        }
        self.boxes = {
            sub.subentry_id: Box.from_subentry(sub)
            for sub in subentries
            if sub.subentry_type == SUBENTRY_BOX
        }
        self.visits: dict[str, list[Visit]] = {box_id: [] for box_id in self.boxes}
        self.watchers: dict[str, Watcher] = {}
        self.shelf = Shelf(hass)
        self.usual: dict[str, float | None] = usual_weights(self.cats.values(), ())
        self._since: dict[str, int] = {}
        self._new_boxes: set[str] = set()
        self._listeners: set[CALLBACK_TYPE] = set()
        self._visit_listeners: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_DIARY_KEY)
        self._persist = False
        self._changed_on_load = False

    # --- Loading and stopping ----------------------------------------------------

    async def async_load(self) -> None:
        """Read the stored visits. A diary that cannot be read is left alone, not replaced."""
        await self.shelf.async_load(self.boxes)
        try:
            data = await self._store.async_load() or {}
            for box_id in self.boxes:
                if (saved := data.get(box_id)) is None:
                    self._new_boxes.add(box_id)
                    continue
                # 0.7.0 rows had a 7th value: whether there was a picture.
                visits = [Visit(*row[:6]) for row in saved["visits"]]
                for visit in visits:
                    if visit.cat not in (None, NOBODY) and visit.cat not in self.cats:
                        visit.cat = visit.by = None  # that cat was removed
                        self._changed_on_load = True
                self.visits[box_id] = visits
                self._since[box_id] = saved["since"]
        except Exception:  # the diary must never stop the integration from loading
            _LOGGER.exception("The diary of litter box visits could not be read")
            return
        self._persist = True
        async_delete_issues(self.hass, keep=self.boxes)
        for box_id in data.keys() - self.boxes.keys():
            await self.shelf.async_delete_box(box_id)
            self._changed_on_load = True
        self.usual = self._work_out_usual()

    async def async_start(self) -> None:
        """Tell the cards, start watching the robots and look after old data."""
        for box_id, box in self.boxes.items():
            self.watchers[box_id] = Watcher(self, box)
        self.publish_all()
        for box_id, watcher in self.watchers.items():
            if box_id in self._new_boxes:
                # The recorder may still be busy starting: never hold up the setup.
                self.entry.async_create_background_task(
                    self.hass, self._async_first_start(box_id, watcher), "poobots first start"
                )
            else:
                watcher.async_start()
        self._unsubscribe += [
            async_track_time_change(self.hass, self._async_midnight, hour=0, minute=0, second=0),
            async_track_time_interval(self.hass, self._async_tidy, timedelta(days=1)),
        ]
        self.entry.async_create_background_task(self.hass, self._async_tidy(), "poobots tidy")
        if self._changed_on_load:
            self._schedule_save()

    async def _async_first_start(self, box_id: str, watcher: Watcher) -> None:
        try:
            await self._async_import(box_id)
        except Exception:  # without history the diary simply starts now
            _LOGGER.exception("Past visits could not be read from the recorder")
        self._since.setdefault(box_id, now_ms())
        self._new_boxes.discard(box_id)
        self._changed(box_id, None)
        self.publish_all()
        if box_id in self.watchers:  # not stopped meanwhile
            watcher.async_start(first=True)

    async def async_stop(self) -> None:
        """Finish pending visits and write the diary."""
        while self._unsubscribe:
            self._unsubscribe.pop()()
        watchers, self.watchers = self.watchers, {}
        for watcher in watchers.values():
            await watcher.async_stop()
        if self._persist:
            await self._store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            box_id: {"since": since, "visits": [visit.row() for visit in self.visits[box_id]]}
            for box_id, since in self._since.items()
        }

    def _schedule_save(self) -> None:
        if self._persist:
            self._store.async_delay_save(self._data, SAVE_DELAY_S)

    async def _async_tidy(self, _now: datetime | None = None) -> None:
        """Drop what is too old: visits after 400 days, pictures and videos after two weeks."""
        now = dt_util.utcnow()
        oldest = int((now - timedelta(days=DIARY_DAYS)).timestamp() * 1000)
        oldest_file = int((now - timedelta(days=KEEP_DAYS)).timestamp())
        changed = False
        for box_id, visits in self.visits.items():
            if visits and visits[0].at < oldest:
                del visits[: bisect.bisect_left(visits, oldest, key=lambda visit: visit.at)]
                self._since[box_id] = max(self._since.get(box_id, oldest), oldest)
                changed = True
        if await self.shelf.async_prune(oldest_file) or changed:
            self.usual = self._work_out_usual()
            self._schedule_save()
            self.publish_all()

    # --- Visits ------------------------------------------------------------------

    def box_for(self, device_id: str | None) -> Box | None:
        """The box of a robot's device, or the first box."""
        return next(
            (box for box in self.boxes.values() if not device_id or box.device_id == device_id),
            None,
        )

    def newest(self, box_id: str) -> Visit | None:
        visits = self.visits[box_id]
        return visits[-1] if visits else None

    def find(self, box_id: str, at: int, within_ms: int) -> Visit | None:
        """The visit that ended nearest to `at`, if it is near enough."""
        near = min(self.visits[box_id], key=lambda visit: abs(visit.at - at), default=None)
        return near if near and abs(near.at - at) <= within_ms else None

    @callback
    def record(self, box_id: str, visit: Visit, *, announce: bool) -> None:
        """A finished visit that now has its name (or is unclear)."""
        bisect.insort(self.visits[box_id], visit, key=lambda other: other.at)
        self._since.setdefault(box_id, visit.at)
        self._changed(box_id, visit)
        listener = self._visit_listeners.get(box_id)
        if announce and listener and visit.cat != NOBODY:
            cat = self.cats.get(visit.cat or "")
            listener(
                {
                    "cat": cat.name if cat else None,
                    "weight": visit.weight,
                    "duration": visit.seconds,
                    "recognised_by": visit.by,
                    "visit_id": visit.id,
                    "ended_at": dt_util.utc_from_timestamp(visit.at / 1000).isoformat(),
                }
            )

    @callback
    def name(self, box_id: str, visit: Visit, cat: str | None, by: str) -> None:
        """Someone says who it was; nothing automatic ever changes it again."""
        visit.cat, visit.by = cat, by
        self._changed(box_id, visit)

    @callback
    def name_visit(self, box_id: str, cat: str | None, by: str, at: int | None) -> bool:
        """Name the visit that ended at `at`, or else whoever is inside, or the latest one."""
        if at is None:
            watcher = self.watchers.get(box_id)
            if watcher and watcher.name_inside(cat, by):
                return True
            visit = self.newest(box_id)
        else:
            visit = self.find(box_id, at, NAME_WITHIN_MS)
        if visit is None:
            return False
        self.name(box_id, visit, cat, by)
        return True

    def _visit_dict(self, box_id: str, visit: Visit) -> dict[str, Any]:
        return visit.as_dict(
            picture=self.shelf.has(box_id, visit.id, PICTURE),
            video=self.shelf.has(box_id, visit.id, VIDEO),
        )

    @callback
    def video_added(self, box_id: str, visit: Visit, video: Path) -> None:
        self.shelf.added(box_id, video)
        if visit.cat != NOBODY:
            self.publish(box_id, {"type": "visit", "visit": self._visit_dict(box_id, visit)})

    @callback
    def cleaned(self, box_id: str, at: int) -> None:
        """A clean ended: every visit before it has been cleaned away."""
        changed = [v for v in self.visits[box_id] if v.cleaned is None and v.at <= at]
        if not changed:
            return
        for visit in changed:
            visit.cleaned = at
        self._schedule_save()
        oldest = now_ms() - CARD_DAYS * 86_400_000
        for visit in changed:
            if visit.cat != NOBODY and visit.at >= oldest:
                self.publish(box_id, {"type": "visit", "visit": self._visit_dict(box_id, visit)})

    def _work_out_usual(self) -> dict[str, float | None]:
        every = sorted(
            (visit for visits in self.visits.values() for visit in visits), key=lambda v: v.at
        )
        return usual_weights(self.cats.values(), every)

    @callback
    def _changed(self, box_id: str, visit: Visit | None) -> None:
        before, self.usual = self.usual, self._work_out_usual()
        self._schedule_save()
        if visit:
            if visit.cat == NOBODY:
                self.publish(box_id, {"type": "gone", "id": visit.id})
            else:
                self.publish(box_id, {"type": "visit", "visit": self._visit_dict(box_id, visit)})
        if self.usual != before:
            self.publish_all()
        for listener in list(self._listeners):
            listener()

    # --- Listening ---------------------------------------------------------------

    @callback
    def async_listen(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` whenever the cats' numbers may have changed."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def async_listen_visits(
        self, box_id: str, listener: Callable[[dict[str, Any]], None]
    ) -> CALLBACK_TYPE:
        self._visit_listeners[box_id] = listener

        @callback
        def _remove() -> None:
            self._visit_listeners.pop(box_id, None)

        return _remove

    @callback
    def _async_midnight(self, _now: datetime) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def publish(self, box_id: str, message: dict[str, Any]) -> None:
        for subscriber in list(self.hass.data.get(SUBSCRIBERS, ())):
            if (box := self.box_for(subscriber.device_id)) and box.id == box_id:
                subscriber.send(message)

    @callback
    def publish_all(self) -> None:
        for subscriber in list(self.hass.data.get(SUBSCRIBERS, ())):
            if box := self.box_for(subscriber.device_id):
                subscriber.send(self.everything(box))

    def everything(self, box: Box) -> dict[str, Any]:
        """The "all" message of the websocket subscription."""
        oldest = now_ms() - CARD_DAYS * 86_400_000
        watcher = self.watchers.get(box.id)
        return {
            "type": "all",
            "box": box.id,
            "device_id": box.device_id,
            "recogniser": box.recogniser,
            "camera": {
                "entity_id": box.camera,
                "area": None if box.area == WHOLE_PICTURE else dict(box.area),
            }
            if box.camera
            else None,
            "since": self._since.get(box.id),
            "cats": [
                {
                    "id": cat.id,
                    "name": cat.name,
                    "color": cat.color,
                    "picture": cat.picture,
                    "weight": self.usual[cat.id],
                    "looks": cat.looks,
                }
                for cat in self.cats.values()
            ],
            "visits": [
                self._visit_dict(box.id, visit)
                for visit in self.visits[box.id]
                if visit.at >= oldest and visit.cat != NOBODY
            ],
            "weights": self._weight_days(),
            "inside": watcher.inside() if watcher else None,
        }

    def _weight_days(self) -> dict[str, list[list[float]]]:
        """Per cat, the median weight of every day that has one."""
        oldest = now_ms() - SERIES_DAYS * 86_400_000
        days: dict[str, dict[float, list[float]]] = {key: {} for key in self.cats}
        for visits in self.visits.values():
            for visit in visits:
                if visit.cat in days and visit.weight is not None and visit.at >= oldest:
                    local = dt_util.as_local(dt_util.utc_from_timestamp(visit.at / 1000))
                    midnight = dt_util.start_of_local_day(local).timestamp() * 1000
                    days[visit.cat].setdefault(midnight, []).append(visit.weight)
        return {
            cat: [[int(day), round(median(weights), 2)] for day, weights in sorted(of.items())]
            for cat, of in days.items()
        }

    # --- What the cats' entities show --------------------------------------------

    def _visits_of(self, cat_id: str) -> Iterable[Visit]:
        for visits in self.visits.values():
            yield from (visit for visit in visits if visit.cat == cat_id)

    def last_visit_at(self, cat_id: str) -> datetime | None:
        at = max((visit.at for visit in self._visits_of(cat_id)), default=None)
        return None if at is None else dt_util.utc_from_timestamp(at / 1000)

    def visits_today(self, cat_id: str) -> int:
        midnight = dt_util.start_of_local_day().timestamp() * 1000
        return sum(1 for visit in self._visits_of(cat_id) if visit.at >= midnight)

    def last_weight(self, cat_id: str) -> float | None:
        """The newest weight that is believable for this cat."""
        usual = self.usual[cat_id]
        fitting = [
            visit
            for visit in self._visits_of(cat_id)
            if visit.weight is not None and believable(visit.weight, usual)
        ]
        return max(fitting, key=lambda visit: visit.at).weight if fitting else None

    def private_names(self) -> dict[str, str]:
        """Words that must never reach a report: the cats', boxes' and robots' names."""
        names = {box.name: "[litter box]" for box in self.boxes.values()}
        return names | {cat.name: "[cat]" for cat in self.cats.values()}

    def summary(self) -> list[dict[str, Any]]:
        """Numbers for diagnostics and the support report: no names, pictures or ids."""
        result = []
        for box_id, box in self.boxes.items():
            named: dict[str, int] = {}
            for visit in self.visits[box_id]:
                named[visit.by or "unclear"] = named.get(visit.by or "unclear", 0) + 1
            watcher = self.watchers.get(box_id)
            result.append(
                {
                    "recogniser": box.recogniser,
                    "camera": box.camera is not None,
                    "keeps_pictures": box.keep_pictures,
                    "keeps_videos": box.keep_videos,
                    "videos": self.shelf.videos(box_id),
                    "failed_recordings": watcher.videos.failures if watcher and watcher.videos else 0,
                    "failed_looks_in_a_row": watcher.failures if watcher else 0,
                    "robot_entities": sorted(watcher.roles) if watcher else [],
                    "visits_named_by": named,
                }
            )
        return result

    # --- Import from the recorder ------------------------------------------------

    async def _async_import(self, box_id: str) -> None:
        """Take over what the recorder still has, once, named by weight only."""
        roles = find_roles(self.hass, self.boxes[box_id].device_id)
        if "last_visit" not in roles or "recorder" not in self.hass.config.components:
            return
        from homeassistant.components.recorder import history
        from homeassistant.helpers.recorder import get_instance

        instance = get_instance(self.hass)
        if not await instance.async_db_ready:
            return
        start = dt_util.utcnow() - timedelta(days=IMPORT_DAYS)
        wanted = {
            role: entity_id
            for role, entity_id in roles.items()
            if role not in ("inside", "status_code", "cat_weight", "status")
        }

        def _read() -> dict[str, list[State]]:
            return {
                role: history.state_changes_during_period(
                    self.hass, start, entity_id=entity_id
                ).get(entity_id, [])
                for role, entity_id in wanted.items()
            }

        states = await instance.async_add_executor_job(_read)
        visits = _visits_from_history(states)
        usual = usual_weights(self.cats.values(), ())
        for visit in visits:
            if cat := cat_by_weight(usual, visit.weight):
                visit.cat, visit.by = cat, RECOGNISER_WEIGHT
        oldest = [state.last_updated for state in states["last_visit"][:1]]
        oldest += [dt_util.utc_from_timestamp(visit.at / 1000) for visit in visits[:1]]
        if oldest:
            self._since[box_id] = int(min(oldest).timestamp() * 1000)
        self.visits[box_id] = visits


@callback
def async_delete_issues(hass: HomeAssistant, keep: Iterable[str] = ()) -> None:
    """Remove the repair issues of recognisers of litter boxes that are gone."""
    kept = {RECOGNISER_ISSUE + box_id for box_id in keep}
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(RECOGNISER_ISSUE) and issue_id not in kept:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def _value_at(states: list[State], until: datetime) -> State | None:
    """What an entity said at a moment: its last change up to then."""
    index = bisect.bisect_right(states, until, key=lambda state: state.last_updated)
    return states[index - 1] if index else None


def _visits_from_history(states: Mapping[str, list[State]]) -> list[Visit]:
    """Visits and cleans out of recorded states, the way the watcher reads them live."""
    weights = states.get("visit_weight", [])
    durations = states.get("visit_seconds", [])
    results = states.get("last_cycle_result", [])
    settle = timedelta(seconds=2)
    told = [(state, when) for state in states["last_visit"] if (when := timestamp(state))]
    found: dict[int, Visit] = {}
    for index, (state, left) in enumerate(told):
        at = int(left.timestamp() * 1000)
        if any(abs(at - other) <= 1000 for other in found):
            continue  # after a restart the last one is told again
        until = state.last_updated + settle
        if index + 1 < len(told):
            until = min(until, told[index + 1][0].last_updated - timedelta(microseconds=1))
        seconds = number(_value_at(durations, until))
        found[at] = Visit(
            at=at,
            seconds=None if seconds is None else round(seconds),
            weight=pounds(_value_at(weights, until)),
            cat=None,
            by=None,
        )
    if "last_cycle" in states:
        cleans = []
        for state in states["last_cycle"]:
            ended = timestamp(state)
            result = _value_at(results, state.last_updated + settle)
            if ended and (result is None or result.state != "Stopped early"):
                cleans.append(int(ended.timestamp() * 1000))
    else:
        counts = [
            (count, state)
            for state in states.get("clean_cycles", [])
            if (count := number(state)) is not None
        ]
        cleans = [
            int(state.last_updated.timestamp() * 1000)
            for (before, _), (count, state) in itertools.pairwise(counts)
            if count > before
        ]
    cleans.sort()
    visits = [found[at] for at in sorted(found)]
    for visit in visits:
        index = bisect.bisect_left(cleans, visit.at)
        visit.cleaned = cleans[index] if index < len(cleans) else None
    return visits
