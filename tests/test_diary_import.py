"""A new litter box starts with what the recorder still has."""

from __future__ import annotations

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.poobots.const import DOMAIN, STORAGE_DIARY_KEY
from tests.diary_helpers import (
    Clock,
    Robot,
    async_setup_diary,
    box,
    cat,
    diary_of,
    until,
)

LUNA = cat("Luna", 8.0)
MILO = cat("Milo", 11.0)


async def test_what_the_recorder_still_has_is_taken_over_once(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    mock_bluetooth: None,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    await async_setup_component(hass, "recorder", {})
    clock = Clock(hass, freezer)
    await clock.start("08:00:00")
    robot = Robot(hass)
    robot.set("fault", "None")
    robot.set("entrance", "off")
    robot.tell(Clock.time("07:59:00"), 8.1, 50)
    # A robot that only counts its cleans.
    other = Robot(
        hass,
        "Other",
        {"last_visit": ("sensor", "Last Visit"), "cycles": ("sensor", "Clean Cycle Count")},
    )
    other.set("last_visit", Clock.time("07:59:00").isoformat())
    other.set("cycles", 10)
    await clock.tick(60)
    other.set("cycles", 11)
    robot.tell(Clock.time("08:00:30"), 11.2, 70)
    await clock.tick(60)
    robot.set("fault", "Pinch detected")
    await clock.tick(5)
    robot.set("fault", "None")
    robot.set("result", "Completed")
    robot.set("cycle_seconds", 120)
    robot.set("last_cycle", Clock.time("08:02:00").isoformat())
    await clock.tick(60)
    robot.set("last_visit", "unavailable")  # a restart, then the same told again
    robot.set("last_visit", Clock.time("08:00:30").isoformat())
    await clock.tick(60)
    robot.tell(Clock.time("08:03:00"), "unknown", 30)
    await clock.tick(20)
    robot.set("entrance", "on")
    await clock.tick(2)
    robot.set("entrance", "off")
    await clock.tick(33)
    robot.tell(Clock.time("08:04:30"), 8.0, 10)  # 5 s before to 5 s after: only looked in
    await async_wait_recording_done(hass)
    await clock.tick(1)

    entry = await async_setup_diary(hass, LUNA, MILO, box(robot), box(other, subentry_id="BOX2"))
    diary = diary_of(entry)
    await until(hass, lambda: len(diary.visits["BOX1"]) == 4 and diary.visits["BOX2"])
    await clock.tick(3)
    assert [(v.at, v.cleaned) for v in diary.visits["BOX2"]] == [
        (clock.ms("07:59:00"), clock.ms("08:01:00"))
    ]
    assert [(v.at, v.seconds, v.weight, v.cat, v.by, v.cleaned) for v in diary.visits["BOX1"]] == [
        (clock.ms("07:59:00"), 50, 8.1, "LUNA", "weight", clock.ms("08:02:00")),
        (clock.ms("08:00:30"), 70, 11.2, "MILO", "weight", clock.ms("08:02:00")),
        (clock.ms("08:03:00"), 30, None, None, None, None),
        (clock.ms("08:04:30"), 10, 8.0, "nobody", None, None),
    ]
    assert diary.everything(diary.boxes["BOX1"])["since"] == clock.ms("07:59:00")
    (clean,) = diary.cleans["BOX1"]
    assert (clean.at, clean.seconds, clean.result) == (clock.ms("08:02:00"), 120, "Completed")
    assert [(f.kind, f.seconds) for f in diary.faults["BOX1"]] == [("Pinch detected", 5)]
    assert [c.at for c in diary.cleans["BOX2"]] == [clock.ms("08:01:00")]
    event = er.async_get(hass).async_get_entity_id("event", DOMAIN, "BOX1_visit")
    assert hass.states.get(event).state == "unknown"  # no events for the past

    assert await hass.config_entries.async_reload(entry.entry_id)
    await clock.tick(3)
    assert len(diary_of(entry).visits["BOX1"]) == 4


async def test_a_diary_from_before_takes_over_cleans_and_leaves_the_visits(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    mock_bluetooth: None,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    await async_setup_component(hass, "recorder", {})
    clock = Clock(hass, freezer)
    await clock.start("08:00:00")
    robot = Robot(hass)
    robot.set("result", "Completed")
    robot.set("last_cycle", Clock.time("07:59:00").isoformat())
    await async_wait_recording_done(hass)
    await clock.tick(60)
    visit = [clock.ms("07:00:00"), 50, 8.0, "LUNA", "person", None]
    hass_storage[STORAGE_DIARY_KEY] = {
        "version": 1,
        "key": STORAGE_DIARY_KEY,
        "data": {"BOX1": {"since": clock.ms("07:00:00"), "visits": [visit]}},
    }

    entry = await async_setup_diary(hass, LUNA, box(robot))
    diary = diary_of(entry)
    await until(hass, lambda: diary.cleans["BOX1"])
    await clock.tick(3)
    assert [c.at for c in diary.cleans["BOX1"]] == [clock.ms("07:59:00")]
    assert [(v.at, v.by) for v in diary.visits["BOX1"]] == [(clock.ms("07:00:00"), "person")]
