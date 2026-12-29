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


@pytest.fixture
def sent(hass: HomeAssistant) -> list[str]:
    """Every message that would reach the phone."""
    messages: list[str] = []

    async def notify(call: ServiceCall) -> None:
        messages.append(call.data["message"])

    hass.services.async_register("notify", "notify", notify)
    return messages


async def test_each_visit_is_told(hass: HomeAssistant, clock: Pass, sent: list[str]) -> None:
    """Once, with what is known about it, and not again when Home Assistant comes back."""
    await _load(hass, "cat_visits.yaml")
    luna = {"event_type": "visit", "cat": "Luna", "weight": 8.04, "duration": 77}
    nobody_knows = {"event_type": "visit", "cat": None, "weight": None, "duration": None}
    for state, visit in (
        ("unknown", {}),
        ("2026-12-22T17:00:00.000+00:00", luna),
        ("unavailable", {}),
        ("2026-12-22T17:00:00.000+00:00", luna),
        ("2026-12-22T17:30:00.000+00:00", nobody_knows),
    ):
        hass.states.async_set("event.poobot_visit", state, visit)
        await _settle()
    assert sent == [
        "Luna was there for 77 seconds, 8.0 lb.",
        "A cat was there.",
    ]


async def test_a_cat_that_stays_away_is_told_once(
    hass: HomeAssistant, clock: Pass, sent: list[str]
) -> None:
    hass.states.async_set("sensor.luna_last_litter_box_visit", (NOON - timedelta(minutes=20)).isoformat())
    hass.states.async_set("sensor.milo_last_litter_box_visit", "unknown")
    await _load(hass, "cat_visits.yaml")
    for _ in range(23):
        await clock(3600)
    assert sent == []
    for _ in range(5):
        await clock(3600)
    assert sent == ["Luna has not been for a day. Please check."]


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
