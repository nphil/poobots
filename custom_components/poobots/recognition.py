"""Who is in the litter box: one small class per way of telling, all with the same interface."""

from __future__ import annotations

from collections.abc import Mapping
import re
import secrets
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, State

from .const import (
    DOMAIN,
    LOOKS,
    RECOGNISER_AI_TASK,
    RECOGNISER_ENTITY,
    RECOGNISER_KIBBLE,
    RECOGNISER_WEIGHT,
)
from .pictures import crop_jpeg

if TYPE_CHECKING:
    from .visits import Box, Cat

MAX_LOOKS = 15
MIN_CONFIDENCE = 0.7
# Attributes of an event that are not part of what happened.
_ABOUT_THE_ENTITY = {
    "friendly_name": True,
    "icon": True,
    "device_class": True,
    "event_types": True,
    "options": True,
    "entity_picture": True,
    "supported_features": True,
    "attribution": True,
    "unit_of_measurement": True,
    "restored": True,
}


class RecogniserError(Exception):
    """The recogniser could not give an answer."""


class Recogniser:
    """`async_look` returns the id of the cat it saw, or None; it raises when it cannot say."""

    looks = MAX_LOOKS
    names_cats = True  # False: looks are only taken for the visit's picture
    needs_picture = False
    learns_the_empty_box = False

    def __init__(self, hass: HomeAssistant, box: Box, cats: Mapping[str, Cat]) -> None:
        self.hass = hass
        self.box = box
        self.cats = cats
        self._ids = {cat.name.casefold(): cat.id for cat in cats.values()}

    def missing(self) -> bool:
        """What it needs is not there at all."""
        return False

    async def async_look(self, picture: bytes | None) -> str | None:
        return None

    async def async_empty_box(self) -> None:
        """See the empty box, so it can be told apart from a cat at night."""


class Weight(Recogniser):
    """Only the scale: nothing to look for; two looks are enough for a picture."""

    looks = 2
    names_cats = False


class Listener(Weight):
    """A sensor, event or text that says a cat's name."""

    def missing(self) -> bool:
        return self.hass.states.get(self.box.who_entity or "") is None

    def named(self, state: State) -> list[str]:
        """The cats whose name the state (for an event: its attributes) contains."""
        if state.domain == "event":
            said = [
                str(value)
                for key, value in state.attributes.items()
                if key not in _ABOUT_THE_ENTITY
            ]
        else:
            said = [state.state]
        text = "\n".join(said)
        return [
            cat.id
            for cat in self.cats.values()
            if re.search(rf"(?<!\w){re.escape(cat.name)}(?!\w)", text, re.IGNORECASE)
        ]


class Kibble(Recogniser):
    """KibbleOS's `kibble.identify_cat`, which takes its own picture."""

    learns_the_empty_box = True

    def missing(self) -> bool:
        return not self.hass.services.has_service("kibble", "identify_cat")

    async def _async_identify(self, data: dict[str, Any]) -> Mapping[str, Any]:
        answer = await self.hass.services.async_call(
            "kibble",
            "identify_cat",
            {"entity_id": self.box.camera, "area": dict(self.box.area), **data},
            blocking=True,
            return_response=True,
        )
        if not answer or answer.get("answered") is False:
            raise RecogniserError
        return answer

    async def async_look(self, picture: bytes | None) -> str | None:
        data: dict[str, Any] = {}
        if self.box.hint:
            data["scene"] = self.box.hint
        fur = {
            cat.name: cat.fur_at_night
            for cat in self.cats.values()
            if cat.fur_at_night is not None
        }
        if len(fur) >= 2:
            data["fur_at_night"] = fur
        answer = await self._async_identify(data)
        confidence = answer.get("confidence")
        if isinstance(confidence, int | float) and confidence < MIN_CONFIDENCE:
            return None
        return self._ids.get(str(answer.get("cat")).casefold())

    async def async_empty_box(self) -> None:
        await self._async_identify({"empty": True})


class AiTask(Recogniser):
    """An `ai_task` entity, local or cloud, that is shown the cropped picture."""

    needs_picture = True

    def missing(self) -> bool:
        return self.hass.states.get(self.box.ai_task_entity or "") is None

    def _instructions(self) -> str:
        cats = "\n".join(
            f"- {cat.name}: {cat.looks}" if cat.looks else f"- {cat.name}"
            for cat in self.cats.values()
        )
        hint = f"\nAbout the place: {self.box.hint}" if self.box.hint else ""
        return (
            "The picture shows a cat's litter box. Which cat is in it?\n"
            f"The cats that live here:\n{cats}{hint}\n"
            'Answer with the cat\'s name, "none" if there is no cat in the picture, '
            'or "unsure" if you cannot tell which cat it is.'
        )

    async def async_look(self, picture: bytes | None) -> str | None:
        cut = picture and await self.hass.async_add_executor_job(
            crop_jpeg, picture, self.box.area
        )
        if not cut:
            raise RecogniserError
        token = secrets.token_hex(8)
        looks = self.hass.data.setdefault(LOOKS, {})
        looks[token] = cut
        options = [cat.name for cat in self.cats.values()] + ["none", "unsure"]
        try:
            # The action of `ai_task.async_generate_data`: no need to import ai_task.
            result = await self.hass.services.async_call(
                "ai_task",
                "generate_data",
                {
                    "task_name": "Which cat is in the litter box",
                    "entity_id": self.box.ai_task_entity,
                    "instructions": self._instructions(),
                    "structure": {
                        "cat": {
                            "description": "Which cat is in the picture",
                            "required": True,
                            "selector": {"select": {"options": options}},
                        }
                    },
                    "attachments": [
                        {
                            "media_content_id": f"media-source://{DOMAIN}/{token}",
                            "media_content_type": "image/jpeg",
                        }
                    ],
                },
                blocking=True,
                return_response=True,
            )
        finally:
            del looks[token]
        data = result.get("data") if result else None
        if not isinstance(data, Mapping):
            raise RecogniserError
        return self._ids.get(str(data.get("cat")).casefold())


RECOGNISERS: dict[str, type[Recogniser]] = {
    RECOGNISER_KIBBLE: Kibble,
    RECOGNISER_AI_TASK: AiTask,
    RECOGNISER_ENTITY: Listener,
    RECOGNISER_WEIGHT: Weight,
}
