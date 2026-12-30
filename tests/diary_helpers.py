"""A litter robot, its cats, a camera and a clock for the diary's tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from io import BytesIO
import tempfile
import time
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify
from PIL import Image
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.poobots.const import DOMAIN
from custom_components.poobots.diary import SUBSCRIBERS, Diary, Subscriber
from tests.ha_helpers import entry_data

# What the Poobots firmware calls its entities.
ENTITIES = {
    "inside": ("binary_sensor", "Weight Detected"),
    "entrance": ("binary_sensor", "Curtain Detected"),
    "last_visit": ("sensor", "Last Visit"),
    "weight": ("sensor", "Last Visit Weight"),
    "duration": ("sensor", "Last Visit Duration"),
    "status": ("sensor", "Status"),
    "last_cycle": ("sensor", "Last Cycle"),
    "result": ("sensor", "Last Cycle Result"),
    "cycle_seconds": ("sensor", "Last Cycle Duration"),
    "peak": ("sensor", "Last Cycle Peak Current"),
    "fault": ("sensor", "Fault"),
}


class Robot:
    """A robot of another integration: its device, entities and what they say."""

    def __init__(
        self,
        hass: HomeAssistant,
        name: str = "Poobot",
        entities: dict[str, tuple[str, str]] = ENTITIES,
    ) -> None:
        self.hass = hass
        owner = MockConfigEntry(domain="esphome", unique_id=name)
        owner.add_to_hass(hass)
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=owner.entry_id, identifiers={("esphome", name)}, name=name
        )
        self.device_id = device.id
        registry = er.async_get(hass)
        self.ids = {
            key: registry.async_get_or_create(
                domain,
                "esphome",
                f"{name}-{key}",
                config_entry=owner,
                device_id=device.id,
                original_name=original_name,
                suggested_object_id=f"{slugify(name)}_{slugify(original_name)}",
            ).entity_id
            for key, (domain, original_name) in entities.items()
        }

    def set(self, key: str, value: object, unit: str | None = None) -> None:
        attributes = {"unit_of_measurement": unit} if unit else {}
        self.hass.states.async_set(self.ids[key], str(value), attributes)

    def tell(self, left: datetime, weight: object, duration: object) -> None:
        """The firmware's report of a visit that has ended."""
        self.set("weight", weight, "lb")
        self.set("duration", duration, "s")
        self.set("last_visit", left.isoformat())


def cat(name: str, weight: float | None = None, **data: Any) -> dict[str, Any]:
    return {
        "subentry_id": name.upper(),
        "subentry_type": "cat",
        "title": name,
        "unique_id": name.casefold(),
        "data": {"name": name, **({"weight": weight} if weight else {}), **data},
    }


def box(
    robot: Robot, recogniser: str = "weight", subentry_id: str = "BOX1", **data: Any
) -> dict[str, Any]:
    return {
        "subentry_id": subentry_id,
        "subentry_type": "litter_box",
        "title": "Poobot",
        "unique_id": robot.device_id,
        "data": {"device_id": robot.device_id, "recogniser": recogniser, **data},
    }


async def drain(hass: HomeAssistant) -> None:
    """Let background work finish its executor jobs; it may still be sleeping."""
    for _ in range(4):
        await hass.async_block_till_done()
        await hass.loop.run_in_executor(None, time.sleep, 0.002)
    await hass.async_block_till_done()


async def until(hass: HomeAssistant, done: Callable[[], object]) -> None:
    for _ in range(500):
        if done():
            return
        await drain(hass)
    raise AssertionError("it never happened")


async def async_setup_diary(
    hass: HomeAssistant,
    *subentries: dict[str, Any],
    cert_mode: str = "esphome_only",
    media: bool = True,
) -> MockConfigEntry:
    if media:  # a media folder of its own: the test config folder is shared
        hass.config.media_dirs = {"local": tempfile.mkdtemp(prefix="poobots-media-")}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="Poobots",
        data=entry_data(cert_mode),
        subentries_data=subentries,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await drain(hass)
    return entry


def diary_of(entry: MockConfigEntry) -> Diary:
    diary: Diary = entry.runtime_data.diary
    return diary


def listen(hass: HomeAssistant, device_id: str | None = None) -> list[dict[str, Any]]:
    """Everything a card subscribed to the diary would be sent from now on."""
    got: list[dict[str, Any]] = []
    hass.data.setdefault(SUBSCRIBERS, set()).add(Subscriber(device_id, got.append))
    return got


def of_type(messages: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [message for message in messages if message["type"] == kind]


class Clock:
    """The robot's day: local time is UTC-5, the date 15 October 2026."""

    def __init__(self, hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
        self.hass = hass
        self.freezer = freezer

    @staticmethod
    def time(clock: str, day: int = 15) -> datetime:
        hours, minutes, seconds = map(int, clock.split(":"))
        return datetime(2026, 10, day, tzinfo=UTC) + timedelta(
            hours=hours + 5, minutes=minutes, seconds=seconds
        )

    def ms(self, clock: str, day: int = 15) -> int:
        return int(self.time(clock, day).timestamp() * 1000)

    @staticmethod
    def of(ms: int) -> str:
        """The other way round: what the robot's clock showed."""
        return (datetime.fromtimestamp(ms / 1000, UTC) - timedelta(hours=5)).strftime("%H:%M:%S")

    async def start(self, clock: str) -> None:
        await self.hass.config.async_set_time_zone("Etc/GMT+5")
        self.freezer.move_to(self.time(clock))

    async def to(self, clock: str, day: int = 15) -> None:
        """Let time pass, a second at a time."""
        target = self.time(clock, day)
        while (left := (target - datetime.now(UTC)).total_seconds()) > 0:
            await self.tick(min(left, 1))

    async def tick(self, seconds: float) -> None:
        self.freezer.tick(seconds)
        async_fire_time_changed(self.hass)
        await drain(self.hass)


def jpeg(size: tuple[int, int] = (800, 600), color: tuple[int, int, int] = (90, 90, 90)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class FakeKibble:
    """`kibble.identify_cat`, answering what the test says."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.calls: list[dict[str, Any]] = []
        self.answer: Any = {"answered": True, "cat": None, "confidence": None}
        self.wait: asyncio.Event | None = None
        hass.services.async_register(
            "kibble",
            "identify_cat",
            self._identify,
            supports_response=SupportsResponse.ONLY,
        )

    async def _identify(self, call: ServiceCall) -> dict[str, Any]:
        self.calls.append(dict(call.data))
        if self.wait:
            await self.wait.wait()
        answer = self.answer(len(self.calls)) if callable(self.answer) else self.answer
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    def says(self, name: str | None, confidence: float | None = 0.95) -> None:
        self.answer = {"answered": True, "cat": name, "confidence": confidence}

    @property
    def looks(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if "empty" not in call]
