"""Boutons : aperçu du planning."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SimawayConfigEntry
from .const import DOMAIN
from .entity import SimawayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SimawayConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([PreviewButton(entry.runtime_data, "preview")])


class PreviewButton(SimawayEntity, ButtonEntity):
    """Affiche le planning des prochaines 24 h dans une notification."""

    _attr_icon = "mdi:calendar-search"

    async def async_press(self) -> None:
        await self.hass.services.async_call(DOMAIN, "preview", {"hours": 24, "notify": True}, blocking=True)
