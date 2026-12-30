"""What the robots' cleans, faults and the cats' visits add up to, live."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.poobots.const import DOMAIN, STORAGE_DIARY_KEY
from custom_components.poobots.habits import DAY_MS, HOUR_MS
from tests.diary_helpers import (
    Clock,
    Robot,
    async_setup_diary,
    box,
    cat,
    diary_of,
    drain,
    listen,
    of_type,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

LUNA = cat("Luna", 8.0)


@pytest.fixture(autouse=True)
def quick() -> Any:
    """The robot's values are all there at once: no need to wait for them."""
    with patch("custom_components.poobots.watcher.SETTLE_S", 0):
        yield


def _state(hass: HomeAssistant, unique_id: str) -> Any:
    entity_id = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, unique_id)
    assert entity_id
    return hass.states.get(entity_id)


async def _clean(
    hass: HomeAssistant, robot: Robot, clock: str, result: str = "Completed"
) -> None:
    robot.set("result", result)
    robot.set("cycle_seconds", 100)
    robot.set("peak", 350.0)
    robot.set("last_cycle", Clock.time(clock).isoformat())
    await drain(hass)


async def _fault(hass: HomeAssistant, robot: Robot, value: str) -> None:
    robot.set("fault", value)
    await drain(hass)


async def test_cleans_and_faults_are_kept_once_and_told(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("fault", "None")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    heard = listen(hass)
    robot.tell(Clock.time("09:58:00"), 8.0, 50)
    await clock.to("10:00:05")
    await _fault(hass, robot, "Pinch detected")
    await clock.to("10:00:08")
    await _fault(hass, robot, "None")
    await _clean(hass, robot, "10:00:08", "Stopped early")
    diary = diary_of(entry)
    assert diary.visits["BOX1"][0].cleaned is None  # a clean cut short cleans nothing

    message = of_type(heard, "robot")[-1]
    fault = {"at": clock.ms("10:00:05"), "kind": "Pinch detected", "seconds": 3}
    clean = {
        "at": clock.ms("10:00:08"),
        "seconds": 100,
        "result": "Stopped early",
        "peak": 350.0,
        "faults": ["Pinch detected"],
    }
    assert message == {"type": "robot", "cleans": [clean], "trouble": None, "faults": [fault]}
    everything = diary.everything(diary.boxes["BOX1"])
    assert (everything["cleans"], everything["faults"], everything["trouble"]) == (
        [clean],
        [fault],
        None,
    )

    told = len(of_type(heard, "robot"))
    robot.set("last_cycle", "unavailable")  # a restart, then the same told again
    await _clean(hass, robot, "10:00:08", "Stopped early")
    assert len(of_type(heard, "robot")) == told

    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    assert len(diary_of(entry).cleans["BOX1"]) == 1
    assert diary_of(entry).summary()[0]["faults"] == {"Pinch detected": 1}


async def test_a_fault_that_outlasts_a_restart_is_one_fault(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("fault", "None")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    await _fault(hass, robot, "Undervoltage")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    stored = hass_storage[STORAGE_DIARY_KEY]["data"]["BOX1"]
    assert stored["faults"] == [[clock.ms("10:00:00"), "Undervoltage", None]]
    await clock.to("10:00:30")
    await _fault(hass, robot, "ok")
    assert [(f.kind, f.seconds) for f in diary_of(entry).faults["BOX1"]] == [
        ("Undervoltage", 30)
    ]


async def test_a_fault_that_goes_out_of_sight_has_no_known_end(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("fault", "None")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    await _fault(hass, robot, "Undervoltage")
    await _fault(hass, robot, "unavailable")
    await _fault(hass, robot, "None")
    await clock.to("10:00:10")
    await _fault(hass, robot, "Undervoltage")  # a new one: it was seen to be gone
    assert [f.seconds for f in diary_of(entry).faults["BOX1"]] == [None, None]
    await _fault(hass, robot, "unavailable")
    await _fault(hass, robot, "Undervoltage")  # still the same
    assert len(diary_of(entry).faults["BOX1"]) == 2


@pytest.mark.parametrize(
    ("entities", "role", "bad", "good", "kind"),
    [
        ("Status Code", "sensor", "pd", "rdy", "Pinch detected"),
        ("Globe Motor Fault", "binary_sensor", "on", "off", "Globe motor fault"),
    ],
)
async def test_robots_without_a_fault_sensor(
    hass: HomeAssistant, entities: str, role: str, bad: str, good: str, kind: str
) -> None:
    robot = Robot(
        hass, "Other", {"says": (role, entities), "cycles": ("sensor", "Clean Cycle Count")}
    )
    robot.set("says", good)
    robot.set("cycles", 10)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    robot.set("says", bad)
    robot.set("says", good)
    robot.set("cycles", 11)
    await drain(hass)
    diary = diary_of(entry)
    assert [fault.kind for fault in diary.faults["BOX1"]] == [kind]
    (clean,) = diary.cleans["BOX1"]
    assert (clean.seconds, clean.result, clean.peak) == (None, None, None)


async def test_a_fault_that_keeps_coming_back_is_a_problem_of_the_box(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("fault", "None")
    await async_setup_diary(hass, LUNA, box(robot))
    assert _state(hass, "BOX1_recurring_fault").state == "off"
    for minute in range(3):
        await clock.to(f"10:0{minute}:05")
        await _fault(hass, robot, "Pinch detected")
        await _fault(hass, robot, "None")
        await clock.to(f"10:0{minute}:20")
        await _clean(hass, robot, f"10:0{minute}:20")
    state = _state(hass, "BOX1_recurring_fault")
    assert state.state == "on"
    assert {key: state.attributes[key] for key in ("fault", "cleans", "of", "tries", "level")} == {
        "fault": "Pinch detected",
        "cleans": 3,
        "of": 3,
        "tries": 1,
        "level": 1,
    }
    assert state.attributes["since"] == "2026-10-15T15:00:20+00:00"
    assert state.attributes["device_class"] == "problem"
    assert er.async_get(hass).async_get(state.entity_id).device_id == robot.device_id


async def test_a_cat_that_goes_again_and_again_is_a_problem(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("status", "Ready")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    heard = listen(hass)
    off = _state(hass, "LUNA_unusual_visits")
    assert (off.state, off.attributes["reason"], off.attributes["usual"]) == ("off", None, None)
    for minute in range(5):
        await clock.to(f"10:0{minute}:30")
        robot.tell(Clock.time(f"10:0{minute}:30"), 8.0, 20)
        await drain(hass)
    state = _state(hass, "LUNA_unusual_visits")
    assert state.state == "on"
    assert {key: state.attributes[key] for key in ("reason", "visits", "hours", "level")} == {
        "reason": "often",
        "visits": 5,
        "hours": 3,
        "level": 1,
    }
    assert state.attributes["since"] == "2026-10-15T15:04:30+00:00"
    habits = of_type(heard, "habits")
    assert len(habits) == 1  # only when something changed
    assert habits[0]["habits"] == {
        "LUNA": {
            "usual": None,
            "verdict": None,
            "alarm": {
                "reason": "often",
                "since": clock.ms("10:04:30"),
                "level": 1,
                "visits": 5,
                "hours": 3,
            },
        },
        "": {"usual": None, "verdict": None, "alarm": None},
    }
    await clock.tick(301)
    await clock.tick(301)
    assert len(of_type(heard, "habits")) == 1
    assert _state(hass, "LUNA_unusual_visits").last_updated == state.last_updated

    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    assert _state(hass, "LUNA_unusual_visits").attributes["since"] == state.attributes["since"]
    assert diary_of(entry).summary()[0]["alarms"] == {"often": 1}
    await clock.tick(DAY_MS / 1000)
    assert _state(hass, "LUNA_unusual_visits").state == "off"


@pytest.mark.parametrize(("away_min", "missed"), [(10, "on"), (40, "off")])
async def test_staying_away_counts_only_while_the_robot_could_see(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
    away_min: int,
    missed: str,
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    now = clock.ms("10:00:00")
    last = now - DAY_MS + 60_000
    visits = [[last - i * 6 * HOUR_MS, 50, 8.0, "LUNA", "weight", None] for i in range(20)]
    hass_storage[STORAGE_DIARY_KEY] = {
        "version": 1,
        "key": STORAGE_DIARY_KEY,
        "data": {
            "BOX1": {
                "since": now - 10 * DAY_MS,
                "visits": visits[::-1],
                "cleans": [],
                "faults": [],
                "usable": [last - DAY_MS, now - away_min * 60_000],
            }
        },
    }
    robot = Robot(hass)
    robot.set("status", "Ready")
    await async_setup_diary(hass, LUNA, box(robot))
    assert _state(hass, "LUNA_unusual_visits").state == "off"
    await clock.tick(301)
    state = _state(hass, "LUNA_unusual_visits")
    assert state.state == missed
    if missed == "on":
        assert (state.attributes["reason"], state.attributes["visits"]) == ("absent", 0)


async def test_a_robot_that_is_off_does_not_count_as_in_sight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("10:00:00")
    robot = Robot(hass)
    robot.set("status", "Powered Off")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    assert "BOX1" not in diary_of(entry)._usable
    robot.set("status", "Ready")
    await clock.tick(301)
    assert diary_of(entry)._usable["BOX1"] == [clock.ms("10:05:01")] * 2
