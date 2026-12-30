"""One per litter box: the robot's entities become visits, and every visit gets a name.

The robot either says when a visit ended (`last_visit`, the Poobots firmware, 30 to 45 s after
the cat left) or only whether somebody is inside. While somebody is, the recogniser looks.
What it saw is matched to a visit by time, never by "the current session": the next cat may
step in before the last visit has been told.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .cleans import STOPPED, Fault, fault_kind, fault_role, follow, read_clean, readable
from .const import DOMAIN, NOBODY, RECOGNISER_ENTITY, RECOGNISER_WEIGHT
from .pictures import async_camera_image, crop_jpeg
from .recognition import RECOGNISERS, Listener
from .roles import find_roles, known, number, pounds, timestamp
from .videos import BoxVideos
from .visits import Box, Entrance, Visit, cat_by_weight, visit_id

if TYPE_CHECKING:
    from .diary import Diary

_LOGGER = logging.getLogger(__name__)

SETTLE_S = 2.0  # weight and duration arrive with "last visit", maybe a little later
CONTINUE_S = 30.0  # back on the scale within this is the same visit
LOOK_PAUSE_S = 1.0
LOOK_TIMEOUT_S = 20.0
FAILED_LOOKS = 3
SAID_BEFORE_S = 10.0
WINDOW_S = 5.0
UNKNOWN_DURATION_S = 300.0
EMPTY_BOX_EVERY = timedelta(minutes=20)
QUIET_S = 180.0  # before the box counts as empty again
_READY = {"ready": True, "rdy": True}
# What a robot that cannot see the box says.
_DOWN = {"off": True, "powered off": True, "offline": True}
RECOGNISER_ISSUE = "recogniser_unavailable_"


def _now() -> float:
    return dt_util.utcnow().timestamp()


def _leader(counts: Counter[str], lead: int) -> str | None:
    """The cat ahead of every other by `lead`."""
    ranked = counts.most_common(2)
    if not ranked:
        return None
    second = ranked[1][1] if len(ranked) > 1 else 0
    return ranked[0][0] if ranked[0][1] - second >= lead else None


@dataclass(slots=True)
class Stay:
    """Somebody on the scale, from stepping on to stepping off."""

    since: float
    present: bool = True
    left: float = 0
    pictured: set[str] = field(default_factory=set)
    looker: asyncio.Task[None] | None = None


@dataclass(slots=True)
class Sighting:
    at: float
    cat: str | None
    count: int = 1  # a sensor saying a name counts like two looks
    look: int = 0  # which look it was; 0 for what a sensor said
    picture: bytes | None = None


@dataclass(slots=True)
class Override:
    """A person or an automation named the cat while it was inside."""

    at: float
    cat: str | None
    by: str


class Watcher:
    def __init__(self, diary: Diary, box: Box) -> None:
        self.diary = diary
        self.hass = diary.hass
        self.box = box
        self.recogniser = RECOGNISERS.get(box.recogniser, RECOGNISERS[RECOGNISER_WEIGHT])(
            self.hass, box, diary.cats
        )
        self.videos = BoxVideos(diary, box) if box.keep_videos else None
        self.roles: dict[str, str] = {}
        self._entrance = Entrance()
        self.stay: Stay | None = None
        self.sightings: list[Sighting] = []
        self.overrides: list[Override] = []
        self.failures = 0
        self._newest = 0  # end of the newest visit known or on its way, ms
        self._cleaned_at = 0
        self._fault: Fault | None = None  # the one that lasts
        self._occupied = 0.0
        self._visit_since = 0.0  # of the visit going on: several stays, when the cat steps off
        self._weighed: tuple[float, float] | None = None  # when, lb
        self._published: dict[str, Any] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._looking = asyncio.Lock()
        self._unwatch: CALLBACK_TYPE | None = None
        self._finish_later: CALLBACK_TYPE | None = None
        self._ready_later: CALLBACK_TYPE | None = None
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._first = False

    # --- Start and stop ----------------------------------------------------------

    @callback
    def async_start(self, first: bool = False) -> None:
        """Watch the robot and catch up with what happened while nobody watched."""
        self._first = first
        if newest := self.diary.newest(self.box.id):
            self._newest = newest.at
            self._occupied = newest.at / 1000
        self._watch(find_roles(self.hass, self.box.device_id))
        self._unsubscribe.append(
            self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed)
        )
        if self.recogniser.learns_the_empty_box:
            self._unsubscribe += [
                async_track_time_interval(self.hass, self._async_empty_box, EMPTY_BOX_EVERY),
                async_at_started(self.hass, self._async_empty_box),
            ]
        role = self._inside_role()
        if role and (state := self._state(role)) and self._present(role, state):
            self._entered(state.last_changed.timestamp())
        if state := self._state("last_visit"):
            self._visit_told(state, announce=not first)
        if state := self._state("last_cycle"):
            self._clean_told(state)
        role = fault_role(self.roles)
        if role and (state := self._state(role)):
            self._fault_changed(role, None, state)

    @callback
    def _watch(self, roles: dict[str, str]) -> None:
        if self._unwatch:
            self._unwatch()
        self.roles = roles
        entity_ids = list(roles.values())
        if self.box.recogniser == RECOGNISER_ENTITY and self.box.who_entity:
            entity_ids.append(self.box.who_entity)
        self._unwatch = async_track_state_change_event(self.hass, entity_ids, self._state_changed)
        self._entrance = Entrance()
        self._entrance.heard(known(self._state("entrance")), _now())

    @callback
    def _registry_changed(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        """Follow renamed or new entities of the robot."""
        data = event.data
        entity_id = data["entity_id"]
        entry = er.async_get(self.hass).async_get(entity_id)
        if not (
            entity_id in self.roles.values()
            or data.get("old_entity_id") in self.roles.values()
            or (entry and entry.device_id == self.box.device_id)
        ):
            return
        roles = find_roles(self.hass, self.box.device_id)
        if roles != self.roles:
            self._watch(roles)

    async def async_stop(self) -> None:
        """Stop watching; a visit that was only waiting to be written is written now."""
        for unsubscribe in [*self._unsubscribe, self._unwatch, self._ready_later]:
            if unsubscribe:
                unsubscribe()
        self._unsubscribe.clear()
        self._unwatch = self._ready_later = None
        if self.videos:
            await self.videos.async_stop()
        for task in list(self._tasks):
            task.cancel()
        if self._finish_later:
            self._finish_later()
            self._finish_later = None
            await self._async_finish()

    def _run(self, job: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = self.diary.entry.async_create_background_task(self.hass, job, "poobots visit")
        if not task.done():
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return task

    def usable(self) -> bool:
        """Whether the robot would notice a cat now."""
        if "status" in self.roles:
            value = known(self._state("status"))
            return value is not None and value.casefold() not in _DOWN
        return any(known(self._state(role)) is not None for role in ("inside", "last_visit"))

    def _state(self, role: str) -> State | None:
        entity_id = self.roles.get(role)
        return self.hass.states.get(entity_id) if entity_id else None

    # --- The robot's entities ----------------------------------------------------

    def _inside_role(self) -> str | None:
        return next((role for role in ("inside", "status_code") if role in self.roles), None)

    @staticmethod
    def _present(role: str, state: State | None) -> bool | None:
        value = known(state)
        if value is None:
            return None
        return value == ("cd" if role == "status_code" else "on")

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        if self.box.recogniser == RECOGNISER_ENTITY and entity_id == self.box.who_entity:
            self._said(old, new)
        for role, watched in self.roles.items():
            if watched != entity_id:
                continue
            if new and role == fault_role(self.roles):
                self._fault_changed(role, old, new)
            if role == self._inside_role():
                self._inside_changed(role, old, new)
            if role == "entrance":
                self._entrance.heard(known(new), _now())
                if known(new) == "on":
                    self._look_around()  # so far it may have been on top of the robot
            elif role == "last_visit" and new:
                self._visit_told(new, announce=True)
            elif role == "last_cycle" and new:
                self._clean_told(new)
            elif role == "clean_cycles" and "last_cycle" not in self.roles:
                before, after = number(old), number(new)
                if before is not None and after is not None and after > before:
                    at = int(_now() * 1000)
                    self._cleaned(at)
                    self._run(self._async_settle_count(at))
            elif role == "cat_weight" and known(old) != known(new) and (lb := pounds(new)):
                self._weighed = (_now(), lb)
            elif role == "status" and self.recogniser.learns_the_empty_box:
                self._status_changed(old, new)

    @callback
    def _inside_changed(self, role: str, old: State | None, new: State | None) -> None:
        was, now = self._present(role, old), self._present(role, new)
        if now is None:
            # Unavailable: whoever was there, this is no visit.
            if self.stay and self.stay.present:
                self.stay = None
                if self.videos:
                    self.videos.async_left()
                self._publish_inside()
        elif now and (was is False or (was is None and "last_visit" in self.roles)):
            # Back from a lost connection with somebody inside: where the robot itself tells the
            # visits it is worth looking again. For another robot that would invent a visit.
            self._entered(_now())
        elif was and not now:
            self._left()

    @callback
    def _entered(self, since: float) -> None:
        if since - self._occupied > CONTINUE_S:
            self._visit_since = since
        self._occupied = _now()
        if self._finish_later:  # back within half a minute: the same visit
            self._finish_later()
            self._finish_later = None
        if self.stay is None:
            self.stay = Stay(since)
            self.sightings = [s for s in self.sightings if s.at > since - 3600]
            self.overrides = [o for o in self.overrides if o.at > since - 3600]
        stay = self.stay
        stay.present = True
        if self.videos:
            self.videos.async_entered()
        if self.box.recogniser == RECOGNISER_ENTITY:
            self._hear_what_was_said()
        self._look_around()
        self._publish_inside()

    @callback
    def _left(self) -> None:
        self._occupied = _now()
        if self.videos:
            self.videos.async_left()
        if (stay := self.stay) is None:
            return
        stay.present = False
        stay.left = _now()
        if "last_visit" in self.roles:
            self.stay = None  # the robot will tell the visit
        else:
            self._finish_later = async_call_later(self.hass, CONTINUE_S, self._async_finish_due)
        self._publish_inside()

    async def _async_finish_due(self, _now_at: datetime) -> None:
        self._finish_later = None
        await self._async_finish()

    async def _async_finish(self) -> None:
        """A robot without "last visit": the cat left half a minute ago."""
        stay, self.stay = self.stay, None
        if stay is None:
            return
        weight = None
        if self._weighed and stay.since <= self._weighed[0] <= stay.left + WINDOW_S:
            weight = self._weighed[1]
        await self._async_write(
            int(stay.left * 1000), round(stay.left - stay.since), weight, announce=True
        )

    @callback
    def _visit_told(self, state: State, *, announce: bool) -> None:
        if (left := timestamp(state)) is None:
            return
        at = int(left.timestamp() * 1000)
        if at <= self._newest + 1000:
            return  # told again, after a restart or a lost connection
        self._newest = at
        self._run(self._async_settle_visit(at, state.state, announce))

    async def _async_settle_visit(self, at: int, told: str, announce: bool) -> None:
        await asyncio.sleep(SETTLE_S)
        weight = seconds = None
        if known(self._state("last_visit")) == told:  # not yet about the next one
            weight = pounds(self._state("visit_weight"))
            lasted = number(self._state("visit_seconds"))
            seconds = None if lasted is None else round(lasted)
        await self._async_write(at, seconds, weight, announce=announce)

    @callback
    def _clean_told(self, state: State) -> None:
        if ended := timestamp(state):
            self._run(self._async_settle_clean(int(ended.timestamp() * 1000)))

    async def _async_settle_clean(self, at: int) -> None:
        await asyncio.sleep(SETTLE_S)
        if known(self._state("last_cycle_result")) != STOPPED:
            self._cleaned(at)
        self._record_clean(at)

    async def _async_settle_count(self, at: int) -> None:
        await asyncio.sleep(SETTLE_S)
        self._record_clean(at)

    @callback
    def _record_clean(self, at: int) -> None:
        clean = read_clean(
            at,
            self._state("last_cycle_result"),
            self._state("last_cycle_seconds"),
            self._state("last_cycle_peak"),
        )
        self.diary.record_clean(self.box.id, clean)

    @callback
    def _fault_changed(self, role: str, old: State | None, new: State) -> None:
        if not readable(new):
            self._fault = None  # nobody will see how it ends
            return
        before = self._fault
        was = None if before is None else before.seconds
        self._fault = follow(
            self.diary.faults[self.box.id],
            before,
            fault_kind(role, new),
            int(new.last_changed.timestamp() * 1000),
            after_gap=not readable(old),
        )
        if self._fault is not before or (before is not None and before.seconds != was):
            self.diary.robot_changed(self.box.id)

    @callback
    def _cleaned(self, at: int) -> None:
        self._cleaned_at = max(self._cleaned_at, at)
        self.diary.cleaned(self.box.id, at)

    # --- Writing a visit ---------------------------------------------------------

    async def _async_write(
        self, at: int, seconds: int | None, weight: float | None, *, announce: bool
    ) -> None:
        end = at / 1000
        if seconds is None:
            start = end - UNKNOWN_DURATION_S
            earlier = [v.at / 1000 for v in self.diary.visits[self.box.id] if v.at < at]
            if earlier:  # never reach into the visit before
                start = max(start, earlier[-1] + 2 * WINDOW_S)
        else:
            start = end - seconds
        first, last = start - WINDOW_S, end + WINDOW_S
        seen = self._seen(first, last)
        named = [o for o in self.overrides if first <= o.at <= last]
        self.sightings = [s for s in self.sightings if s.at > last]
        self.overrides = [o for o in self.overrides if o.at > last]
        if not named and self._entrance.only_looked_in(first, last):
            # Written down all the same, or a restart would take it for a visit nobody told.
            _LOGGER.debug("Somebody only looked into the litter box: no visit")
            self.diary.record(self.box.id, Visit(at, seconds, weight, NOBODY, None), announce=False)
            return

        cat: str | None = None
        by: str | None = None
        if named:
            cat, by = named[-1].cat, named[-1].by
        else:
            counts = self._counts(seen)
            cat = _leader(counts, 2) if len(counts) > 1 else next(iter(counts), None)
            if cat:
                by = "entity" if self.box.recogniser == RECOGNISER_ENTITY else "camera"
            elif cat := cat_by_weight(self.diary.usual, weight):
                by = RECOGNISER_WEIGHT

        visit = Visit(at=at, seconds=seconds, weight=weight, cat=cat, by=by)
        if self._cleaned_at >= at:
            visit.cleaned = self._cleaned_at
        pictures = [s for s in seen if s.picture]
        picture = (
            next((s.picture for s in pictures if cat and s.cat == cat), None)
            or next((s.picture for s in pictures if s.look == 2), None)
            or next((s.picture for s in pictures), None)
        )
        if picture:
            await self.diary.shelf.async_save_picture(self.box.id, visit_id(at), picture)
        self.diary.record(self.box.id, visit, announce=announce)
        if self.videos:
            self.videos.async_cut(visit)

    @staticmethod
    def _counts(sightings: list[Sighting]) -> Counter[str]:
        counts: Counter[str] = Counter()
        for sighting in sightings:
            if sighting.cat:
                counts[sighting.cat] += sighting.count
        return counts

    # --- Who is inside -----------------------------------------------------------

    def _seen(self, first: float, last: float) -> list[Sighting]:
        """What was seen of whoever was inside between these times.

        A cat on top of the robot is on the scale as well, and from there it can look like the
        other one. So a look counts only between the first and the last time somebody passed the
        entrance.
        """
        since, until = self._entrance.passed(first, last) or (first, last)
        return [
            s
            for s in self.sightings
            if first <= s.at <= last and (not s.look or since <= s.at <= until)
        ]

    def _seen_since(self, start: float) -> list[Sighting]:
        """The same while the cat is still there; it may sit still and pass nothing."""
        passed = self._entrance.passed(start - WINDOW_S, _now())
        since = passed[0] if passed else start
        return [s for s in self.sightings if s.at >= start and (not s.look or s.at >= since)]

    def _leading(self, start: float) -> str | None:
        """The cat that is two looks ahead since then."""
        return _leader(self._counts(self._seen_since(start)), 2)

    def _named(self, start: float) -> Override | None:
        return next((o for o in reversed(self.overrides) if o.at >= start), None)

    def _settled(self, stay: Stay) -> bool:
        """Whether the visit has its name, also with what was seen earlier in it."""
        if self._named(stay.since):
            return True
        cat = self._leading(stay.since)
        return cat is not None and cat == self._leading(self._visit_since)

    def inside(self) -> dict[str, Any] | None:
        stay = self.stay
        if stay is None or not stay.present:
            return None
        named = self._named(stay.since)
        cat = named.cat if named else self._leading(stay.since)
        return {"since": int(stay.since * 1000), "cat": None if cat == NOBODY else cat}

    @callback
    def _publish_inside(self) -> None:
        inside = self.inside()
        if inside != self._published:
            self._published = inside
            self.diary.publish(self.box.id, {"type": "inside", "inside": inside})

    @callback
    def name_inside(self, cat: str | None, by: str) -> bool:
        """Name the cat that is inside now; False when nobody is."""
        if self.stay is None:
            return False
        self.overrides.append(Override(_now(), cat, by))
        self._publish_inside()
        return True

    @callback
    def _look_around(self) -> None:
        """Look who is there, unless that is already going on."""
        stay = self.stay
        if stay is None or not stay.present or (stay.looker and not stay.looker.done()):
            return
        if self.recogniser.names_cats or self.box.keep_pictures:
            stay.looker = self._run(self._async_look_around(stay))

    async def _async_look_around(self, stay: Stay) -> None:
        """Look again and again until one cat leads by two, or enough was tried.

        Once the recogniser fails or is missing, two looks are still taken for the picture.
        """
        ask = self.recogniser.names_cats
        while self.stay is stay and stay.present:
            if ask and self.recogniser.missing():
                self._unavailable()
                ask = False
            looks = sum(1 for s in self._seen_since(stay.since) if s.look)
            if looks >= (self.recogniser.looks if ask else 2):
                return
            if ask and looks >= 2 and self._settled(stay):
                return
            if not ask and not self.box.keep_pictures:
                return
            async with self._looking:  # one look at a time
                if self.stay is not stay or not stay.present:
                    return
                ask = await self._async_look(stay, looks + 1, ask)
            await asyncio.sleep(LOOK_PAUSE_S)

    async def _async_look(self, stay: Stay, look: int, ask: bool) -> bool:
        """One picture and one question; False when asking on is pointless."""
        picture = None
        if self.box.camera and (self.box.keep_pictures or (ask and self.recogniser.needs_picture)):
            picture = await async_camera_image(self.hass, self.box.camera)
        taken = _now()
        cat = None
        if ask:
            try:
                async with asyncio.timeout(LOOK_TIMEOUT_S):
                    cat = await self.recogniser.async_look(picture)
            except Exception as err:  # noqa: BLE001 - the recogniser is someone else's code
                _LOGGER.debug("A look at the litter box failed (%s)", type(err).__name__)
                self.failures += 1
                if self.failures >= FAILED_LOOKS:
                    self._unavailable()
                    ask = False
            else:
                self._available()
        # It only counts when the cat was still there after the answer.
        cat = cat if self.stay is stay and stay.present else None
        cut = None
        if picture and self.box.keep_pictures and (look <= 2 or (cat and cat not in stay.pictured)):
            cut = await self.hass.async_add_executor_job(crop_jpeg, picture, self.box.area)
            if cut and cat:
                stay.pictured.add(cat)
        self.sightings.append(Sighting(taken, cat, look=look, picture=cut))
        self._publish_inside()
        return ask

    @callback
    def _unavailable(self) -> None:
        """Say once that the recogniser is not there; visits fall back to the weight."""
        issue = RECOGNISER_ISSUE + self.box.id
        if not ir.async_get(self.hass).async_get_issue(DOMAIN, issue):
            _LOGGER.warning(
                "The cat recogniser (%s) is not answering; the weight decides until it does",
                self.box.recogniser,
            )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="recogniser_unavailable",
            translation_placeholders={"name": self.box.name},
        )

    @callback
    def _available(self) -> None:
        self.failures = 0
        ir.async_delete_issue(self.hass, DOMAIN, RECOGNISER_ISSUE + self.box.id)

    # --- A sensor that knows the cat ---------------------------------------------

    @callback
    def _said(self, old: State | None, new: State | None) -> None:
        # Coming back from unavailable only repeats what was said before.
        if old is None or old.state == STATE_UNAVAILABLE or self.stay is None:
            return
        if new and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self._hear(new)
            self._publish_inside()

    @callback
    def _hear_what_was_said(self) -> None:
        """A name said just before the cat was on the scale counts too."""
        if self.recogniser.missing():
            self._unavailable()
            return
        self._available()
        state = self.hass.states.get(self.box.who_entity or "")
        if state and known(state) and _now() - state.last_changed.timestamp() <= SAID_BEFORE_S:
            self._hear(state)

    @callback
    def _hear(self, state: State) -> None:
        assert isinstance(self.recogniser, Listener)
        for cat in self.recogniser.named(state):
            self.sightings.append(Sighting(_now(), cat, count=2))

    # --- The empty box -----------------------------------------------------------

    @callback
    def _status_changed(self, old: State | None, new: State | None) -> None:
        ready = (known(new) or "").casefold() in _READY
        if ready == ((known(old) or "").casefold() in _READY):
            return
        if self._ready_later:
            self._ready_later()
            self._ready_later = None
        if ready:
            self._ready_later = async_call_later(self.hass, QUIET_S, self._async_empty_box)

    async def _async_empty_box(self, _at: object = None) -> None:
        """Show the recogniser the empty box, so it can tell a cat apart at night."""
        status = (known(self._state("status")) or "").casefold()
        if status not in _READY or self.stay or _now() - self._occupied < QUIET_S:
            return
        if self.recogniser.missing():
            return
        try:
            async with asyncio.timeout(LOOK_TIMEOUT_S):
                await self.recogniser.async_empty_box()
        except Exception as err:  # noqa: BLE001 - the recogniser is someone else's code
            _LOGGER.debug("Showing the empty litter box failed (%s)", type(err).__name__)
