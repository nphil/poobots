"""The robot's clean cycles and faults, and which fault keeps coming back.

Times are epoch milliseconds. Lists are in the order things happened.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from statistics import median
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State

from .roles import known, number, timestamp

KEEP_CLEANS_DAYS = 60
_RESULTS = ("Completed", "Completed after pause", "Stopped early")
STOPPED = "Stopped early"
_NO_FAULT = {"none": True, "ok": True, "": True}
# The core litterrobot integration has no fault sensor: its status codes say it.
_STATUS_FAULTS = {
    "otf": "Globe motor over-torque",
    "pd": "Pinch detected",
    "spf": "Pinch detected at startup",
    "csf": "Cat sensor fault",
    "scf": "Cat sensor fault at startup",
    "dhf": "Dump and home position fault",
    "dpf": "Dump position fault",
    "hpf": "Home position fault",
}
# Where a robot says what is wrong, the best first.
FAULT_ROLES = ("fault", "motor_fault", "status_code")

# A fault this long before a clean began still belongs to it.
_GRACE_MS = 15_000
# How long a clean that says nothing about its length may have taken.
_UNKNOWN_CLEAN_MS = 600_000

# Trouble: one kind in three of five cleans; over after five cleans without it.
_WINDOW = 5
_WITH_IT = 3
# The same spot: at least this many faults, this close together.
_SPOT_FAULTS = 3
_SPOT_SPREAD_S = 6


@dataclass(slots=True)
class Clean:
    at: int  # ended
    seconds: int | None
    result: str | None
    peak: float | None  # mA

    def row(self) -> list[Any]:
        return [self.at, self.seconds, self.result, self.peak]


@dataclass(slots=True)
class Fault:
    at: int  # began
    kind: str
    seconds: int | None = None  # None while it lasts, or when nobody saw the end

    def row(self) -> list[Any]:
        return [self.at, self.kind, self.seconds]


def read_clean(
    at: int, result: State | None, seconds: State | None, peak: State | None
) -> Clean:
    lasted, told = number(seconds), known(result)
    return Clean(
        at,
        None if lasted is None else round(lasted),
        told if told in _RESULTS else None,
        number(peak),
    )


def add_clean(cleans: list[Clean], clean: Clean) -> bool:
    """Insert a clean, unless it is one already known (told again after a restart)."""
    index = bisect_left(cleans, clean.at - 1000, key=lambda other: other.at)
    if index < len(cleans) and cleans[index].at <= clean.at + 1000:
        return False
    cleans.insert(index, clean)
    return True


def fault_role(roles: Mapping[str, str]) -> str | None:
    return next((role for role in FAULT_ROLES if role in roles), None)


def readable(state: State | None) -> bool:
    """Whether a fault entity says anything; an empty state does: no fault."""
    return state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)


def fault_kind(role: str, state: State) -> str | None:
    value = state.state
    if role == "motor_fault":
        return "Globe motor fault" if value == "on" else None
    if role == "status_code":
        return _STATUS_FAULTS.get(value)
    return None if value.casefold() in _NO_FAULT else value


def follow(
    faults: list[Fault], open_: Fault | None, kind: str | None, at: int, *, after_gap: bool
) -> Fault | None:
    """Note what a readable fault entity says now; returns the fault that lasts.

    `after_gap`: nobody saw what happened before (a restart, or the entity was unavailable),
    so the same kind of fault is the same one as before.
    """
    if open_:
        if open_.kind == kind:
            return open_
        open_.seconds = round((at - open_.at) / 1000)
    if kind is None:
        return None
    if after_gap and faults and faults[-1].kind == kind and faults[-1].seconds is None:
        return faults[-1]
    fault = Fault(at, kind)
    faults.append(fault)
    return fault


def value_at(states: Sequence[State], until: datetime) -> State | None:
    """What an entity said at a moment: its last change up to then."""
    index = bisect_right(states, until, key=lambda state: state.last_updated)
    return states[index - 1] if index else None


def cleans_from_history(states: Mapping[str, Sequence[State]]) -> list[Clean]:
    """Every clean in recorded states, the way the watcher reads them live."""
    ends: list[tuple[int, State]] = []
    if "last_cycle" in states:
        ends = [
            (int(ended.timestamp() * 1000), state)
            for state in states["last_cycle"]
            if (ended := timestamp(state))
        ]
    else:
        counts = [
            (count, state)
            for state in states.get("clean_cycles", ())
            if (count := number(state)) is not None
        ]
        ends = [
            (int(state.last_updated.timestamp() * 1000), state)
            for (before, _), (count, state) in pairwise(counts)
            if count > before
        ]
    cleans: list[Clean] = []
    for at, state in ends:
        until = state.last_updated + timedelta(seconds=2)
        read = (
            value_at(states.get(role, ()), until)
            for role in ("last_cycle_result", "last_cycle_seconds", "last_cycle_peak")
        )
        add_clean(cleans, read_clean(at, *read))
    return cleans


def faults_from_history(role: str, states: Sequence[State]) -> list[Fault]:
    faults: list[Fault] = []
    lasting: Fault | None = None
    gap = True
    for state in states:
        if not readable(state):
            lasting, gap = None, True
            continue
        at = int(state.last_changed.timestamp() * 1000)
        lasting = follow(faults, lasting, fault_kind(role, state), at, after_gap=gap)
        gap = False
    return faults


def _faults_by_clean(
    cleans: Sequence[Clean], faults: Sequence[Fault]
) -> list[list[Fault]]:
    """For every clean the faults that happened during it."""
    result: list[list[Fault]] = [[] for _ in cleans]
    for fault in faults:
        index = bisect_left(cleans, fault.at, key=lambda clean: clean.at)
        if index == len(cleans):
            continue
        clean = cleans[index]
        lasted = (
            _UNKNOWN_CLEAN_MS if clean.seconds is None else clean.seconds * 1000 + _GRACE_MS
        )
        if fault.at >= clean.at - lasted:
            result[index].append(fault)
    return result


def cleans_message(
    cleans: Sequence[Clean], faults: Sequence[Fault], oldest: int
) -> list[dict[str, Any]]:
    """The cleans since `oldest` as the card gets them, each with the kinds of its faults."""
    return [
        {**asdict(clean), "faults": [fault.kind for fault in during]}
        for clean, during in zip(cleans, _faults_by_clean(cleans, faults), strict=True)
        if clean.at >= oldest
    ]


def trouble(cleans: Sequence[Clean], faults: Sequence[Fault]) -> dict[str, Any] | None:
    """The fault that keeps coming back now, if one does."""
    by_clean = _faults_by_clean(cleans, faults)
    found: dict[str, Any] | None = None
    for kind in {fault.kind: None for during in by_clean for fault in during}:
        start: int | None = None  # the first clean with it, of the current run
        smooth = 0
        active = False
        recent: list[bool] = []
        for index, during in enumerate(by_clean):
            with_it = any(fault.kind == kind for fault in during)
            recent = [*recent[1 - _WINDOW :], with_it]
            if with_it:
                start, smooth = (index if start is None else start), 0
            elif start is not None:
                smooth += 1
                if smooth >= _WINDOW:
                    start, active = None, False
            active = active or sum(recent) >= _WITH_IT
        if not active or start is None:
            continue
        one = _describe(kind, cleans[start:], by_clean[start:])
        if found is None or one["cleans"] > found["cleans"]:
            found = one
    return found


def _describe(
    kind: str, cleans: Sequence[Clean], by_clean: Sequence[list[Fault]]
) -> dict[str, Any]:
    having = [
        (clean, hits)
        for clean, during in zip(cleans, by_clean, strict=True)
        if (hits := [fault for fault in during if fault.kind == kind])
    ]
    tries = max(len(hits) for _clean, hits in having)
    stopped = sum(clean.result == STOPPED for clean, _hits in having)
    offsets = [
        (fault.at - clean.at) / 1000 + clean.seconds
        for clean, hits in having
        if clean.seconds is not None
        for fault in hits
    ]
    spot = None
    if len(offsets) >= _SPOT_FAULTS and max(offsets) - min(offsets) <= _SPOT_SPREAD_S:
        spot = round(median(offsets))
    return {
        "kind": kind,
        "since": cleans[0].at,
        "cleans": len(having),
        "of": len(cleans),
        "tries": tries,
        "stopped": stopped,
        "spot": spot,
        "level": 2 if tries >= 2 or stopped else 1,
    }
