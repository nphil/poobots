"""How a cat uses the litter boxes, compared with itself, and when that is worth an alarm.

Pure: visits and a moment in, verdict out. Times are epoch milliseconds, sorted.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from itertools import pairwise
from math import ceil
from statistics import median
from typing import Any

HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS
# With fewer full days than this nobody knows what is usual.
_DAYS_TO_KNOW = 5
_DAYS_TO_COMPARE = 28
# A day with more visits than this nobody has a name for says nothing about a single cat.
_UNCLEAR_A_DAY = 1
# What is looked at for "usual" and for the longest time between two visits.
_DAYS_LOOKED_AT = 35

# Going often: this many visits in three hours, a second level at twice that.
_MANY_IN_3H = 5
_VERY_MANY_IN_3H = 10
# Or a day far above the typical one, once this many earlier days are known.
_DAYS_FOR_TYPICAL = 3
_MORE_A_DAY = 5
# Staying away: at least a day, and longer than this cat ever did, by a fifth.
_GAPS_TO_KNOW = 10
_VERY_LONG_MS = 36 * HOUR_MS


@dataclass(frozen=True, slots=True)
class Alarm:
    reason: str  # "often" or "absent"
    since: int
    level: int  # 1 or 2
    visits: int
    hours: int  # in how many hours those visits were


def _between(times: Sequence[int], after: int, until: int) -> int:
    return bisect_right(times, until) - bisect_right(times, after)


def _day(times: Sequence[int], now: int, ago: int) -> int:
    """How many in the 24 hours that ended `ago` days before `now`."""
    return _between(times, now - (ago + 1) * DAY_MS, now - ago * DAY_MS)


def _known_days(unclear: Sequence[int], since: int | None, now: int) -> list[int]:
    """The past 24-hour windows that can be compared with, as "days ago"."""
    if since is None:
        return []
    days = min(_DAYS_TO_COMPARE, (now - since) // DAY_MS - 1)
    return [ago for ago in range(1, days + 1) if _day(unclear, now, ago) <= _UNCLEAR_A_DAY]


def _gaps(times: Sequence[int], unclear: Sequence[int]) -> list[int]:
    """The times between two visits in which nobody unknown was there."""
    return [
        later - earlier
        for earlier, later in pairwise(times)
        if bisect_right(unclear, earlier) == bisect_right(unclear, later - 1)
    ]


def habit(
    times: Sequence[int], unclear: Sequence[int], since: int | None, now: int
) -> tuple[list[int] | None, str | None]:
    """What is usual in 24 hours, and how the last 24 hours compare with it.

    `unclear` are visits nobody has a name for. They may have been this cat's, so they never
    make it look as if it went less, and days full of them are not compared with.
    """
    times = times[bisect_right(times, now - _DAYS_LOOKED_AT * DAY_MS) :]
    counts = sorted(_day(times, now, ago) for ago in _known_days(unclear, since, now))
    if not times or len(counts) < _DAYS_TO_KNOW:
        return None, None
    low = counts[int(len(counts) * 0.1)]
    high = counts[ceil(len(counts) * 0.9) - 1]
    count, last = _day(times, now, 0), times[-1]
    gaps = _gaps(times, unclear)
    verdict = "usual"
    # One visit more or less than on the days before is still a normal day.
    if count >= high + max(2, ceil(high * 0.3)):
        verdict = "more"
    elif (
        len(gaps) >= _GAPS_TO_KNOW
        and now - last > max(12 * HOUR_MS, max(gaps) * 1.2)
        and not _between(unclear, last, now)
    ):
        verdict = "absent"
    elif count + _day(unclear, now, 0) <= low - max(1, ceil(low * 0.4)):
        verdict = "less"
    return [low, high], verdict


def often(
    times: Sequence[int], unclear: Sequence[int], since: int | None, now: int
) -> Alarm | None:
    """Going far more often than it should. Lasts until a day after the last such visit."""

    def in_3h(index: int) -> int:
        return index + 1 - bisect_right(times, times[index] - 3 * HOUR_MS)

    def in_24h(index: int) -> int:
        return index + 1 - bisect_right(times, times[index] - DAY_MS)

    def hot(index: int) -> bool:
        if in_3h(index) >= _MANY_IN_3H:
            return True
        at = times[index]
        days = _known_days(unclear, since, at)
        if len(days) < _DAYS_FOR_TYPICAL:
            return False
        typical = median(_day(times, at, ago) for ago in days)
        return in_24h(index) >= max(2 * typical, typical + _MORE_A_DAY)

    # From the newest hot visit back to the first one less than a day before the next.
    episode: list[int] = []
    for index in range(len(times) - 1, -1, -1):
        if (times[episode[-1]] if episode else now) - times[index] >= DAY_MS:
            break
        if hot(index):
            episode.append(index)
    if not episode:
        return None
    most = max(map(in_3h, episode))
    level = 2 if most >= _VERY_MANY_IN_3H else 1
    since_ms = times[episode[-1]]
    if most >= _MANY_IN_3H:
        return Alarm("often", since_ms, level, most, 3)
    return Alarm("often", since_ms, level, max(map(in_24h, episode)), 24)


def absent(
    times: Sequence[int], unclear: Sequence[int], usable_since: int | None, now: int
) -> Alarm | None:
    """Not been for far longer than ever. `usable_since`: the robots could see it all along."""
    if not times or usable_since is None:
        return None
    last = times[-1]
    gone = now - max(last, usable_since)
    if gone < DAY_MS or _between(unclear, last, now):
        return None
    gaps = _gaps(times[bisect_right(times, last - _DAYS_LOOKED_AT * DAY_MS) :], unclear)
    if len(gaps) < _GAPS_TO_KNOW or gone < max(gaps) * 1.2:
        return None
    return Alarm("absent", last, 2 if gone >= _VERY_LONG_MS else 1, 0, 24)


def evaluate(
    times: Sequence[int],
    unclear: Sequence[int],
    since: int | None,
    usable_since: int | None,
    now: int,
) -> dict[str, Any]:
    """One cat's habit, as the card and the entities get it."""
    usual, verdict = habit(times, unclear, since, now)
    alarm = often(times, unclear, since, now) or absent(times, unclear, usable_since, now)
    return {"usual": usual, "verdict": verdict, "alarm": asdict(alarm) if alarm else None}


def everybody(times: Sequence[int], since: int | None, now: int) -> dict[str, Any]:
    """All visits together: compared the same way, never an alarm."""
    usual, verdict = habit(times, (), since, now)
    return {"usual": usual, "verdict": verdict, "alarm": None}
