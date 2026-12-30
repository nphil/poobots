"""When a cat's day is unusual, and what counts as usual."""

from __future__ import annotations

from custom_components.poobots.habits import (
    DAY_MS,
    HOUR_MS,
    Alarm,
    absent,
    evaluate,
    everybody,
    habit,
    often,
)

# A midnight far from the start of time.
DAY0 = 20_000 * DAY_MS
NOW = DAY0 + 15 * HOUR_MS


def at(clock: str, day: int = 0) -> int:
    hours, minutes = map(int, clock.split(":"))
    return DAY0 + day * DAY_MS + hours * HOUR_MS + minutes * 60_000


def regular(per_day: int, days: int, until: int = NOW) -> list[int]:
    """`per_day` visits a day for so many days, the last half a gap before `until`."""
    gap = DAY_MS // per_day
    return [until - gap // 2 - i * gap for i in range(per_day * days)][::-1]


# Two days of five visits each, then the day that went wrong.
BEFORE = [at(clock, day) for day in (-2, -1) for clock in ("01:00", "06:00", "11:00", "16:00", "21:00")]
BAD_DAY = [
    at(clock)
    for clock in (
        "00:20", "06:25", "07:22", "14:53", "15:24", "15:37", "15:48", "15:53", "16:01",
        "16:28", "16:50", "16:53", "17:57", "18:01", "18:09",
    )
]  # fmt: skip


def _often_at(clock: str) -> Alarm | None:
    now = at(clock)
    visits = BEFORE + [visit for visit in BAD_DAY if visit <= now]
    return often(visits, [], at("00:00", -2), now)


def test_the_night_a_cat_could_not_stop_going() -> None:
    assert _often_at("15:48") is None
    assert _often_at("15:53") == Alarm("often", at("15:53"), 1, 5, 3)
    assert _often_at("17:57") == Alarm("often", at("15:53"), 1, 9, 3)
    assert _often_at("18:01") == Alarm("often", at("15:53"), 2, 10, 3)
    visits = BEFORE + BAD_DAY
    over = at("18:09", 1)
    assert often(visits, [], at("00:00", -2), over - 1) == Alarm("often", at("15:53"), 2, 11, 3)
    assert often(visits, [], at("00:00", -2), over) is None


def test_four_visits_in_three_hours_are_not_yet_too_many() -> None:
    visits = [NOW - i * 40 * 60_000 for i in range(4)][::-1]
    assert often(visits, [], None, NOW) is None
    assert often([*visits, NOW + 1], [], None, NOW + 1) == Alarm("often", NOW + 1, 1, 5, 3)


def test_a_day_far_above_the_typical_one_counts_once_three_days_are_known() -> None:
    today = [NOW - i * 34 * HOUR_MS // 10 for i in range(7)][::-1]
    visits = regular(2, 4, NOW - DAY_MS) + today
    assert often(visits, [], NOW - 4 * DAY_MS, NOW) == Alarm("often", NOW, 1, 7, 24)
    assert often(visits, [], NOW - 3 * DAY_MS, NOW) is None
    assert often(visits[:-1], [], NOW - 4 * DAY_MS, today[-2]) is None


def test_visits_nobody_has_a_name_for_never_raise_an_alarm() -> None:
    visits = regular(4, 20)
    unclear = [NOW - i * 10 * 60_000 for i in range(8)][::-1]
    assert evaluate(visits, unclear, NOW - 20 * DAY_MS, 0, NOW)["alarm"] is None


def test_staying_away_is_an_alarm_after_a_day_and_worse_after_a_day_and_a_half() -> None:
    visits = regular(4, 10)
    last = visits[-1]
    assert absent(visits, [], 0, last + DAY_MS - 60_000) is None
    assert absent(visits, [], 0, last + DAY_MS) == Alarm("absent", last, 1, 0, 24)
    assert absent(visits, [], 0, last + 36 * HOUR_MS) == Alarm("absent", last, 2, 0, 24)


def test_a_cat_that_once_stayed_away_thirty_hours_is_given_longer() -> None:
    visits = regular(4, 10)
    visits = [visit - 30 * HOUR_MS for visit in visits[:-1]] + visits[-1:]
    last = visits[-1]
    assert visits[-1] - visits[-2] == 36 * HOUR_MS
    assert absent(visits, [], 0, last + 43 * HOUR_MS) is None
    assert absent(visits, [], 0, last + 44 * HOUR_MS) == Alarm("absent", last, 2, 0, 24)


def test_nobody_is_missed_that_may_have_been() -> None:
    visits = regular(4, 10)
    last = visits[-1]
    now = last + 30 * HOUR_MS
    assert absent(visits, [last + HOUR_MS], 0, now) is None  # somebody unknown was there
    assert absent(visits, [], None, now) is None  # no box in sight
    assert absent(visits, [], last + 10 * HOUR_MS, now) is None  # not all along
    assert absent(visits, [], last + 10 * HOUR_MS, last + 34 * HOUR_MS) is not None
    assert absent(visits[-10:], [], 0, now) is None  # nine gaps say nothing
    assert absent(visits[-11:], [], 0, now) is not None


def test_a_cat_is_compared_with_itself_and_one_visit_more_is_still_normal() -> None:
    visits = regular(4, 20)
    since = NOW - 20 * DAY_MS
    assert habit(visits, [], since, NOW) == ([4, 4], "usual")
    assert habit([*visits, NOW - HOUR_MS], [], since, NOW)[1] == "usual"
    assert habit([*visits, *(NOW - i * HOUR_MS for i in (2, 1, 0))], [], since, NOW)[1] == "more"


def test_fewer_visits_or_none_for_long_are_noticed() -> None:
    visits = regular(4, 20)
    since = NOW - 20 * DAY_MS
    few = [v for v in visits if v < NOW - DAY_MS or v > NOW - 4 * HOUR_MS]
    assert habit(few, [], since, NOW)[1] == "less"
    unknown = [NOW - i * HOUR_MS for i in (6, 5)]
    assert habit(few, unknown, since, NOW)[1] == "usual"
    gone = [v for v in visits if v < NOW - 15 * HOUR_MS]
    assert habit(gone, [], since, NOW)[1] == "absent"
    assert habit(gone, unknown, since, NOW)[1] != "absent"


def test_nobody_knows_what_is_usual_after_a_few_days() -> None:
    assert habit(regular(4, 5), [], NOW - 5 * DAY_MS, NOW) == (None, None)
    assert habit(regular(4, 7), [], NOW - 7 * DAY_MS, NOW)[1] == "usual"
    assert habit([], [], None, NOW) == (None, None)
    assert everybody(regular(8, 20), NOW - 20 * DAY_MS, NOW) == {
        "usual": [8, 8],
        "verdict": "usual",
        "alarm": None,
    }
