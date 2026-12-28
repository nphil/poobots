"""Runs the example automations inside Home Assistant."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import async_fire_time_changed
import yaml

EXAMPLES = Path(__file__).parent.parent / "examples"
NOON = datetime(2026, 12, 22, 12, 0, tzinfo=dt_util.get_time_zone("America/New_York"))

type Pass = Callable[[float], Any]


async def _settle() -> None:
    """Lets everything happen that can. `async_block_till_done` would wait for a waiting automation."""
    for _ in range(50):
        await asyncio.sleep(0)


@pytest.fixture
async def clock(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> AsyncGenerator[Pass]:
    """Lets time pass, in the time zone of the house."""
    await hass.config.async_set_time_zone("America/New_York")
    freezer.move_to(NOON)

    async def let_pass(seconds: float) -> None:
        # Small steps, so a delay started by one timer is seen by the next.
        for _ in range(4):
            freezer.tick(timedelta(seconds=seconds / 4))
            async_fire_time_changed(hass)
            await _settle()

    yield let_pass
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)


async def _load(hass: HomeAssistant, name: str) -> None:
    config = yaml.safe_load((EXAMPLES / name).read_text())
    for domain, items in config.items():
        assert await async_setup_component(hass, domain, {domain: items})
    await hass.async_block_till_done()


def _count(hass: HomeAssistant) -> tuple[int, int]:
    return tuple(int(hass.states.get(f"counter.cat_{cat}_visits_today").state) for cat in "ab")


async def _visit(hass: HomeAssistant, clock: Pass, when: datetime, weight: str, unit: str = "lb") -> None:
    """Reports a visit the way the firmware does: the weight first, the time last."""
    hass.states.async_set("sensor.poobot_last_visit_weight", weight, {"unit_of_measurement": unit})
    hass.states.async_set("sensor.poobot_last_visit", when.astimezone(dt_util.UTC).isoformat())
    await _settle()
    await clock(12)


@pytest.fixture
async def visits(hass: HomeAssistant, clock: Pass) -> None:
    """The visit package with cats of 8 and 12 lb."""
    await _load(hass, "cat_visits.yaml")
    for cat, weight in (("a", 8), ("b", 12)):
        await hass.services.async_call(
            "input_number", "set_value", {"entity_id": f"input_number.cat_{cat}_weight", "value": weight}, blocking=True
        )
    # Home Assistant connects: the last visit of yesterday is already known.
    await _visit(hass, clock, NOON - timedelta(days=1), "8.0")
    assert _count(hass) == (0, 0)


async def test_every_visit_counts_once(hass: HomeAssistant, clock: Pass, visits: None) -> None:
    """Equal weights count, repeats after a reconnect do not."""
    now = dt_util.now()
    await _visit(hass, clock, now, "8.1")
    await _visit(hass, clock, now + timedelta(minutes=9), "8.1")
    assert _count(hass) == (2, 0)
    await _visit(hass, clock, now + timedelta(minutes=20), "11.7")
    assert _count(hass) == (2, 1)
    assert hass.states.get("input_number.cat_b_weight").state == "11.94", "one visit moves it a little"

    last = hass.states.get("sensor.poobot_last_visit").state
    for _ in range(3):
        for state in ("unavailable", last):
            hass.states.async_set("sensor.poobot_last_visit", state)
        await _settle()
    await clock(15)
    assert _count(hass) == (2, 1)


async def test_unclear_visits_are_left_out(hass: HomeAssistant, clock: Pass, visits: None) -> None:
    """A weight between the cats, or none at all, counts for nobody and holds nothing up."""
    now = dt_util.now()
    await _visit(hass, clock, now, "10.0")
    await _visit(hass, clock, now + timedelta(minutes=5), "unknown")
    assert _count(hass) == (0, 0)
    await _visit(hass, clock, now + timedelta(minutes=9), "12.1")
    assert _count(hass) == (0, 1)


async def test_a_visit_without_weight_does_not_borrow_the_next_one(
    hass: HomeAssistant, clock: Pass, visits: None
) -> None:
    """The firmware reports the next visit while the first still waits for a weight."""
    now = dt_util.now()
    hass.states.async_set("sensor.poobot_last_visit_weight", "unknown")
    hass.states.async_set("sensor.poobot_last_visit", now.astimezone(dt_util.UTC).isoformat())
    await _settle()
    await clock(3)
    await _visit(hass, clock, now + timedelta(minutes=5), "8.0")
    await clock(10)
    assert _count(hass) == (1, 0)


async def test_kilograms(hass: HomeAssistant, clock: Pass, visits: None) -> None:
    """A weight shown in kilograms still finds the right cat."""
    await _visit(hass, clock, dt_util.now(), "5.44", "kg")
    assert _count(hass) == (0, 1)
    assert hass.states.get("input_number.cat_b_weight").state == "12.0"


async def test_visits_belong_to_their_day(
    hass: HomeAssistant, clock: Pass, visits: None, freezer: FrozenDateTimeFactory
) -> None:
    """Midnight starts at zero, and a visit just before it is not counted for the new day."""
    await _visit(hass, clock, dt_util.now(), "8.0")
    assert _count(hass) == (1, 0)
    midnight = NOON.replace(hour=0) + timedelta(days=1)
    freezer.move_to(midnight - timedelta(seconds=1))
    async_fire_time_changed(hass)
    await clock(4)
    assert _count(hass) == (0, 0)
    await _visit(hass, clock, midnight - timedelta(seconds=20), "8.0")
    assert _count(hass) == (0, 0)
    await _visit(hass, clock, midnight + timedelta(seconds=20), "8.0")
    assert _count(hass) == (1, 0)


async def test_a_missed_midnight(
    hass: HomeAssistant, clock: Pass, visits: None, freezer: FrozenDateTimeFactory
) -> None:
    """Home Assistant was off at midnight: the first visit starts the new day."""
    await _visit(hass, clock, dt_util.now(), "8.0")
    await hass.services.async_call("automation", "turn_off", {"entity_id": "all"}, blocking=True)
    freezer.move_to(NOON + timedelta(days=1))
    await hass.services.async_call("automation", "turn_on", {"entity_id": "all"}, blocking=True)
    assert _count(hass) == (1, 0)
    await _visit(hass, clock, dt_util.now(), "12.0")
    assert _count(hass) == (0, 1)


async def test_a_problem_older_than_the_automation(hass: HomeAssistant, clock: Pass) -> None:
    """Home Assistant started with the drawer already full: no change will ever come."""
    sent: list[str] = []

    async def notify(call: ServiceCall) -> None:
        sent.append(call.data["message"])

    hass.services.async_register("notify", "notify", notify)
    hass.states.async_set("binary_sensor.poobot_waste_drawer_full", "on")
    hass.states.async_set("sensor.poobot_fault", "None")
    await _load(hass, "alerts.yaml")
    hass.bus.async_fire("automation_reloaded")
    await clock(60)
    assert sent == ["The waste drawer is full. Empty it before the robot has cleaned twice more, then it stops."]
    hass.bus.async_fire("automation_reloaded")
    await clock(60)
    assert len(sent) == 1


async def test_alerts_tell_everything_once(hass: HomeAssistant, clock: Pass) -> None:
    """New problems are announced, lasting ones are not repeated after a reconnect."""
    sent: list[str] = []

    async def notify(call: ServiceCall) -> None:
        sent.append(call.data["message"])

    hass.services.async_register("notify", "notify", notify)
    await _load(hass, "alerts.yaml")
    healthy = {
        "binary_sensor.poobot_cleaning_overdue": "off",
        "binary_sensor.poobot_waste_drawer_full": "off",
        "binary_sensor.poobot_hopper_empty": "off",
        "binary_sensor.poobot_mainboard_link": "on",
        "sensor.poobot_fault": "None",
    }

    async def report(**changes: str) -> None:
        for entity, state in healthy.items():
            healthy[entity] = changes.get(entity.split("poobot_")[1], state)
            hass.states.async_set(entity, healthy[entity])
        await _settle()
        await clock(60)

    async def reconnect() -> None:
        for entity in healthy:
            hass.states.async_set(entity, "unavailable")
        await _settle()
        await clock(60)

    await report()
    assert sent == []
    # It began while Home Assistant was away.
    await reconnect()
    await report(waste_drawer_full="on")
    assert sent == ["The waste drawer is full. Empty it before the robot has cleaned twice more, then it stops."]
    await reconnect()
    await report()
    assert len(sent) == 1

    await report(cleaning_overdue="on", mainboard_link="off", fault="Pinch detected")
    assert len(sent) == 4 and "The litter box stopped: Pinch detected" in sent
    await report(fault="Globe motor disconnected")
    assert sent[-1] == "The litter box stopped: Globe motor disconnected"

    # The robot connects while Home Assistant looks: still known, although it has lasted only seconds.
    await reconnect()
    hass.bus.async_fire("automation_reloaded")
    await clock(28)
    await report()
    await clock(60)
    assert len(sent) == 5

    # A flicker is no problem, not even when another one makes it look.
    hass.states.async_set("binary_sensor.poobot_hopper_empty", "on")
    hass.bus.async_fire("automation_reloaded")
    await clock(20)
    hass.states.async_set("binary_sensor.poobot_hopper_empty", "off")
    await clock(60)
    assert len(sent) == 5

    # Solved, and then it happens again.
    await report(waste_drawer_full="off", cleaning_overdue="off", mainboard_link="on", fault="None")
    assert len(sent) == 5
    await report(waste_drawer_full="on")
    assert len(sent) == 6
