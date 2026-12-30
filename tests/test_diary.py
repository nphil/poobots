"""The diary of visits: what counts as one, who it was by weight, and who hears of it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.poobots import async_remove_config_entry_device
from custom_components.poobots.const import DOMAIN, STORAGE_DIARY_KEY
from custom_components.poobots.diagnostics import async_get_config_entry_diagnostics
from custom_components.poobots.roles import find_roles
from custom_components.poobots.visits import Cat, Visit, cat_by_weight, usual_weights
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
    until,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

LUNA = cat("Luna", 8.0)
MILO = cat("Milo", 11.0)


@pytest.fixture
def quick() -> Any:
    """The robot's values are all there at once: no need to wait for them."""
    with patch("custom_components.poobots.watcher.SETTLE_S", 0):
        yield


async def _visit(hass: HomeAssistant, robot: Robot, weight: float, ago: int = 0) -> None:
    robot.tell(datetime.now(UTC) - timedelta(seconds=ago), weight, 60)
    await drain(hass)


async def test_the_recorded_visits_are_written_once_and_named(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("15:30:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    entry = await async_setup_diary(hass, LUNA, MILO, box(robot))
    heard = listen(hass)
    diary = diary_of(entry)
    event = er.async_get(hass).async_get_entity_id("event", DOMAIN, "BOX1_visit")
    assert event is not None
    # The event lives on the robot's own device, not on a second one.
    assert er.async_get(hass).async_get(event).device_id == robot.device_id

    # A short visit that the robot tells without a weight.
    await clock.to("15:33:33")
    robot.set("inside", "on")
    await drain(hass)
    assert of_type(heard, "inside")[-1]["inside"] == {"since": clock.ms("15:33:33"), "cat": None}
    await clock.to("15:34:15")
    robot.set("inside", "off")
    await drain(hass)
    assert of_type(heard, "inside")[-1]["inside"] is None
    await clock.to("15:34:45")
    robot.tell(Clock.time("15:34:15"), "unknown", 42)
    await clock.to("15:34:48")
    first = diary.visits["BOX1"][0]
    assert (first.seconds, first.weight, first.cat, first.by) == (42, None, None, None)

    await clock.to("15:35:06")
    robot.set("inside", "on")
    await clock.to("15:37:53")
    robot.set("inside", "off")
    await clock.to("15:38:38")
    robot.tell(Clock.time("15:37:53"), 8.11, 168)
    await clock.to("15:38:41")
    assert len(diary.visits["BOX1"]) == 2
    second = of_type(heard, "visit")[-1]["visit"]
    assert second == {
        "id": second["id"],
        "at": clock.ms("15:37:53"),
        "seconds": 168,
        "weight": 8.11,
        "cat": "LUNA",
        "by": "weight",
        "cleaned": None,
        "picture": False,
        "video": False,
    }
    assert int(second["id"], 36) == clock.ms("15:37:53") // 1000

    state = hass.states.get(event)
    assert state.attributes["event_type"] == "visit"
    assert state.attributes["cat"] == "Luna"
    assert state.attributes["recognised_by"] == "weight"
    assert state.attributes["duration"] == 168
    assert state.attributes["ended_at"] == Clock.time("15:37:53").isoformat()
    assert hass.states.get("sensor.luna_last_litter_box_visit").state == Clock.time(
        "15:37:53"
    ).isoformat(timespec="seconds")
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "1"
    assert float(hass.states.get("sensor.luna_weight").state) == 8.11
    assert hass.states.get("sensor.milo_litter_box_visits_today").state == "0"
    # Told again, as after a lost connection: nothing new.
    robot.set("last_visit", "unavailable")
    robot.tell(Clock.time("15:37:53"), 8.11, 168)
    await clock.to("15:38:50")
    assert len(diary.visits["BOX1"]) == 2


async def test_a_cat_that_only_looks_in_is_no_visit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("17:24:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    robot.set("entrance", "off")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    event = er.async_get(hass).async_get_entity_id("event", DOMAIN, "BOX1_visit")

    async def stay(start: str, left: str, *entrance: tuple[str, str]) -> None:
        await clock.to(start)
        robot.set("inside", "on")
        for at, state in entrance:
            await clock.to(at)
            robot.set("entrance", state)
        await clock.to(left)
        robot.set("inside", "off")
        await clock.tick(30)
        seconds = (Clock.time(left) - Clock.time(start)).total_seconds()
        robot.tell(Clock.time(left), 8.0, seconds)
        await clock.tick(3)

    def counted() -> list[str]:
        diary = diary_of(entry)
        visits = diary.everything(diary.boxes["BOX1"])["visits"]
        return [Clock.of(visit["at"]) for visit in visits]

    # On the step for 10 s, with the head in twice: a real one, 28 December 2026.
    looks = (("17:24:28", "on"), ("17:24:30", "off"), ("17:24:35", "on"), ("17:24:36", "off"))
    await stay("17:24:27", "17:24:37", *looks)
    assert counted() == []
    assert hass.states.get(event).state == "unknown"
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "0"
    # The robot still tells it after a restart, when nobody knows any more how it was.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await clock.tick(3)
    assert counted() == []

    # The shortest real visit of that week.
    await stay("17:30:00", "17:30:16", ("17:30:02", "on"), ("17:30:13", "off"))
    assert counted() == ["17:30:16"]
    # Where the lasers say nothing, or are not heard all the time, the robot's word counts.
    await stay("17:40:00", "17:40:30")
    await stay("17:50:00", "17:50:30", ("17:50:02", "on"), ("17:50:04", "unavailable"))
    robot.set("entrance", "off")
    assert counted() == ["17:30:16", "17:40:30", "17:50:30"]
    # So does somebody who was there.
    await clock.to("18:00:00")
    robot.set("inside", "on")
    await clock.to("18:00:05")
    robot.set("entrance", "on")
    await clock.to("18:00:06")
    robot.set("entrance", "off")
    assert diary_of(entry).name_visit("BOX1", "LUNA", "person", None)
    await stay("18:00:07", "18:00:20")
    assert counted()[-1] == "18:00:20"


async def test_a_restart_counts_nothing_twice_and_catches_up(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    robot.tell(Clock.time("11:00:00"), 8.0, 50)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    # A box's first start takes over what the robot says now, without an event.
    await clock.to("12:00:03")
    assert [visit.cat for visit in diary_of(entry).visits["BOX1"]] == ["LUNA"]
    event = er.async_get(hass).async_get_entity_id("event", DOMAIN, "BOX1_visit")
    assert hass.states.get(event).state == "unknown"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await clock.to("12:00:06")
    assert len(diary_of(entry).visits["BOX1"]) == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    robot.tell(Clock.time("11:59:00"), 8.2, 40)  # while Home Assistant was away
    assert await hass.config_entries.async_setup(entry.entry_id)
    await clock.to("12:00:12")
    assert [visit.at for visit in diary_of(entry).visits["BOX1"]] == [
        clock.ms("11:00:00"),
        clock.ms("11:59:00"),
    ]
    assert hass.states.get(event).attributes["cat"] == "Luna"


async def test_values_about_a_later_visit_are_not_taken(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    robot.tell(Clock.time("11:58:00"), 8.0, 50)
    await clock.tick(1)
    robot.tell(Clock.time("11:59:00"), 8.3, 60)
    await clock.to("12:00:06")
    assert [(v.weight, v.seconds) for v in diary_of(entry).visits["BOX1"]] == [
        (None, None),
        (8.3, 60),
    ]


async def test_robot_without_last_visit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(
        hass,
        entities={
            "inside": ("binary_sensor", "Cat Detected"),
            "cat_weight": ("sensor", "Pet Weight"),
        },
    )
    robot.set("inside", "off")
    robot.set("cat_weight", 3.6, "kg")
    entry = await async_setup_diary(hass, LUNA, MILO, box(robot))
    visits = diary_of(entry).visits["BOX1"]

    await clock.to("12:01:00")
    robot.set("inside", "on")
    await clock.to("12:01:20")
    robot.set("inside", "off")
    await clock.to("12:01:40")  # back within half a minute: still the same visit
    robot.set("inside", "on")
    await clock.to("12:02:00")
    robot.set("inside", "off")
    await clock.to("12:02:03")
    robot.set("cat_weight", 5.0, "kg")  # 11.02 lb, weighed after the cat left
    await clock.to("12:02:29")
    assert visits == []
    await clock.to("12:02:32")
    assert [(v.at, v.seconds, v.weight, v.cat) for v in visits] == [
        (clock.ms("12:02:00"), 60, 11.02, "MILO")
    ]

    # Going unavailable ends nothing, and coming back begins nothing.
    await clock.to("12:05:00")
    robot.set("inside", "on")
    await clock.to("12:05:10")
    robot.set("inside", "unavailable")
    await clock.to("12:05:20")
    robot.set("inside", "off")
    robot.set("inside", "unknown")
    robot.set("inside", "on")
    robot.set("inside", "off")
    await clock.to("12:06:30")
    assert len(visits) == 1

    # A visit still waiting when the integration stops is written then.
    robot.set("inside", "on")
    await clock.to("12:06:45")
    robot.set("inside", "off")
    await drain(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert len(visits) == 2


async def test_litterrobot_tells_who_is_inside_by_its_status_code(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass, entities={"status_code": ("sensor", "Status Code")})
    robot.set("status_code", "rdy")
    entry = await async_setup_diary(hass, LUNA, box(robot))
    heard = listen(hass)
    robot.set("status_code", "cd")
    await clock.to("12:00:30")
    robot.set("status_code", "ccp")
    await clock.to("12:01:05")
    assert [message["inside"] is not None for message in of_type(heard, "inside")] == [True, False]
    assert [visit.seconds for visit in diary_of(entry).visits["BOX1"]] == [30]


async def test_a_robot_that_is_already_occupied_at_start(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass, entities={"inside": ("binary_sensor", "Cat Detected")})
    robot.set("inside", "on")
    entry = await async_setup_diary(hass, box(robot))
    await clock.to("12:00:20")
    robot.set("inside", "off")
    await clock.to("12:00:55")
    assert [visit.seconds for visit in diary_of(entry).visits["BOX1"]] == [20]


def test_entities_are_found_by_what_they_are_not_by_what_they_are_called(
    hass: HomeAssistant,
) -> None:
    robot = Robot(
        hass,
        entities={
            "status": ("sensor", "Robot Status"),
            "hopper": ("sensor", "Hopper Status"),
            "cycles": ("sensor", "Total Cycles"),
            "weight": ("sensor", "Last Visit Weight"),
            "visit": ("sensor", "Last Visit"),
        },
    )
    registry = er.async_get(hass)
    registry.async_update_entity(robot.ids["visit"], new_entity_id="sensor.renamed_by_me")
    assert find_roles(hass, robot.device_id) == {
        "status": robot.ids["status"],
        "clean_cycles": robot.ids["cycles"],
        "visit_weight": robot.ids["weight"],
        "last_visit": "sensor.renamed_by_me",
    }
    # Without a known name the end of the entity id still tells; "hopper status" is no status.
    bare = Robot(hass, "Box", {"hopper": ("sensor", "Hopper Status")})
    registry.async_update_entity(bare.ids["hopper"], new_entity_id="sensor.box_hopper_status")
    assert "status" not in find_roles(hass, bare.device_id)


async def test_a_renamed_entity_is_followed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    er.async_get(hass).async_update_entity(
        robot.ids["last_visit"], new_entity_id="sensor.kitchen_box_visit"
    )
    await drain(hass)
    robot.ids["last_visit"] = "sensor.kitchen_box_visit"
    robot.tell(Clock.time("11:59:00"), 8.0, 50)
    await clock.to("12:00:05")
    assert len(diary_of(entry).visits["BOX1"]) == 1


async def test_cleaned_marks_every_earlier_visit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    heard = listen(hass)
    visits = diary_of(entry).visits["BOX1"]
    robot.tell(Clock.time("11:59:00"), 8.0, 50)
    await clock.to("12:00:05")

    robot.set("result", "Stopped early")
    robot.set("last_cycle", Clock.time("12:00:05").isoformat())
    await clock.to("12:00:10")
    assert visits[0].cleaned is None

    robot.set("result", "Completed")
    robot.set("last_cycle", Clock.time("12:00:10").isoformat())
    await clock.to("12:00:15")
    assert visits[0].cleaned == clock.ms("12:00:10")
    assert of_type(heard, "visit")[-1]["visit"]["cleaned"] == clock.ms("12:00:10")

    # A visit told late, from before that clean, is already cleaned away.
    robot.tell(Clock.time("11:59:30"), 8.0, 20)
    await clock.to("12:00:20")
    assert [visit.cleaned for visit in visits] == [clock.ms("12:00:10")] * 2


async def test_clean_cycle_counter_tells_of_cleans(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(
        hass,
        entities={
            "last_visit": ("sensor", "Last Visit"),
            "cycles": ("sensor", "Clean Cycle Count"),
        },
    )
    robot.set("cycles", 10)
    robot.set("last_visit", Clock.time("11:59:00").isoformat())
    entry = await async_setup_diary(hass, box(robot))
    await clock.to("12:00:05")
    robot.set("cycles", "unavailable")
    robot.set("cycles", 11)
    await drain(hass)
    assert diary_of(entry).visits["BOX1"][0].cleaned is None
    robot.set("cycles", 12)
    await drain(hass)
    assert diary_of(entry).visits["BOX1"][0].cleaned == clock.ms("12:00:05")


async def test_midnight_starts_the_count_of_todays_visits_again(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("23:59:30")
    robot = Robot(hass)
    await async_setup_diary(hass, LUNA, box(robot))
    robot.tell(Clock.time("23:59:00"), 8.0, 50)
    await clock.to("23:59:35")
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "1"
    await clock.to("00:00:01", day=16)
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "0"
    assert hass.states.get("sensor.luna_weight").state == "8.0"


async def test_old_visits_are_dropped(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    robot = Robot(hass)
    now = int(datetime.now(UTC).timestamp() * 1000)
    day = 86_400_000
    hass_storage[STORAGE_DIARY_KEY] = {
        "version": 1,
        "key": STORAGE_DIARY_KEY,
        "data": {
            "BOX1": {
                "since": now - 500 * day,
                "visits": [
                    [now - 450 * day, 50, 8.0, "LUNA", "weight", None, False],
                    [now - 20 * day, 50, 8.0, "LUNA", "camera", None, True],
                    [now - day, 50, 8.0, "GONE", "person", None, False],
                ],
            }
        },
    }
    entry = await async_setup_diary(hass, LUNA, box(robot))
    diary = diary_of(entry)
    await until(hass, lambda: len(diary.visits["BOX1"]) == 2)
    _old, recent = diary.visits["BOX1"]
    # A removed cat's visits are nobody's in particular.
    assert (recent.cat, recent.by) == (None, None)
    everything = diary.everything(diary.boxes["BOX1"])
    assert everything["since"] > now - 401 * day
    assert [visit["at"] for visit in everything["visits"]] == [now - 20 * day, now - day]
    assert len(everything["weights"]["LUNA"]) == 1


async def test_a_diary_that_cannot_be_read_is_left_alone(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    robot = Robot(hass)
    broken = {"version": 1, "key": STORAGE_DIARY_KEY, "data": {"BOX1": {}}}
    hass_storage[STORAGE_DIARY_KEY] = dict(broken)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    robot.tell(datetime.now(UTC), 8.0, 50)
    await drain(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass_storage[STORAGE_DIARY_KEY] == broken


async def test_removing_a_cat_or_the_box_reloads_and_forgets(
    hass: HomeAssistant, hass_storage: dict[str, Any], quick: None
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    await _visit(hass, robot, 8.0)
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "1"
    devices = dr.async_get(hass)
    luna = devices.async_get_device_by_identifier((DOMAIN, "cat_LUNA"), entry.entry_id)
    assert await async_remove_config_entry_device(hass, entry, luna) is False

    hass.config_entries.async_remove_subentry(entry, "LUNA")
    await drain(hass)
    assert hass.states.get("sensor.luna_litter_box_visits_today") is None
    assert [visit.cat for visit in diary_of(entry).visits["BOX1"]] == [None]

    shelf = diary_of(entry).shelf
    await shelf.async_save_picture("BOX1", "abc", b"picture")
    hass.config_entries.async_remove_subentry(entry, "BOX1")
    await drain(hass)
    assert not shelf.path("BOX1", "abc", ".jpg").exists()

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert STORAGE_DIARY_KEY not in hass_storage


async def test_the_card_stays_subscribed_across_a_reload_and_corrects_visits(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, quick: None
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, MILO, box(robot))
    client = await hass_ws_client(hass)

    async def reply() -> dict[str, Any]:
        return await client.receive_json()

    await client.send_json_auto_id({"type": "poobots/diary", "device_id": "nothing"})
    assert (await reply())["error"]["code"] == "not_set_up"
    await client.send_json_auto_id({"type": "poobots/diary"})
    assert (await reply())["success"]
    everything = (await reply())["event"]
    assert everything["type"] == "all"
    assert everything["box"] == "BOX1"
    assert everything["device_id"] == robot.device_id
    assert everything["recogniser"] == "weight"
    assert everything["camera"] is None
    assert everything["inside"] is None
    assert everything["visits"] == []
    assert everything["cats"] == [
        {
            "id": "LUNA",
            "name": "Luna",
            "color": None,
            "picture": None,
            "weight": 8.0,
            "looks": None,
        },
        {
            "id": "MILO",
            "name": "Milo",
            "color": None,
            "picture": None,
            "weight": 11.0,
            "looks": None,
        },
    ]

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert (await reply())["event"]["type"] == "all"
    await _visit(hass, robot, 8.0)
    visit = (await reply())["event"]["visit"]
    assert visit["cat"] == "LUNA"

    async def name(cat_id: str | None, visit_id: str = visit["id"]) -> dict[str, Any]:
        await client.send_json_auto_id(
            {
                "type": "poobots/visit/name",
                "visit": visit_id,
                "cat": cat_id,
                "device_id": robot.device_id,
            }
        )
        return await reply()

    message = await name("MILO")
    assert message["event"]["visit"]["cat"] == "MILO"
    assert message["event"]["visit"]["by"] == "person"
    assert (await reply())["success"]
    message = await name("nobody")
    assert message["event"] == {"type": "gone", "id": visit["id"]}
    assert (await reply())["success"]
    assert diary_of(entry).everything(diary_of(entry).boxes["BOX1"])["visits"] == []
    message = await name(None)
    assert message["event"]["visit"]["cat"] is None
    assert (await reply())["success"]
    assert (await name("RUFUS"))["error"]["code"] == "unknown_cat"
    assert (await name("LUNA", "nope"))["error"]["code"] == "no_visit"

    await client.send_json_auto_id(
        {"type": "poobots/visit/name", "visit": "x", "cat": None, "device_id": "nothing"}
    )
    assert (await reply())["error"]["code"] == "not_set_up"
    await client.send_json_auto_id({"type": "unsubscribe_events", "subscription": 2})
    assert (await reply())["success"]


async def test_a_usual_weight_that_moves_sends_everything_again(
    hass: HomeAssistant, quick: None
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot))
    heard = listen(hass)
    diary = diary_of(entry)
    for ago, weight in ((300, 8.6), (200, 8.6), (100, 8.6)):
        await _visit(hass, robot, weight, ago)
    # Named by the weight alone they teach nothing.
    assert diary.usual["LUNA"] == 8.0
    for visit in list(diary.visits["BOX1"]):
        diary.name("BOX1", visit, "LUNA", "person")
    assert diary.usual["LUNA"] == 8.6
    assert of_type(heard, "all")[-1]["cats"][0]["weight"] == 8.6


async def test_the_action_names_a_visit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    clock = Clock(hass, freezer)
    await clock.start("12:00:00")
    robot = Robot(hass)
    robot.set("inside", "off")
    entry = await async_setup_diary(hass, LUNA, MILO, box(robot))
    heard = listen(hass)
    visits = diary_of(entry).visits["BOX1"]

    async def name(cat_name: str, **data: Any) -> None:
        await hass.services.async_call(
            DOMAIN, "name_visit", {"cat": cat_name, **data}, blocking=True
        )

    with pytest.raises(ServiceValidationError) as error:
        await name("Luna")
    assert error.value.translation_key == "no_visit"

    robot.set("inside", "on")
    await drain(hass)
    await name("milo")  # while the cat is in the box
    assert of_type(heard, "inside")[-1]["inside"]["cat"] == "MILO"
    await clock.to("12:00:40")
    robot.set("inside", "off")
    robot.tell(Clock.time("12:00:40"), 8.0, 40)
    await clock.to("12:00:45")
    assert (visits[0].cat, visits[0].by) == ("MILO", "automation")

    await name("Luna")  # nobody is inside: the latest visit
    assert (visits[0].cat, visits[0].by) == ("LUNA", "automation")
    await name("unknown", visit="2026-10-15 12:01:00")
    assert (visits[0].cat, visits[0].by) == (None, "automation")
    await name("nobody", visit=Clock.time("12:00:30").isoformat())
    assert visits[0].cat == "nobody"

    for data, key in (
        ({"cat": "Rufus"}, "unknown_cat"),
        ({"cat": "Luna", "visit": "2026-10-15 09:00:00"}, "no_visit"),
        ({"cat": "Luna", "device_id": "nothing"}, "unknown_litter_box"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await name(data.pop("cat"), **data)
        assert error.value.translation_key == key


async def test_the_action_needs_to_know_which_box(hass: HomeAssistant) -> None:
    one, two = Robot(hass), Robot(hass, "Second")
    entry = await async_setup_diary(hass, LUNA, box(one), box(two, subentry_id="BOX2"))
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "name_visit", {"cat": "Luna"}, blocking=True)
    assert error.value.translation_key == "which_litter_box"
    assert listen(hass, two.device_id) == []
    assert diary_of(entry).box_for(two.device_id).id == "BOX2"

    for subentry_id in ("BOX1", "BOX2"):
        hass.config_entries.async_remove_subentry(entry, subentry_id)
        await drain(hass)
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(DOMAIN, "name_visit", {"cat": "Luna"}, blocking=True)
    assert error.value.translation_key == "no_litter_box"


async def test_the_new_parts_work_with_the_broker_and_after_it_stops(
    hass: HomeAssistant, quick: None
) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, box(robot), cert_mode="manual")
    await _visit(hass, robot, 8.0)
    hass.bus.async_fire("homeassistant_stop")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_diagnostics_and_report_name_no_cat(hass: HomeAssistant, quick: None) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, LUNA, MILO, box(robot))
    await _visit(hass, robot, 8.0)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["diary"]["cats"] == 2
    assert diagnostics["diary"]["litter_boxes"][0]["visits_named_by"] == {"weight": 1}
    report = entry.runtime_data.build_support_report(extra_note="Luna hides from Milo")
    assert "Litter box diary" in report["markdown"]
    assert "weight 1" in report["markdown"]
    for text in (report["markdown"], str(diagnostics)):
        assert "Luna" not in text
        assert "Milo" not in text


def test_usual_weight_is_the_median_of_believable_named_visits() -> None:
    cats = [Cat("L", "Luna", None, None, 8.0, None, None)]

    def visit(weight: float, by: str = "camera", cat_id: str = "L") -> Visit:
        return Visit(1000, None, weight, cat_id, by)

    assert usual_weights(cats, [visit(8.4), visit(8.6)]) == {"L": 8.0}
    assert usual_weights(cats, [visit(8.4), visit(8.6), visit(8.8)]) == {"L": 8.6}
    # Too far off, too light, named by the weight, or nobody's: none of these counts.
    odd = [visit(12.0), visit(3.0), visit(9.0, "weight"), visit(9.0, "person", "nobody")]
    assert usual_weights(cats, [visit(8.4), visit(8.6), visit(8.8), *odd]) == {"L": 8.6}
    # Only the last nine say what is usual now.
    drifting = [visit(8.0)] * 9 + [visit(9.0)] * 5
    assert usual_weights(cats, drifting) == {"L": 9.0}


@pytest.mark.parametrize(
    ("usual", "weight", "expected"),
    [
        ({"L": 8.0, "M": 11.0}, 8.9, "L"),
        ({"L": 8.0, "M": 11.0}, 9.5, None),  # too far from both
        ({"L": 8.0, "M": 8.6}, 8.3, None),  # no nearer to one than the other
        ({"L": 8.0, "M": 8.6}, 7.9, "L"),
        ({"L": 8.0}, 9.2, "L"),
        ({"L": 8.0}, 9.3, None),
        ({"L": 8.0, "M": None}, 8.0, None),  # the other one could weigh anything
        ({"L": None}, 8.0, None),
        ({"L": 4.0}, 4.0, None),
        ({"L": 8.0}, None, None),
    ],
)
def test_weight_names_a_cat_only_when_it_is_clear(
    usual: dict[str, float | None], weight: float | None, expected: str | None
) -> None:
    assert cat_by_weight(usual, weight) == expected
