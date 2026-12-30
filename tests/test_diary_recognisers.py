"""The ways of telling the cats apart, and what the camera keeps."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import timedelta
from io import BytesIO
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import media_source
from homeassistant.components.http.auth import async_sign_path
from homeassistant.components.media_player import BrowseError
from homeassistant.components.media_source import Unresolvable
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from PIL import Image
import pytest
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.poobots.const import DOMAIN
from custom_components.poobots.pictures import async_camera_image, crop_jpeg
from tests.diary_helpers import (
    Clock,
    FakeKibble,
    Robot,
    async_setup_diary,
    box,
    cat,
    diary_of,
    drain,
    jpeg,
    listen,
    of_type,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

LUNA = cat("Luna", 8.0, looks="black, short hair", fur_at_night=40)
MILO = cat("Milo", 11.0, fur_at_night=180)
CAMERA = "camera.litter_corner"
AREA = {"left": 25.0, "top": 0.0, "width": 50.0, "height": 50.0}


@pytest.fixture
def camera() -> Generator[AsyncMock]:
    with patch(
        "custom_components.poobots.watcher.async_camera_image",
        AsyncMock(return_value=jpeg((1600, 1200))),
    ) as mock:
        yield mock


def _pictured(entry: Any, visit: Any) -> bool:
    return diary_of(entry).shelf.has("BOX1", visit.id, ".jpg")


async def _start(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, recogniser: str, **data: Any
) -> tuple[Clock, Robot, Any]:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    robot.set("status", "Clean Cycle")
    entry = await async_setup_diary(
        hass, LUNA, MILO, box(robot, recogniser, **{"camera": CAMERA, "area": AREA, **data})
    )
    return clock, robot, entry


async def _enter(clock: Clock, robot: Robot, at: str) -> None:
    await clock.to(at)
    robot.set("inside", "on")
    await drain(clock.hass)


async def _leave_and_tell(
    clock: Clock, robot: Robot, left: str, told: str, weight: object = "unknown"
) -> None:
    await clock.to(left)
    robot.set("inside", "off")
    await drain(clock.hass)
    await clock.to(told)
    robot.tell(Clock.time(left), weight, int((Clock.time(left) - Clock.time("12:00:00")).seconds))
    await clock.tick(3)


def _issue(hass: HomeAssistant) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, "recogniser_unavailable_BOX1")


async def test_the_camera_names_the_cat_and_its_picture_is_kept_two_weeks(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_client: ClientSessionGenerator,
    hass_client_no_auth: ClientSessionGenerator,
    camera: AsyncMock,
) -> None:
    kibble = FakeKibble(hass)
    kibble.says("Luna")
    clock, robot, entry = await _start(hass, freezer, "kibble", hint="grey floor")
    heard = listen(hass)
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:00:30")
    # Two looks that agree settle it.
    assert len(kibble.looks) == 2
    assert kibble.looks[0] == {
        "entity_id": CAMERA,
        "area": AREA,
        "scene": "grey floor",
        "fur_at_night": {"Luna": 40, "Milo": 180},
    }
    assert of_type(heard, "inside")[-1]["inside"]["cat"] == "LUNA"
    # The weight says Milo; what was seen counts first.
    await _leave_and_tell(clock, robot, "12:00:40", "12:01:20", 11.0)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by, _pictured(entry, visit)) == ("LUNA", "camera", True)

    path = f"/api/poobots/visit/BOX1/{visit.id}"
    client = await hass_client()
    response = await client.get(async_sign_path(hass, path, timedelta(minutes=5)))
    assert response.status == 200
    assert response.headers["Content-Type"] == "image/jpeg"
    picture = Image.open(BytesIO(await response.read()))
    assert picture.size == (640, 480)  # the area of the 1600x1200 picture, made smaller
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(path)).status == 401
    for missing in ("nope", "no.pe"):
        url = async_sign_path(hass, f"/api/poobots/visit/BOX1/{missing}", timedelta(minutes=5))
        assert (await client.get(url)).status == 404

    freezer.tick(timedelta(days=15))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    assert not _pictured(entry, visit)
    assert not diary_of(entry).shelf.path("BOX1", visit.id, ".jpg").exists()


async def test_two_cats_seen_leave_the_weight_to_decide(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    kibble.answer = lambda call: {"answered": True, "cat": "Luna" if call % 2 else "Milo"}
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:01:00")
    assert len(kibble.looks) == 15  # never more
    await _leave_and_tell(clock, robot, "12:01:00", "12:01:40", 11.1)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by) == ("MILO", "weight")


# On top of the robot a cat is on the scale too, and from there the camera takes it for the other
# one. The first is a real visit, 30 December 2026.
ON_TOP = "00:40 inside on, 00:41 inside off, 00:45 inside on, 00:59 inside off, 01:06 inside on"
INSIDE = (
    "01:08 entrance on, 01:08 looks Luna, 01:12 entrance off, "
    "01:25 entrance on, 02:07 entrance off, 02:07 inside off"
)


@pytest.mark.parametrize(
    ("story", "named", "color"),
    [
        (f"{ON_TOP}, {INSIDE}", ("LUNA", "camera"), "black"),
        (f"00:40 inside on, {INSIDE}", ("LUNA", "camera"), "black"),
        (
            "00:39 looks nobody, 00:40 inside on, 00:41 entrance on, 00:45 entrance off, "
            "00:47 entrance on, 00:49 entrance off, 00:50 looks Milo, 01:10 inside off",
            ("LUNA", "weight"),
            "grey",
        ),
        (
            "00:40 inside on, 00:50 inside off, 01:06 looks Luna, 01:06 inside on, "
            "02:07 inside off",
            ("LUNA", "camera"),
            "black",
        ),
    ],
    ids=["steps off before", "never steps off", "on top afterwards", "no lasers"],
)
async def test_a_cat_on_top_of_the_robot_is_not_the_one_inside(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    camera: AsyncMock,
    story: str,
    named: tuple[str, str],
    color: str,
) -> None:
    looks = {"Milo": (230, 230, 230), "Luna": (10, 10, 10), "nobody": (90, 90, 90)}
    kibble = FakeKibble(hass)
    clock, robot, entry = await _start(hass, freezer, "kibble")
    if "entrance" in story:
        robot.set("entrance", "off")

    def look_like(name: str) -> None:
        kibble.says(None if name == "nobody" else name)
        camera.return_value = jpeg((1600, 1200), looks[name])

    look_like("Milo")
    steps = [step.split() for step in story.split(", ")]
    for at, what, value in steps:
        await clock.to(f"12:{at}")
        if what == "looks":
            look_like(value)
        else:
            robot.set(what, value)
        await drain(hass)
    left = Clock.time(f"12:{steps[-1][0]}")
    await clock.tick(30)
    robot.tell(left, 8.0, (left - Clock.time("12:00:40")).seconds)
    await clock.tick(3)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by) == named
    # The picture that is kept shows the cat inside as well.
    with Image.open(diary_of(entry).shelf.path("BOX1", visit.id, ".jpg")) as picture:
        shade = picture.convert("L").getpixel((10, 10))
    assert {"black": shade < 40, "grey": 60 < shade < 120}[color]


@pytest.mark.parametrize(
    "answer",
    [("Luna", 0.6), (None, None), ("Rufus", 0.99)],
    ids=["unsure", "no cat", "unknown name"],
)
async def test_weak_answers_name_nobody(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    camera: AsyncMock,
    answer: tuple[str | None, float | None],
) -> None:
    kibble = FakeKibble(hass)
    kibble.says(*answer)
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    await _leave_and_tell(clock, robot, "12:00:15", "12:00:45")
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by) == (None, None)
    assert _pictured(entry, visit)  # still worth a look by a person


async def test_an_answer_that_comes_after_the_cat_left_does_not_count(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    kibble.says("Luna")
    kibble.wait = asyncio.Event()
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    await _leave_and_tell(clock, robot, "12:00:14", "12:00:17")
    kibble.wait.set()
    await clock.tick(2)
    visit = diary_of(entry).visits["BOX1"][0]
    assert visit.cat is None
    assert len(kibble.looks) == 1


async def test_the_camera_looks_again_after_a_lost_connection(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    robot.set("inside", "unavailable")
    await drain(hass)
    kibble.says("Luna")
    await _enter(clock, robot, "12:00:20")
    await _leave_and_tell(clock, robot, "12:00:30", "12:01:05")
    assert [visit.cat for visit in diary_of(entry).visits["BOX1"]] == ["LUNA"]


async def test_the_next_cat_may_come_before_the_last_visit_is_told(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    kibble.says("Luna")
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:00:30")
    robot.set("inside", "off")
    await drain(hass)
    kibble.says("Milo")
    await _enter(clock, robot, "12:00:45")
    await clock.to("12:01:00")
    robot.tell(Clock.time("12:00:30"), "unknown", 20)  # about Luna, told while Milo is in
    await clock.tick(3)
    await _leave_and_tell(clock, robot, "12:01:10", "12:01:45")
    assert [visit.cat for visit in diary_of(entry).visits["BOX1"]] == ["LUNA", "MILO"]


async def test_a_recogniser_that_fails_is_reported_and_the_weight_still_works(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    kibble.answer = {"answered": False}
    clock, robot, entry = await _start(hass, freezer, "kibble")
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:00:20")
    assert len(kibble.looks) == 3
    assert _issue(hass) is not None
    assert _issue(hass).translation_placeholders == {"name": "Poobot"}
    await _leave_and_tell(clock, robot, "12:00:20", "12:00:55", 8.0)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by, _pictured(entry, visit)) == ("LUNA", "weight", True)

    # A kept report survives a reload, and goes with the next answer.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await drain(hass)
    assert _issue(hass) is not None
    kibble.answer = RuntimeError("camera asleep")
    await _enter(clock, robot, "12:02:00")
    robot.set("inside", "off")
    kibble.says(None)
    await _enter(clock, robot, "12:03:00")
    await clock.tick(3)
    assert _issue(hass) is None


async def test_a_missing_recogniser_is_reported_at_once_but_pictures_are_kept(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    clock, robot, entry = await _start(hass, freezer, "kibble")  # KibbleOS is not there
    await _enter(clock, robot, "12:00:10")
    assert _issue(hass) is not None
    await _leave_and_tell(clock, robot, "12:00:20", "12:00:55", 8.0)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by, _pictured(entry, visit)) == ("LUNA", "weight", True)
    assert camera.await_count == 2

    hass.config_entries.async_remove_subentry(entry, "BOX1")
    await drain(hass)
    assert _issue(hass) is None


async def test_no_picture_is_taken_when_none_is_needed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    clock, robot, entry = await _start(hass, freezer, "weight", keep_pictures=False)
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:00:20")
    camera.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_the_empty_box_is_shown_when_all_is_quiet(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    kibble = FakeKibble(hass)
    clock, robot, _ = await _start(hass, freezer, "kibble")

    def empties() -> int:
        return sum(1 for call in kibble.calls if call.get("empty"))

    robot.set("status", "Ready")
    await clock.to("12:02:30")
    assert empties() == 0  # not yet quiet for three minutes
    await clock.to("12:03:05")
    assert kibble.calls == [{"entity_id": CAMERA, "area": AREA, "empty": True}]

    robot.set("status", "Cat Sensor Interrupt")
    await _enter(clock, robot, "12:19:30")
    robot.set("status", "Ready")
    await clock.to("12:20:10")  # the twenty minute round: somebody is inside
    assert empties() == 1
    robot.set("inside", "off")
    robot.set("status", "Clean Cycle")
    kibble.answer = RuntimeError("asleep")
    robot.set("status", "Ready")
    await clock.tick(200)
    assert empties() == 2
    assert _issue(hass) is None


async def test_an_ai_task_is_shown_the_cropped_picture(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    await async_setup_component(hass, "media_source", {})
    asked: list[tuple[dict[str, Any], tuple[int, int], str]] = []
    answer: dict[str, Any] = {"data": {"cat": "Milo"}}

    async def generate_data(call: ServiceCall) -> dict[str, Any]:
        address = call.data["attachments"][0]["media_content_id"]
        image = await media_source.async_get_media_image(hass, address)
        assert image is not None
        asked.append((dict(call.data), Image.open(BytesIO(image.content)).size, address))
        return dict(answer)

    hass.services.async_register(
        "ai_task", "generate_data", generate_data, supports_response=SupportsResponse.ONLY
    )
    hass.states.async_set("ai_task.local_ollama", "unknown", {"supported_features": 3})
    clock, robot, entry = await _start(
        hass, freezer, "ai_task", ai_task_entity="ai_task.local_ollama", hint="grey floor"
    )
    await _enter(clock, robot, "12:00:10")
    await clock.to("12:00:20")
    data, size, address = asked[0]
    assert size == (640, 480)
    assert data["entity_id"] == "ai_task.local_ollama"
    assert "- Luna: black, short hair" in data["instructions"]
    assert "About the place: grey floor" in data["instructions"]
    assert data["structure"]["cat"]["selector"]["select"]["options"] == [
        "Luna",
        "Milo",
        "none",
        "unsure",
    ]
    assert len(asked) == 2
    # The picture is only there while it is being looked at.
    with pytest.raises(Unresolvable):
        await media_source.async_get_media_image(hass, address)
    with pytest.raises(Unresolvable):
        await media_source.async_resolve_media(hass, address, None)
    listing = await media_source.async_browse_media(hass, f"media-source://{DOMAIN}")
    assert listing.children == []
    with pytest.raises(BrowseError):
        await media_source.async_browse_media(hass, address)
    await _leave_and_tell(clock, robot, "12:00:20", "12:00:55", 8.0)
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by) == ("MILO", "camera")

    # An answer without data, and no usable picture, are both failures.
    answer.clear()
    await _enter(clock, robot, "12:02:00")
    await clock.to("12:02:10")
    assert _issue(hass) is not None
    robot.set("inside", "off")
    camera.return_value = b"not a picture"
    await _enter(clock, robot, "12:03:00")
    await clock.to("12:03:10")
    assert _issue(hass) is not None


async def test_a_sensor_that_says_a_name(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, camera: AsyncMock
) -> None:
    hass.states.async_set("sensor.who", "nobody here")
    clock, robot, entry = await _start(
        hass, freezer, "entity", who_entity="sensor.who", keep_pictures=False
    )
    heard = listen(hass)
    visits = diary_of(entry).visits["BOX1"]

    # Said just before the cat stepped on the scale.
    await clock.to("12:00:05")
    hass.states.async_set("sensor.who", "Luna seen")
    await _enter(clock, robot, "12:00:12")
    assert of_type(heard, "inside")[-1]["inside"]["cat"] == "LUNA"
    await _leave_and_tell(clock, robot, "12:00:30", "12:01:05", 11.0)
    assert (visits[-1].cat, visits[-1].by) == ("LUNA", "entity")

    # Said while inside; "Milos" is not Milo, and coming back from unavailable says nothing.
    await _enter(clock, robot, "12:03:00")
    hass.states.async_set("sensor.who", "Milos")
    hass.states.async_set("sensor.who", "unavailable")
    hass.states.async_set("sensor.who", "Milo")
    await drain(hass)
    assert of_type(heard, "inside")[-1]["inside"]["cat"] is None
    hass.states.async_set("sensor.who", "it is milo!")
    await drain(hass)
    assert of_type(heard, "inside")[-1]["inside"]["cat"] == "MILO"
    await _leave_and_tell(clock, robot, "12:03:20", "12:03:55", 8.0)
    assert (visits[-1].cat, visits[-1].by) == ("MILO", "entity")

    # A sensor that is gone is reported; the scale decides.
    hass.states.async_remove("sensor.who")
    await _enter(clock, robot, "12:05:00")
    await _leave_and_tell(clock, robot, "12:05:20", "12:05:55", 8.0)
    assert _issue(hass) is not None
    assert (visits[-1].cat, visits[-1].by) == ("LUNA", "weight")


async def test_an_event_that_names_the_cat_in_an_attribute(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set("event.who", "unknown", {"friendly_name": "Milo's flap"})
    clock, robot, entry = await _start(
        hass, freezer, "entity", who_entity="event.who", camera=None, keep_pictures=False
    )
    await _enter(clock, robot, "12:00:10")
    hass.states.async_set(
        "event.who",
        "2026-10-15T17:00:11+00:00",
        {"friendly_name": "Milo's flap", "event_types": ["seen"], "cats": ["Luna"]},
    )
    await _leave_and_tell(clock, robot, "12:00:30", "12:01:05")
    visit = diary_of(entry).visits["BOX1"][0]
    assert (visit.cat, visit.by) == ("LUNA", "entity")
    assert er.async_get(hass).async_get_entity_id("event", DOMAIN, "BOX1_visit")


async def test_the_camera_is_asked_through_home_assistant(hass: HomeAssistant) -> None:
    get_image = AsyncMock(return_value=SimpleNamespace(content=b"jpeg"))
    camera = SimpleNamespace(async_get_image=get_image)
    with patch.dict(sys.modules, {"homeassistant.components.camera": camera}):
        assert await async_camera_image(hass, CAMERA) == b"jpeg"
        get_image.side_effect = TimeoutError
        assert await async_camera_image(hass, CAMERA) is None
    get_image.assert_awaited_with(hass, CAMERA, timeout=10)


def test_a_picture_that_cannot_be_read_is_not_kept() -> None:
    assert crop_jpeg(b"junk", AREA) is None
