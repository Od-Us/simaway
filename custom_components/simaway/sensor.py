"""Capteurs : état de la simulation et prochaine action."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import SimawayConfigEntry
from .const import STATES, STATE_TEST
from .entity import SimawayEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SimawayConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    engine = entry.runtime_data
    async_add_entities(
        [
            StatusSensor(engine, "status"),
            NextActionSensor(engine, "next_action"),
            NextActionDescriptionSensor(engine, "next_action_description"),
        ]
    )


class StatusSensor(SimawayEntity, SensorEntity):
    # Confidentialité : ces attributs (planning, heures de départ) sont visibles
    # en direct mais ne sont jamais écrits dans l'historique ni les sauvegardes.
    _unrecorded_attributes = frozenset(
        {
            "source", "scheduled_start", "started_at", "upcoming", "last_action",
            "test_period", "test_speed", "test_dry_run", "test_end", "simulated_time",
        }
    )
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES
    _attr_icon = "mdi:home-switch-outline"

    @property
    def native_value(self) -> str:
        return self.engine.state

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        engine = self.engine
        attrs: dict[str, Any] = {
            "source": engine.source,
            "scheduled_start": engine.scheduled_start,
            "started_at": engine.started_at,
            "devices": len(engine.entity_ids),
            "weather_alert": engine.weather_alert,
            "upcoming": [
                {
                    "when": dt_util.as_local(a.when).strftime("%d/%m %H:%M:%S"),
                    "description": engine.describe(a),
                    "entity_id": a.entity_id,
                    "action": a.service,
                    "area": a.area,
                    "reason": a.reason,
                }
                for a in engine.upcoming(10)
            ],
        }
        if last := engine.last_action:
            attrs["last_action"] = f"{last.entity_id} {last.service} ({last.reason})"
        if engine.state == STATE_TEST and engine.test_info:
            sim = engine.simulated_time()
            attrs.update(
                test_period=engine.test_info["period"],
                test_speed=engine.test_info["speed"],
                test_dry_run=engine.test_info["dry_run"],
                test_end=engine.test_info["real_end"],
                simulated_time=dt_util.as_local(sim).strftime("%H:%M") if sim else None,
            )
        return attrs


class NextActionSensor(SimawayEntity, SensorEntity):
    _unrecorded_attributes = frozenset({"description", "entity_id", "action", "area", "reason"})
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:calendar-clock"

    @property
    def native_value(self) -> datetime | None:
        action = self.engine.next_action
        return action.when if action else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        action = self.engine.next_action
        if action is None:
            return {}
        return {
            "description": self.engine.describe(action),
            "entity_id": action.entity_id,
            "action": action.service,
            "area": action.area,
            "reason": action.reason,
        }


class NextActionDescriptionSensor(SimawayEntity, SensorEntity):
    """Description lisible de la prochaine action (ex. « HH:MM · Allumer Cuisine… »)."""

    _attr_icon = "mdi:text-box-outline"

    @property
    def native_value(self) -> str:
        action = self.engine.next_action
        if action is None:
            return "Aucune action prévue"
        return self.engine.describe(action)[:255]
