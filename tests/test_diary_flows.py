"""Setting up cats and litter boxes on the integration's page."""

from __future__ import annotations

from collections.abc import Generator
import re
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from tests.diary_helpers import (
    FakeKibble,
    Robot,
    async_setup_diary,
    box,
    cat,
    diary_of,
    drain,
    jpeg,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_bluetooth")

CAMERA = "camera.litter_corner"
WHOLE = {"left": 0.0, "top": 0.0, "width": 100.0, "height": 100.0}


@pytest.fixture
def camera() -> Generator[AsyncMock]:
    with patch(
        "custom_components.poobots.subentry_flows.async_camera_image",
        AsyncMock(return_value=jpeg()),
    ) as mock:
        yield mock


async def _start(
    hass: HomeAssistant, entry: MockConfigEntry, kind: str, subentry_id: str | None = None
) -> dict[str, Any]:
    context: dict[str, str] = {"source": "user"}
    if subentry_id:
        context = {"source": "reconfigure", "subentry_id": subentry_id}
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, kind), context=context
    )


async def _step(
    hass: HomeAssistant, result: dict[str, Any], data: dict[str, Any]
) -> dict[str, Any]:
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], data)
    await drain(hass)
    return result


def _suggested(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


def _fields(result: dict[str, Any]) -> list[str]:
    return [str(key) for key in result["data_schema"].schema]


def _titles(entry: MockConfigEntry, kind: str) -> list[str]:
    return [sub.title for sub in entry.subentries.values() if sub.subentry_type == kind]


async def test_adding_and_changing_a_cat(hass: HomeAssistant) -> None:
    entry = await async_setup_diary(hass)
    result = await _start(hass, entry, "cat")
    assert result["step_id"] == "user"
    assert "fur_at_night" not in _fields(result)  # only KibbleOS uses it

    result = await _step(hass, result, {"name": "Nobody"})
    assert result["errors"] == {"name": "name_reserved"}
    result = await _step(
        hass, result, {"name": " Luna ", "weight": 4.0, "color": [10, 20, 30], "looks": "black"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (luna,) = entry.subentries.values()
    assert dict(luna.data) == {
        "name": "Luna",
        "weight": 8.82,  # entered in kg, kept in lb
        "color": [10, 20, 30],
        "looks": "black",
    }
    assert hass.states.get("sensor.luna_litter_box_visits_today").state == "0"

    result = await _step(hass, await _start(hass, entry, "cat"), {"name": "LUNA"})
    assert result["errors"] == {"name": "name_taken"}

    result = await _start(hass, entry, "cat", luna.subentry_id)
    assert result["step_id"] == "reconfigure"
    assert _suggested(result)["weight"] == 4.0
    result = await _step(hass, result, {"name": "Luna Bell"})
    assert result["reason"] == "reconfigure_successful"
    assert _titles(entry, "cat") == ["Luna Bell"]
    assert diary_of(entry).cats[luna.subentry_id].name == "Luna Bell"


async def test_fur_brightness_is_asked_with_kibbleos_and_kept_without(
    hass: HomeAssistant,
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry = await async_setup_diary(hass, cat("Milo", 11.0, fur_at_night=180))
    result = await _start(hass, entry, "cat", "MILO")
    assert "fur_at_night" not in _fields(result)
    await _step(hass, result, {"name": "Milo", "weight": 12.0})
    assert entry.subentries["MILO"].data == {"name": "Milo", "weight": 12.0, "fur_at_night": 180}

    FakeKibble(hass)
    result = await _start(hass, entry, "cat", "MILO")
    assert _suggested(result)["fur_at_night"] == 180
    await _step(hass, result, {"name": "Milo"})
    assert entry.subentries["MILO"].data == {"name": "Milo"}


async def test_adding_a_litter_box_with_a_camera_and_checking_its_area(
    hass: HomeAssistant, hass_client_no_auth: Any, camera: AsyncMock
) -> None:
    FakeKibble(hass)
    robot, lamp = Robot(hass), Robot(hass, "Lamp", {"light": ("light", "Light")})
    entry = await async_setup_diary(hass)
    result = await _start(hass, entry, "litter_box")
    kinds = result["data_schema"].schema["recogniser"].config["options"]
    assert kinds == ["kibble", "ai_task", "entity", "weight"]

    result = await _step(hass, result, {"device_id": lamp.device_id, "recogniser": "kibble"})
    assert result["errors"] == {
        "device_id": "not_a_litter_box",
        "camera": "camera_required",
    }
    result = await _step(
        hass,
        result,
        {"device_id": robot.device_id, "camera": CAMERA, "recogniser": "kibble"},
    )
    assert result["step_id"] == "details"
    assert _fields(result) == ["hint", "keep_pictures", "keep_videos"]
    result = await _step(hass, result, {"hint": "grey floor", "keep_pictures": True})
    assert result["step_id"] == "area"
    assert _suggested(result) == WHOLE
    url = re.fullmatch(r"!\[\]\((.+)\)", result["description_placeholders"]["preview"]).group(1)
    client: ClientSessionGenerator = hass_client_no_auth
    anonymous = await client()
    response = await anonymous.get(url)
    assert response.status == 200
    assert response.headers["Content-Type"] == "image/jpeg"

    result = await _step(hass, result, {"left": 50, "top": 0, "width": 80, "height": 100})
    assert result["errors"] == {"base": "area_outside"}
    area = {"left": 10.0, "top": 20.0, "width": 50.0, "height": 50.0}
    result = await _step(hass, result, area)  # a new area is shown before it is kept
    assert result["step_id"] == "area"
    assert result["description_placeholders"]["preview"] != f"![]({url})"
    result = await _step(hass, result, area)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (added,) = entry.subentries.values()
    assert added.title == "Poobot"
    assert dict(added.data) == {
        "device_id": robot.device_id,
        "camera": CAMERA,
        "recogniser": "kibble",
        "hint": "grey floor",
        "keep_pictures": True,
        "keep_videos": False,
        "area": area,
    }
    assert hass.states.get("event.poobot_visit") is not None
    # The preview is gone with the form.
    assert (await (await client()).get(url)).status == 404

    result = await _step(
        hass,
        await _start(hass, entry, "litter_box"),
        {"device_id": robot.device_id, "recogniser": "weight"},
    )
    assert result["errors"] == {"device_id": "already_added"}


async def test_changing_a_litter_box(hass: HomeAssistant, camera: AsyncMock) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass, box(robot, camera=CAMERA, keep_pictures=False))
    result = await _start(hass, entry, "litter_box", "BOX1")
    assert result["step_id"] == "reconfigure"
    assert _suggested(result)["device_id"] == robot.device_id
    kinds = result["data_schema"].schema["recogniser"].config["options"]
    assert "kibble" not in kinds  # not installed

    result = await _step(
        hass, result, {"device_id": robot.device_id, "camera": CAMERA, "recogniser": "entity"}
    )
    assert _fields(result) == ["who_entity", "keep_pictures", "keep_videos"]
    assert _suggested(result) == {"keep_pictures": False}
    result = await _step(hass, result, {"who_entity": "sensor.who", "keep_pictures": False})
    camera.return_value = None  # the camera is off
    result = await _step(hass, result, WHOLE)
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries["BOX1"].data["who_entity"] == "sensor.who"

    result = await _step(
        hass,
        await _start(hass, entry, "litter_box", "BOX1"),
        {"device_id": robot.device_id, "camera": CAMERA, "recogniser": "weight"},
    )
    result = await _step(hass, result, {"keep_pictures": True})
    assert result["step_id"] == "area"
    assert result["errors"] == {"base": "no_picture"}
    result = await _step(hass, result, WHOLE)  # saved all the same
    assert result["reason"] == "reconfigure_successful"


async def test_a_box_without_camera_needs_nothing_more(hass: HomeAssistant) -> None:
    robot = Robot(hass)
    entry = await async_setup_diary(hass)
    result = await _step(
        hass,
        await _start(hass, entry, "litter_box"),
        {"device_id": robot.device_id, "recogniser": "weight"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [box_.device_id for box_ in diary_of(entry).boxes.values()] == [robot.device_id]


async def test_an_ai_that_cannot_look_at_pictures_is_refused(
    hass: HomeAssistant, camera: AsyncMock
) -> None:
    robot = Robot(hass)
    hass.states.async_set("ai_task.text_only", "unknown", {"supported_features": 1})
    hass.states.async_set("ai_task.sees", "unknown", {"supported_features": 3})
    entry = await async_setup_diary(hass)
    result = await _step(
        hass,
        await _start(hass, entry, "litter_box"),
        {"device_id": robot.device_id, "camera": CAMERA, "recogniser": "ai_task"},
    )
    assert _fields(result) == ["ai_task_entity", "hint", "keep_pictures", "keep_videos"]
    result = await _step(hass, result, {"ai_task_entity": "ai_task.text_only"})
    assert result["errors"] == {"ai_task_entity": "no_pictures"}
    result = await _step(hass, result, {"ai_task_entity": "ai_task.sees"})
    assert result["step_id"] == "area"
    hass.config_entries.subentries.async_abort(result["flow_id"])
    assert not entry.subentries


async def test_the_integration_can_still_be_reconfigured_while_it_runs(
    hass: HomeAssistant,
) -> None:
    entry = await async_setup_diary(hass, cat("Luna"))
    before = entry.runtime_data
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"cert_mode": "esphome_only", "mqtt_port": 18883, "ota_https_port": 18443},
    )
    await drain(hass)
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["mqtt_port"] == 18883
    assert entry.runtime_data is not before  # reloaded

    # Saving the same again reloads too, as before.
    again = entry.runtime_data
    result = await entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"cert_mode": "esphome_only", "mqtt_port": 18883, "ota_https_port": 18443},
    )
    await drain(hass)
    assert entry.runtime_data is not again
