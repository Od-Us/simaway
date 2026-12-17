"""Base commune des entités SimAway."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME
from .engine import SimawayEngine


class SimawayEntity(Entity):
    """Entité rattachée au moteur, mise à jour à chaque changement."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, engine: SimawayEngine, key: str) -> None:
        self.engine = engine
        self._attr_translation_key = key
        self._attr_unique_id = f"{engine.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, engine.entry.entry_id)},
            name=NAME,
            manufacturer="SimAway",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.engine.add_listener(self.async_write_ha_state))
