"""Date/heure de démarrage programmé (« anticiper » la simulation)."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SimawayConfigEntry
from .entity import SimawayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SimawayConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([ScheduledStart(entry.runtime_data, "scheduled_start")])


class ScheduledStart(SimawayEntity, DateTimeEntity):
    """Choisir une date/heure programme le démarrage de la simulation."""

    _attr_icon = "mdi:calendar-start"

    @property
    def native_value(self) -> datetime | None:
        return self.engine.scheduled_start

    async def async_set_value(self, value: datetime) -> None:
        await self.engine.async_start(value)
