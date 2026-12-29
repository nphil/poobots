"""Camera pictures: take and crop them; serve the pictures and videos of visits."""

from __future__ import annotations

from collections.abc import Mapping
from io import BytesIO
import logging

from aiohttp import web
from homeassistant.components.http import KEY_HASS, HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.util.hass_dict import HassKey
from PIL import Image

from .const import DOMAIN
from .shelf import PICTURE, VIDEO, Shelf

_LOGGER = logging.getLogger(__name__)

MAX_SIDE = 640
JPEG_QUALITY = 82
SNAPSHOT_TIMEOUT_S = 10
# The cropped picture a setup form is showing right now, by flow id
PREVIEWS: HassKey[dict[str, bytes]] = HassKey(f"{DOMAIN}_previews")


async def async_camera_image(hass: HomeAssistant, entity_id: str) -> bytes | None:
    """One picture from the camera, or None when it gives none."""
    from homeassistant.components import camera  # heavy, and only there with a camera

    try:
        image = await camera.async_get_image(hass, entity_id, timeout=SNAPSHOT_TIMEOUT_S)
    except Exception as err:  # noqa: BLE001 - any camera integration may fail in any way
        _LOGGER.debug("The camera gave no picture (%s)", type(err).__name__)
        return None
    return image.content


def crop_jpeg(content: bytes, area: Mapping[str, float]) -> bytes | None:
    """The `area` (percent) of a picture as a small JPEG; None when it is no picture."""
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            left, top = width * area["left"] / 100, height * area["top"] / 100
            right = left + width * area["width"] / 100
            bottom = top + height * area["height"] / 100
            cut = image.crop((round(left), round(top), round(right), round(bottom))).convert("RGB")
        cut.thumbnail((MAX_SIDE, MAX_SIDE))
        out = BytesIO()
        cut.save(out, "JPEG", quality=JPEG_QUALITY)
    except (OSError, ValueError):
        _LOGGER.debug("The camera's picture could not be read")
        return None
    return out.getvalue()


class _VisitFileView(HomeAssistantView):
    """A kept file of a visit, for signed-in users (the card signs the path)."""

    requires_auth = True
    kind: str

    async def get(self, request: web.Request, box: str, visit: str) -> web.StreamResponse:
        if not (box.isalnum() and visit.isalnum()):
            return web.Response(status=404)
        path = Shelf(request.app[KEY_HASS]).path(box, visit, self.kind)
        # FileResponse answers range requests, and 404 for a file that is gone.
        return web.FileResponse(
            path, headers={"Cache-Control": "private, max-age=1209600, immutable"}
        )


class VisitPictureView(_VisitFileView):
    url = "/api/poobots/visit/{box}/{visit}"
    name = "api:poobots:visit"
    kind = PICTURE


class VisitVideoView(_VisitFileView):
    url = "/api/poobots/video/{box}/{visit}"
    name = "api:poobots:video"
    kind = VIDEO


class PreviewView(HomeAssistantView):
    """The picture area a litter box setup form is showing."""

    url = "/api/poobots/preview/{flow_id}"
    name = "api:poobots:preview"
    requires_auth = True

    async def get(self, request: web.Request, flow_id: str) -> web.Response:
        content = request.app[KEY_HASS].data.get(PREVIEWS, {}).get(flow_id)
        if content is None:
            return web.Response(status=404)
        return web.Response(
            body=content, content_type="image/jpeg", headers={"Cache-Control": "no-store"}
        )
