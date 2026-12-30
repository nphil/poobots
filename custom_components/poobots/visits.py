"""What the diary keeps (visits, cats, litter boxes) and what a weight can tell."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from statistics import median
from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.util import dt as dt_util

from .const import NOBODY, RECOGNISER_WEIGHT, WHOLE_PICTURE

USUAL_VISITS = 9
USUAL_MIN_VISITS = 3
# The scale is rough: a weight says which cat only when it is far clearer than that.
WEIGHT_TOLERANCE_LB = 1.2
WEIGHT_MARGIN_LB = 0.4
MIN_CAT_LB = 4.0
# A cat that goes in blocks the entrance for 10 s and more in all, one that only puts its head in
# or leans on the robot for up to 3 s (a week of visits, each compared with the camera).
INSIDE_S = 5.0

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def visit_id(at: int) -> str:
    """A short, stable id: the end of the visit in seconds, base 36."""
    seconds, digits = at // 1000, ""
    while seconds:
        seconds, digit = divmod(seconds, 36)
        digits = _DIGITS[digit] + digits
    return digits or "0"


def now_ms() -> int:
    return int(dt_util.utcnow().timestamp() * 1000)


@dataclass(slots=True)
class Visit:
    """One visit. `at` is when the cat left, in ms; weights are in lb."""

    at: int
    seconds: int | None
    weight: float | None
    cat: str | None  # a cat's subentry id, None when unclear, NOBODY when it was no cat
    by: str | None  # "camera", "entity", "weight", "automation", "person" or None
    cleaned: int | None = None

    @property
    def id(self) -> str:
        return visit_id(self.at)

    def as_dict(self, *, picture: bool, video: bool) -> dict[str, Any]:
        return {
            "id": self.id,
            "at": self.at,
            "seconds": self.seconds,
            "weight": self.weight,
            "cat": self.cat,
            "by": self.by,
            "cleaned": self.cleaned,
            "picture": picture,
            "video": video,
        }

    def row(self) -> list[Any]:
        return [self.at, self.seconds, self.weight, self.cat, self.by, self.cleaned]


@dataclass(frozen=True, slots=True)
class Cat:
    id: str
    name: str
    color: str | None
    picture: str | None
    weight: float | None  # usual weight from the settings, lb
    looks: str | None
    fur_at_night: int | None

    @classmethod
    def from_subentry(cls, sub: ConfigSubentry) -> Cat:
        data = sub.data
        color = data.get("color")
        fur = data.get("fur_at_night")
        return cls(
            id=sub.subentry_id,
            name=sub.title,
            color="#{:02x}{:02x}{:02x}".format(*color) if color else None,
            picture=data.get("picture"),
            weight=data.get("weight"),
            looks=data.get("looks"),
            fur_at_night=None if fur is None else int(fur),
        )


@dataclass(frozen=True, slots=True)
class Box:
    """The settings of one litter box."""

    id: str
    name: str
    device_id: str
    camera: str | None
    area: Mapping[str, float]  # percent of the camera picture
    recogniser: str
    ai_task_entity: str | None
    who_entity: str | None
    hint: str | None
    keep_pictures: bool
    keep_videos: bool
    video_url: str | None  # typed in when the camera does not tell it

    @classmethod
    def from_subentry(cls, sub: ConfigSubentry) -> Box:
        data = sub.data
        camera = data.get("camera")
        return cls(
            id=sub.subentry_id,
            name=sub.title,
            device_id=data["device_id"],
            camera=camera,
            area=data.get("area") or WHOLE_PICTURE,
            recogniser=data.get("recogniser", RECOGNISER_WEIGHT),
            ai_task_entity=data.get("ai_task_entity"),
            who_entity=data.get("who_entity"),
            hint=data.get("hint"),
            keep_pictures=bool(camera) and data.get("keep_pictures", True),
            keep_videos=bool(camera) and data.get("keep_videos", False),
            video_url=data.get("video_url"),
        )


class Entrance:
    """When something blocked the entrance of the robot, as far as that was heard."""

    def __init__(self) -> None:
        self._blocked: deque[tuple[float, float]] = deque(maxlen=200)
        self._blocked_since: float | None = None
        self._heard_since: float | None = None  # without a gap

    def heard(self, value: str | None, at: float) -> None:
        """The sensor says `value`, or None when it says nothing."""
        if self._blocked_since is not None:
            self._blocked.append((self._blocked_since, at))
            self._blocked_since = None
        if value is None:
            self._heard_since = None
            return
        if self._heard_since is None:
            self._heard_since = at
        if value == "on":
            self._blocked_since = at

    def _between(self, start: float, end: float) -> list[tuple[float, float]]:
        """When it was blocked between these times; nothing when it was not heard all along."""
        if self._heard_since is None or self._heard_since > start:
            return []
        blocked = [*self._blocked]
        if self._blocked_since is not None:
            blocked.append((self._blocked_since, end))
        return [
            (max(since, start), min(until, end))
            for since, until in blocked
            if since <= end and until > start
        ]

    def passed(self, start: float, end: float) -> tuple[float, float] | None:
        """When it was first blocked between these times and when it was last free again.

        Whoever was inside was there in between. None when the sensor cannot tell.
        """
        blocked = self._between(start, end)
        return (blocked[0][0], blocked[-1][1]) if blocked else None

    def only_looked_in(self, start: float, end: float) -> bool:
        """Whether nobody can have been inside between these times.

        Never blocked at all is no proof: then the sensor is broken or a message was lost.
        """
        return 0 < sum(until - since for since, until in self._between(start, end)) < INSIDE_S


def usual_weights(cats: Iterable[Cat], visits: Iterable[Visit]) -> dict[str, float | None]:
    """Each cat's usual weight: the median of its last believable weights.

    Visits named by the weight alone do not count, so one odd weight can never swap cats.
    `visits` must be in order of time.
    """
    usual = {cat.id: cat.weight for cat in cats}
    recent: dict[str, deque[float]] = {key: deque(maxlen=USUAL_VISITS) for key in usual}
    for visit in visits:
        cat, weight = visit.cat, visit.weight
        if cat is None or cat == NOBODY or weight is None or visit.by == RECOGNISER_WEIGHT:
            continue
        if weight <= MIN_CAT_LB or not believable(weight, usual[cat]):
            continue
        seen = recent[cat]
        seen.append(weight)
        if len(seen) >= USUAL_MIN_VISITS:
            usual[cat] = round(median(seen), 2)
    return usual


def believable(weight: float, usual: float | None) -> bool:
    return usual is None or abs(weight - usual) <= WEIGHT_TOLERANCE_LB + 1e-9


def cat_by_weight(usual: Mapping[str, float | None], weight: float | None) -> str | None:
    """The cat the weight points at, when no other cat could be meant."""
    if weight is None or weight <= MIN_CAT_LB:
        return None
    distances = sorted(
        (abs(weight - typical), cat) for cat, typical in usual.items() if typical is not None
    )
    # A cat whose weight nobody knows could always be the one.
    if not distances or len(distances) < len(usual):
        return None
    nearest, cat = distances[0]
    if nearest > WEIGHT_TOLERANCE_LB + 1e-9:
        return None
    if len(distances) > 1 and distances[1][0] - nearest < WEIGHT_MARGIN_LB - 1e-9:
        return None
    return cat
