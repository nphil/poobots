"""Hands the picture being looked at to an `ai_task` entity without writing a file."""

from __future__ import annotations

from homeassistant.components.media_player import BrowseError, MediaClass
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaImage,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant

from .const import DOMAIN, LOOKS


async def async_get_media_source(hass: HomeAssistant) -> PoobotsMediaSource:
    return PoobotsMediaSource(hass)


class PoobotsMediaSource(MediaSource):
    name = "Poobots"

    def __init__(self, hass: HomeAssistant) -> None:
        super().__init__(DOMAIN)
        self.hass = hass

    async def async_get_media_image(self, item: MediaSourceItem) -> MediaImage:
        content = self.hass.data.get(LOOKS, {}).get(item.identifier)
        if content is None:
            raise Unresolvable("That picture is not being looked at")
        return MediaImage(content, "image/jpeg")

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        raise Unresolvable("Litter box pictures cannot be played")

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        if item.identifier:
            raise BrowseError("There is nothing to browse")
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=None,
            media_class=MediaClass.DIRECTORY,
            media_content_type="",
            title=self.name,
            can_play=False,
            can_expand=True,
            children=[],
        )
