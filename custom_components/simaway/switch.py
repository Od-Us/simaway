"""Interrupteurs : simulation et mode test."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SimawayConfigEntry
from .const import STATE_ACTIVE, STATE_SCHEDULED, STATE_TEST
from .entity import SimawayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SimawayConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    engine = entry.runtime_data
    async_add_entities([SimulationSwitch(engine, "simulation"), TestSwitch(engine, "test_mode")])


class SimulationSwitch(SimawayEntity, SwitchEntity):
    """Allumé = simulation en cours ou programmée."""

    @property
    def is_on(self) -> bool:
        return self.engine.state in (STATE_ACTIVE, STATE_SCHEDULED)

    @property
    def icon(self) -> str:
        return {
            STATE_ACTIVE: "mdi:home-account",
            STATE_SCHEDULED: "mdi:home-clock",
        }.get(self.engine.state, "mdi:home-outline")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.engine.async_start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.engine.async_stop()


class TestSwitch(SimawayEntity, SwitchEntity):
    """Rejoue le planning du jour en accéléré, puis restaure l'état initial."""

    _attr_icon = "mdi:play-speed"

    @property
    def is_on(self) -> bool:
        return self.engine.state == STATE_TEST

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.engine.async_test()

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.engine.state == STATE_TEST:
            await self.engine.async_stop(restore=True)
