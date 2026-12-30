"""The diary: every litter box visit, who it was, and who hears about it.

It owns the visits, cleans and faults of all litter boxes, keeps them in
`.storage/poobots.diary`, works out each cat's usual weight and habits, tells the card
(websocket subscribers) and the entities, and on a box's first start reads what the recorder
still has. `watcher.py` turns the robot's entities into visits, cleans and faults.
"""

from __future__ import annotations

import bisect
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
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

from .cleans import (
    KEEP_CLEANS_DAYS,
    STOPPED,
    Clean,
    Fault,
    add_clean,
    cleans_from_history,
    cleans_message,
    fault_role,
    faults_from_history,
    trouble,
    value_at,
)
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
from .habits import evaluate, everybody
from .roles import find_roles, known, number, pounds, timestamp
from .shelf import KEEP_DAYS, PICTURE, VIDEO, Shelf
from .visits import (
    Box,
    Cat,
    Entrance,
    Visit,
    believable,
    cat_by_weight,
    now_ms,
    usual_weights,
)
from .watcher import RECOGNISER_ISSUE, WINDOW_S, Watcher

if TYPE_CHECKING:
    from .hub import PoobotsConfigEntry

_LOGGER = logging.getLogger(__name__)

DIARY_DAYS = 400
CARD_DAYS = 35
SERIES_DAYS = 365
IMPORT_DAYS = 14
SAVE_DELAY_S = 10
NAME_WITHIN_MS = 60_000
CHECK_EVERY = timedelta(minutes=5)
# Longer without sight of a box than this and staying away is counted anew.
GAP_MS = 30 * 60_000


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
        self.cleans: dict[str, list[Clean]] = {box_id: [] for box_id in self.boxes}
        self.faults: dict[str, list[Fault]] = {box_id: [] for box_id in self.boxes}
        self.trouble: dict[str, dict[str, Any] | None] = dict.fromkeys(self.boxes)
        self._usable: dict[str, list[int]] = {}  # in sight since, last seen
        self._since: dict[str, int] = {}
        self._new_boxes: set[str] = set()
        self._imported: set[str] = set()  # boxes whose cleans are all there
        self._listeners: set[CALLBACK_TYPE] = set()
        self._visit_listeners: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_DIARY_KEY)
        self._persist = False
        self._changed_on_load = False
        self.habits = self._work_out_habits()
        self._robot_told: dict[str, dict[str, Any]] = {}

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
                if "cleans" in saved:  # not there before 0.9.0
                    self.cleans[box_id] = [Clean(*row) for row in saved["cleans"]]
                    self.faults[box_id] = [Fault(*row) for row in saved["faults"]]
                    self._imported.add(box_id)
                if "usable" in saved:
                    self._usable[box_id] = saved["usable"]
        except Exception:  # the diary must never stop the integration from loading
            _LOGGER.exception("The diary of litter box visits could not be read")
            return
        self._persist = True
        async_delete_issues(self.hass, keep=self.boxes)
        for box_id in data.keys() - self.boxes.keys():
            await self.shelf.async_delete_box(box_id)
            self._changed_on_load = True
        self.usual = self._work_out_usual()
        self.habits = self._work_out_habits()
        for box_id in self.boxes:
            self.trouble[box_id] = trouble(self.cleans[box_id], self.faults[box_id])
            self._robot_told[box_id] = self._robot(box_id)

    async def async_start(self) -> None:
        """Tell the cards, start watching the robots and look after old data."""
        for box_id, box in self.boxes.items():
            self.watchers[box_id] = Watcher(self, box)
        self.publish_all()
        for box_id, watcher in self.watchers.items():
            if box_id in self._new_boxes or box_id not in self._imported:
                # The recorder may still be busy starting: never hold up the setup.
                self.entry.async_create_background_task(
                    self.hass, self._async_first_start(box_id, watcher), "poobots first start"
                )
            else:
                watcher.async_start()
        self._unsubscribe += [
            async_track_time_change(self.hass, self._async_midnight, hour=0, minute=0, second=0),
            async_track_time_interval(self.hass, self._async_tidy, timedelta(days=1)),
            async_track_time_interval(self.hass, self._async_check, CHECK_EVERY),
        ]
        self._async_check()
        self.entry.async_create_background_task(self.hass, self._async_tidy(), "poobots tidy")
        if self._changed_on_load:
            self._schedule_save()

    async def _async_first_start(self, box_id: str, watcher: Watcher) -> None:
        """Take over what the recorder has and only then start watching."""
        first = box_id in self._new_boxes  # else: a diary from before cleans were kept
        if first:
            try:
                await self._async_import(box_id)
            except Exception:  # without history the diary simply starts now
                _LOGGER.exception("Past visits could not be read from the recorder")
            self._since.setdefault(box_id, now_ms())
            self._new_boxes.discard(box_id)
        try:
            await self._async_import_robot(box_id)
        except Exception:
            _LOGGER.exception("Past cleans could not be read from the recorder")
        self._imported.add(box_id)
        self._changed(box_id, None)
        self.robot_changed(box_id)
        self.publish_all()
        if box_id in self.watchers:  # not stopped meanwhile
            watcher.async_start(first=first)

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
        data: dict[str, Any] = {}
        for box_id, since in self._since.items():
            box = data[box_id] = {
                "since": since,
                "visits": [visit.row() for visit in self.visits[box_id]],
            }
            if box_id in self._imported:
                box["cleans"] = [clean.row() for clean in self.cleans[box_id]]
                box["faults"] = [fault.row() for fault in self.faults[box_id]]
            if usable := self._usable.get(box_id):
                box["usable"] = usable
        return data

    def _schedule_save(self) -> None:
        if self._persist:
            self._store.async_delay_save(self._data, SAVE_DELAY_S)

    async def _async_tidy(self, _now: datetime | None = None) -> None:
        """Drop what is too old: visits after 400 days, cleans and faults after 60,
        pictures and videos after two weeks.
        """
        now = dt_util.utcnow()
        oldest = int((now - timedelta(days=DIARY_DAYS)).timestamp() * 1000)
        oldest_file = int((now - timedelta(days=KEEP_DAYS)).timestamp())
        changed = False
        for box_id, visits in self.visits.items():
            if visits and visits[0].at < oldest:
                del visits[: bisect.bisect_left(visits, oldest, key=lambda visit: visit.at)]
                self._since[box_id] = max(self._since.get(box_id, oldest), oldest)
                changed = True
        oldest_clean = int((now - timedelta(days=KEEP_CLEANS_DAYS)).timestamp() * 1000)
        for box_id in self.boxes:
            for entries in (self.cleans[box_id], self.faults[box_id]):
                if entries and entries[0].at < oldest_clean:
                    del entries[: bisect.bisect_left(entries, oldest_clean, key=lambda e: e.at)]
                    self.robot_changed(box_id)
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
        self._evaluate()
        if self.usual != before:
            self.publish_all()
        self._notify()

    # --- Habits, cleans and faults -----------------------------------------------

    def _work_out_habits(self) -> dict[str, dict[str, Any]]:
        """Every cat's over all boxes, and under "" everybody's."""
        now = now_ms()
        visits = sorted(
            (
                (visit.at, visit.cat)
                for box in self.visits.values()
                for visit in box
                if visit.cat != NOBODY
            ),
            key=lambda visit: visit[0],
        )
        unclear = [at for at, cat in visits if cat is None]
        # Days are only compared once every box was already writing its diary.
        since = max(self._since.values(), default=None)
        seen = [self._usable.get(box_id) for box_id in self.boxes]
        usable_since = None
        if seen and all(pair and now - pair[1] <= GAP_MS for pair in seen):
            usable_since = max(pair[0] for pair in seen if pair)
        habits = {
            cat_id: evaluate(
                [at for at, cat in visits if cat == cat_id], unclear, since, usable_since, now
            )
            for cat_id in self.cats
        }
        habits[""] = everybody([at for at, _cat in visits], since, now)
        return habits

    @callback
    def _evaluate(self) -> bool:
        """Look at the habits again and tell the cards if they changed."""
        habits = self._work_out_habits()
        if habits == self.habits:
            return False
        self.habits = habits
        for subscriber in list(self.hass.data.get(SUBSCRIBERS, ())):
            if self.box_for(subscriber.device_id):
                subscriber.send({"type": "habits", "habits": habits})
        return True

    @callback
    def _async_check(self, _now: datetime | None = None) -> None:
        """Note which boxes are in sight, and what time alone has changed."""
        now = now_ms()
        for box_id, watcher in self.watchers.items():
            if watcher.usable():
                pair = self._usable.get(box_id)
                since = pair[0] if pair and now - pair[1] <= GAP_MS else now
                self._usable[box_id] = [since, now]
        if self._evaluate():
            self._notify()

    def _robot(self, box_id: str) -> dict[str, Any]:
        """A box's cleans and faults, as the card gets them."""
        oldest = now_ms() - CARD_DAYS * 86_400_000
        faults = self.faults[box_id]
        return {
            "cleans": cleans_message(self.cleans[box_id], faults, oldest),
            "trouble": self.trouble[box_id],
            "faults": [asdict(fault) for fault in faults if fault.at >= oldest],
        }

    @callback
    def record_clean(self, box_id: str, clean: Clean) -> None:
        if add_clean(self.cleans[box_id], clean):
            self.robot_changed(box_id)

    @callback
    def robot_changed(self, box_id: str) -> None:
        """A clean ended, or a fault began or ended."""
        self.trouble[box_id] = trouble(self.cleans[box_id], self.faults[box_id])
        self._schedule_save()
        told = self._robot(box_id)
        if told == self._robot_told.get(box_id):
            return
        self._robot_told[box_id] = told
        self.publish(box_id, {"type": "robot", **told})
        self._notify()

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # --- Listening ---------------------------------------------------------------

    @callback
    def async_listen(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call `listener` whenever what an entity shows may have changed."""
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
        self._notify()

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
            "habits": self.habits,
            **self._robot(box.id),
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
        alarms = Counter(
            habit["alarm"]["reason"] for habit in self.habits.values() if habit["alarm"]
        )
        for box_id, box in self.boxes.items():
            found = self.trouble[box_id]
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
                    "cleans": len(self.cleans[box_id]),
                    "faults": dict(Counter(fault.kind for fault in self.faults[box_id])),
                    "trouble": {key: found[key] for key in ("kind", "cleans", "of")}
                    if found
                    else None,
                    "alarms": dict(alarms),
                }
            )
        return result

    # --- Import from the recorder ------------------------------------------------

    async def _async_history(
        self, entities: Mapping[str, str]
    ) -> dict[str, list[State]] | None:
        """What the recorder still has of these entities, by role. None without a recorder."""
        if "recorder" not in self.hass.config.components:
            return None
        from homeassistant.components.recorder import history
        from homeassistant.helpers.recorder import get_instance

        instance = get_instance(self.hass)
        if not await instance.async_db_ready:
            return None
        start = dt_util.utcnow() - timedelta(days=IMPORT_DAYS)

        def _read() -> dict[str, list[State]]:
            return {
                role: history.state_changes_during_period(
                    self.hass, start, entity_id=entity_id
                ).get(entity_id, [])
                for role, entity_id in entities.items()
            }

        return await instance.async_add_executor_job(_read)

    async def _async_import(self, box_id: str) -> None:
        """Take over the visits the recorder still has, once, named by weight only."""
        roles = find_roles(self.hass, self.boxes[box_id].device_id)
        if "last_visit" not in roles:
            return
        wanted = (
            "last_visit",
            "visit_weight",
            "visit_seconds",
            "entrance",
            "last_cycle",
            "last_cycle_result",
            "clean_cycles",
        )
        states = await self._async_history({r: roles[r] for r in wanted if r in roles})
        if states is None:
            return
        visits = _visits_from_history(states)
        usual = usual_weights(self.cats.values(), ())
        for visit in visits:
            if visit.cat is None and (cat := cat_by_weight(usual, visit.weight)):
                visit.cat, visit.by = cat, RECOGNISER_WEIGHT
        oldest = [state.last_updated for state in states["last_visit"][:1]]
        oldest += [dt_util.utc_from_timestamp(visit.at / 1000) for visit in visits[:1]]
        if oldest:
            self._since[box_id] = int(min(oldest).timestamp() * 1000)
        self.visits[box_id] = visits

    async def _async_import_robot(self, box_id: str) -> None:
        """Take over the cleans and faults the recorder still has, once."""
        roles = find_roles(self.hass, self.boxes[box_id].device_id)
        fault = fault_role(roles)
        wanted = (
            "last_cycle",
            "last_cycle_result",
            "last_cycle_seconds",
            "last_cycle_peak",
            "clean_cycles",
            fault,
        )
        states = await self._async_history({r: roles[r] for r in wanted if r and r in roles})
        if states is None:
            return
        self.cleans[box_id] = cleans_from_history(states)
        if fault:
            self.faults[box_id] = faults_from_history(fault, states[fault])


@callback
def async_delete_issues(hass: HomeAssistant, keep: Iterable[str] = ()) -> None:
    """Remove the repair issues of recognisers of litter boxes that are gone."""
    kept = {RECOGNISER_ISSUE + box_id for box_id in keep}
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(RECOGNISER_ISSUE) and issue_id not in kept:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


def _visits_from_history(states: Mapping[str, list[State]]) -> list[Visit]:
    """Visits and cleans out of recorded states, the way the watcher reads them live."""
    weights = states.get("visit_weight", [])
    durations = states.get("visit_seconds", [])
    settle = timedelta(seconds=2)
    entrance, unheard = Entrance(), deque(states.get("entrance", ()))
    told = [(state, when) for state in states["last_visit"] if (when := timestamp(state))]
    found: dict[int, Visit] = {}
    for index, (state, left) in enumerate(told):
        at = int(left.timestamp() * 1000)
        if any(abs(at - other) <= 1000 for other in found):
            continue  # after a restart the last one is told again
        until = state.last_updated + settle
        if index + 1 < len(told):
            until = min(until, told[index + 1][0].last_updated - timedelta(microseconds=1))
        seconds = number(value_at(durations, until))
        while unheard and unheard[0].last_updated <= state.last_updated:
            said = unheard.popleft()
            entrance.heard(known(said), said.last_updated.timestamp())
        end = left.timestamp()
        looked_in = seconds is not None and entrance.only_looked_in(
            end - seconds - WINDOW_S, end + WINDOW_S
        )
        found[at] = Visit(
            at=at,
            seconds=None if seconds is None else round(seconds),
            weight=pounds(value_at(weights, until)),
            cat=NOBODY if looked_in else None,
            by=None,
        )
    cleans = [clean.at for clean in cleans_from_history(states) if clean.result != STOPPED]
    visits = [found[at] for at in sorted(found)]
    for visit in visits:
        index = bisect.bisect_left(cleans, visit.at)
        visit.cleaned = cleans[index] if index < len(cleans) else None
    return visits
