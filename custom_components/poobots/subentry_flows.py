"""Setting up cats and litter boxes (the config entry's subentries)."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigSubentry,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import UnitOfMass
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    BooleanSelector,
    ColorRGBSelector,
    DeviceFilterSelectorConfig,
    DeviceSelector,
    DeviceSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.util.unit_conversion import MassConverter
from homeassistant.util.unit_system import METRIC_SYSTEM

from .const import (
    NOBODY,
    RECOGNISER_AI_TASK,
    RECOGNISER_ENTITY,
    RECOGNISER_KIBBLE,
    RECOGNISER_WEIGHT,
    SUBENTRY_BOX,
    SUBENTRY_CAT,
    WHOLE_PICTURE,
)
from .pictures import PREVIEWS, async_camera_image, crop_jpeg
from .roles import find_roles
from .videos import SCHEMES, async_camera_source, async_video_opens

if TYPE_CHECKING:
    import probatio as vol
else:
    import voluptuous as vol

ROBOT_INTEGRATIONS = ("esphome", "poobots", "whiskerless", "litterrobot")
# Words that already mean something where a cat's name is expected
RESERVED_NAMES = {NOBODY: True, "unknown": True, "none": True, "unsure": True}
_NEEDS_CAMERA = {RECOGNISER_KIBBLE: True, RECOGNISER_AI_TASK: True}
_SUPPORTS_ATTACHMENTS = 2  # AITaskEntityFeature.SUPPORT_ATTACHMENTS, without importing ai_task
_MIN_AREA = 1.0


def _multiline() -> TextSelector:
    return TextSelector(TextSelectorConfig(multiline=True))


class CatFlow(ConfigSubentryFlow):
    """Add or change one cat."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self._async_step_cat("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self._async_step_cat("reconfigure", user_input)

    @callback
    def _async_step_cat(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        current = (
            self._get_reconfigure_subentry() if self.source == SOURCE_RECONFIGURE else None
        )
        unit = UnitOfMass.KILOGRAMS if self.hass.config.units is METRIC_SYSTEM else UnitOfMass.POUNDS
        with_fur = self.hass.services.has_service("kibble", "identify_cat")
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input["name"].strip()
            if not name or name.casefold() in RESERVED_NAMES:
                errors["name"] = "name_reserved"
            elif any(
                sub.subentry_type == SUBENTRY_CAT
                and sub is not current
                and sub.title.casefold() == name.casefold()
                for sub in entry.subentries.values()
            ):
                errors["name"] = "name_taken"
            else:
                data = {**user_input, "name": name}
                if "weight" in data:
                    data["weight"] = round(
                        MassConverter.convert(data["weight"], unit, UnitOfMass.POUNDS), 2
                    )
                if current is None:
                    return self.async_create_entry(
                        title=name, data=data, unique_id=name.casefold()
                    )
                if not with_fur and "fur_at_night" in current.data:
                    data["fur_at_night"] = current.data["fur_at_night"]
                return self.async_update_and_abort(
                    entry, current, title=name, data=data, unique_id=name.casefold()
                )

        fields: dict[Any, Any] = {
            vol.Required("name"): TextSelector(),
            vol.Optional("picture"): EntitySelector(
                EntitySelectorConfig(domain=["image", "person", "camera"])
            ),
            vol.Optional("color"): ColorRGBSelector(),
            vol.Optional("weight"): NumberSelector(
                NumberSelectorConfig(
                    min=0.5,
                    max=60,
                    step=0.01,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement=unit,
                )
            ),
            vol.Optional("looks"): _multiline(),
        }
        if with_fur:
            fields[vol.Optional("fur_at_night")] = NumberSelector(
                NumberSelectorConfig(min=0, max=255, step=1, mode=NumberSelectorMode.BOX)
            )
        values = user_input
        if values is None and current is not None:
            values = dict(current.data)
            if "weight" in values:
                values["weight"] = round(
                    MassConverter.convert(values["weight"], UnitOfMass.POUNDS, unit), 2
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), values or {}),
            errors=errors,
        )


class BoxFlow(ConfigSubentryFlow):
    """Add or change one litter box: the robot and camera, how to tell the cats, the area."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._shown: dict[str, float] | None = None
        self._preview = ""
        self._previews = 0

    def _current(self) -> ConfigSubentry | None:
        return self._get_reconfigure_subentry() if self.source == SOURCE_RECONFIGURE else None

    @callback
    def async_remove(self) -> None:
        self.hass.data.get(PREVIEWS, {}).pop(self.flow_id, None)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._async_step_robot("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return await self._async_step_robot("reconfigure", user_input)

    async def _async_step_robot(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        current = self._current()
        previous = dict(current.data) if current else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input["device_id"]
            if not {"inside", "status_code", "last_visit"} & find_roles(self.hass, device_id).keys():
                errors["device_id"] = "not_a_litter_box"
            elif any(
                sub.subentry_type == SUBENTRY_BOX
                and sub is not current
                and sub.data["device_id"] == device_id
                for sub in self._get_entry().subentries.values()
            ):
                errors["device_id"] = "already_added"
            if user_input["recogniser"] in _NEEDS_CAMERA and not user_input.get("camera"):
                errors["camera"] = "camera_required"
            if not errors:
                self._data = dict(user_input)
                return await self.async_step_details()

        kinds = [RECOGNISER_AI_TASK, RECOGNISER_ENTITY, RECOGNISER_WEIGHT]
        if (
            self.hass.services.has_service("kibble", "identify_cat")
            or previous.get("recogniser") == RECOGNISER_KIBBLE
        ):
            kinds.insert(0, RECOGNISER_KIBBLE)
        schema = vol.Schema(
            {
                vol.Required("device_id"): DeviceSelector(
                    DeviceSelectorConfig(
                        filter=[
                            DeviceFilterSelectorConfig(integration=integration)
                            for integration in ROBOT_INTEGRATIONS
                        ]
                    )
                ),
                vol.Optional("camera"): EntitySelector(EntitySelectorConfig(domain="camera")),
                vol.Required("recogniser", default=RECOGNISER_WEIGHT): SelectSelector(
                    SelectSelectorConfig(
                        options=kinds, mode=SelectSelectorMode.LIST, translation_key="recogniser"
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or previous),
            errors=errors,
        )

    async def async_step_details(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """What the chosen way of telling the cats needs; nothing to ask skips the step."""
        kind, camera = self._data["recogniser"], self._data.get("camera")
        fields: dict[Any, Any] = {}
        if kind == RECOGNISER_AI_TASK:
            fields[vol.Required("ai_task_entity")] = EntitySelector(
                EntitySelectorConfig(domain="ai_task")
            )
        if kind == RECOGNISER_ENTITY:
            fields[vol.Required("who_entity")] = EntitySelector(
                EntitySelectorConfig(
                    domain=["sensor", "event", "input_text", "input_select", "select"]
                )
            )
        if kind in _NEEDS_CAMERA:
            fields[vol.Optional("hint")] = _multiline()
        if camera:
            fields[vol.Optional("keep_pictures", default=True)] = BooleanSelector()
            fields[vol.Optional("keep_videos", default=False)] = BooleanSelector()

        errors: dict[str, str] = {}
        if user_input is not None and "ai_task_entity" in user_input:
            state = self.hass.states.get(user_input["ai_task_entity"])
            features = state.attributes.get("supported_features", 0) if state else 0
            if not features & _SUPPORTS_ATTACHMENTS:
                errors["ai_task_entity"] = "no_pictures"
        if camera and user_input and user_input.get("keep_videos") and not errors:
            if not (source := await async_camera_source(self.hass, camera)):
                self._data |= user_input
                return await self.async_step_video()
            if not await async_video_opens(self.hass, source):
                errors["keep_videos"] = "no_video"
        if not fields or (user_input is not None and not errors):
            self._data |= user_input or {}
            return await self.async_step_area() if camera else self._finish()

        current = self._current()
        return self.async_show_form(
            step_id="details",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(fields), user_input or (dict(current.data) if current else {})
            ),
            errors=errors,
        )

    async def async_step_video(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The address of the camera's video, for a camera that does not tell it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input["video_url"].strip()
            if urlsplit(url).scheme.lower() not in SCHEMES:
                errors["video_url"] = "bad_address"
            elif not await async_video_opens(self.hass, url):
                errors["video_url"] = "no_video"
            else:
                self._data["video_url"] = url
                return await self.async_step_area()
        current = self._current()
        return self.async_show_form(
            step_id="video",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required("video_url"): TextSelector()}),
                user_input or (dict(current.data) if current else {}),
            ),
            errors=errors,
        )

    async def async_step_area(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """The part of the camera picture that shows the box, with a preview of it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            area = {key: float(user_input[key]) for key in WHOLE_PICTURE}
            if area["left"] + area["width"] > 100 or area["top"] + area["height"] > 100:
                errors["base"] = "area_outside"
            elif area == self._shown:
                self._data["area"] = area
                return self._finish()
        else:
            current = self._current()
            stored = (current.data.get("area") if current else None) or WHOLE_PICTURE
            area = {key: float(value) for key, value in stored.items()}

        if not errors:
            self._shown = area
            self._preview = await self._async_preview(area)
            if not self._preview:
                errors["base"] = "no_picture"
        schema = vol.Schema(
            {
                vol.Required(key): NumberSelector(
                    NumberSelectorConfig(
                        min=_MIN_AREA if key in ("width", "height") else 0,
                        max=100,
                        step=0.1,
                        mode=NumberSelectorMode.BOX,
                        unit_of_measurement="%",
                    )
                )
                for key in WHOLE_PICTURE
            }
        )
        return self.async_show_form(
            step_id="area",
            data_schema=self.add_suggested_values_to_schema(schema, area),
            errors=errors,
            description_placeholders={"preview": self._preview},
        )

    async def _async_preview(self, area: dict[str, float]) -> str:
        """The cropped current picture as markdown, or nothing when the camera gives none."""
        picture = await async_camera_image(self.hass, self._data["camera"])
        cut = picture and await self.hass.async_add_executor_job(crop_jpeg, picture, area)
        if not cut:
            return ""
        self.hass.data.setdefault(PREVIEWS, {})[self.flow_id] = cut
        self._previews += 1  # a new address, so the browser loads the new crop
        url = async_sign_path(
            self.hass,
            f"/api/poobots/preview/{self.flow_id}?n={self._previews}",
            timedelta(minutes=30),
        )
        return f"![]({url})"

    @callback
    def _finish(self) -> SubentryFlowResult:
        device_id = self._data["device_id"]
        device = dr.async_get(self.hass).async_get(device_id)
        title = (device and (device.name_by_user or device.name)) or "Litter box"
        current = self._current()
        if current is None:
            return self.async_create_entry(title=title, data=self._data, unique_id=device_id)
        return self.async_update_and_abort(
            self._get_entry(), current, title=title, data=self._data, unique_id=device_id
        )
