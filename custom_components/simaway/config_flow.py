"""Configuration via l'interface : appareils, pièces, habitudes, présence, test."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_AUTO_START,
    CONF_AUTO_STOP,
    CONF_BEDTIME,
    CONF_COVER_CLOSE_OFFSET,
    CONF_COVER_OPEN_OFFSET,
    CONF_COVERS,
    CONF_DEPARTURE_DELAY,
    CONF_DINNER_TIME,
    CONF_JITTER,
    CONF_LIGHTS,
    CONF_PRESENCE_ENTITY,
    CONF_RESTORE_ON_STOP,
    CONF_ROOMS,
    CONF_SWITCHES,
    CONF_TEST_DRY_RUN,
    CONF_TEST_PERIOD,
    CONF_TEST_SPEED,
    CONF_WAKE_TIME,
    CONF_WEEKEND_BEDTIME,
    CONF_WEEKEND_WAKE_TIME,
    DEFAULTS,
    DOMAIN,
    NAME,
    PERIODS,
)
from .engine import area_name
from .planner import ROLES, guess_role

NO_AREA_LABEL = "(sans pièce)"


def _entities(domains: list[str]) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domains, multiple=True))


def _minutes(low: int, high: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=low, max=high, step=1, unit_of_measurement="min", mode=selector.NumberSelectorMode.BOX)
    )


class _SimawaySteps:
    """Étapes communes à la création et à la modification des options."""

    hass: Any
    _data: dict[str, Any]

    def _get(self, key: str) -> Any:
        return self._data.get(key, DEFAULTS[key])

    async def async_step_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data.update(user_input)
            if not any(user_input.get(k) for k in (CONF_LIGHTS, CONF_COVERS, CONF_SWITCHES)):
                errors["base"] = "no_devices"
            else:
                return await self.async_step_rooms()
        schema = vol.Schema(
            {
                vol.Optional(CONF_LIGHTS, default=self._get(CONF_LIGHTS)): _entities(["light"]),
                vol.Optional(CONF_COVERS, default=self._get(CONF_COVERS)): _entities(["cover"]),
                vol.Optional(CONF_SWITCHES, default=self._get(CONF_SWITCHES)): _entities(
                    ["switch", "input_boolean", "fan"]
                ),
            }
        )
        return self.async_show_form(step_id="devices", data_schema=schema, errors=errors)

    def _areas(self) -> list[str]:
        names = {
            area_name(self.hass, entity_id)
            for key in (CONF_LIGHTS, CONF_COVERS, CONF_SWITCHES)
            for entity_id in self._get(key)
        }
        return sorted(names)

    async def async_step_rooms(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Rôle de chaque pièce : c'est ce qui coordonne le parcours simulé."""
        areas = self._areas()
        labels = {area: area or NO_AREA_LABEL for area in areas}
        if user_input is not None:
            self._data[CONF_ROOMS] = {area: user_input[labels[area]] for area in areas}
            return await self.async_step_schedule()
        rooms = self._get(CONF_ROOMS)
        role_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(options=ROLES, translation_key="role", mode=selector.SelectSelectorMode.DROPDOWN)
        )
        schema = vol.Schema(
            {
                vol.Required(labels[area], default=rooms.get(area, guess_role(area))): role_selector
                for area in areas
            }
        )
        return self.async_show_form(
            step_id="rooms",
            data_schema=schema,
            description_placeholders={"count": str(len(areas))},
        )

    async def async_step_schedule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_behavior()
        time_sel = selector.TimeSelector()
        schema = vol.Schema(
            {
                vol.Required(CONF_WAKE_TIME, default=self._get(CONF_WAKE_TIME)): time_sel,
                vol.Required(CONF_WEEKEND_WAKE_TIME, default=self._get(CONF_WEEKEND_WAKE_TIME)): time_sel,
                vol.Required(CONF_DINNER_TIME, default=self._get(CONF_DINNER_TIME)): time_sel,
                vol.Required(CONF_BEDTIME, default=self._get(CONF_BEDTIME)): time_sel,
                vol.Required(CONF_WEEKEND_BEDTIME, default=self._get(CONF_WEEKEND_BEDTIME)): time_sel,
                vol.Required(CONF_JITTER, default=self._get(CONF_JITTER)): _minutes(0, 90),
                vol.Required(CONF_COVER_OPEN_OFFSET, default=self._get(CONF_COVER_OPEN_OFFSET)): _minutes(-120, 240),
                vol.Required(CONF_COVER_CLOSE_OFFSET, default=self._get(CONF_COVER_CLOSE_OFFSET)): _minutes(-120, 240),
            }
        )
        return self.async_show_form(step_id="schedule", data_schema=schema)

    async def async_step_behavior(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(user_input)
            for key in (CONF_JITTER, CONF_COVER_OPEN_OFFSET, CONF_COVER_CLOSE_OFFSET, CONF_DEPARTURE_DELAY, CONF_TEST_SPEED):
                self._data[key] = int(self._data[key])
            return self._finish()
        schema = vol.Schema(
            {
                vol.Required(CONF_AUTO_START, default=self._get(CONF_AUTO_START)): selector.BooleanSelector(),
                vol.Required(CONF_PRESENCE_ENTITY, default=self._get(CONF_PRESENCE_ENTITY)): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain=["zone", "group", "person", "device_tracker", "binary_sensor", "input_boolean"]
                    )
                ),
                vol.Required(CONF_DEPARTURE_DELAY, default=self._get(CONF_DEPARTURE_DELAY)): _minutes(0, 240),
                vol.Required(CONF_AUTO_STOP, default=self._get(CONF_AUTO_STOP)): selector.BooleanSelector(),
                vol.Required(CONF_RESTORE_ON_STOP, default=self._get(CONF_RESTORE_ON_STOP)): selector.BooleanSelector(),
                vol.Required(CONF_TEST_PERIOD, default=self._get(CONF_TEST_PERIOD)): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=PERIODS, translation_key="period")
                ),
                vol.Required(CONF_TEST_SPEED, default=self._get(CONF_TEST_SPEED)): selector.NumberSelector(
                    selector.NumberSelectorConfig(min=1, max=600, step=1, unit_of_measurement="×", mode=selector.NumberSelectorMode.BOX)
                ),
                vol.Required(CONF_TEST_DRY_RUN, default=self._get(CONF_TEST_DRY_RUN)): selector.BooleanSelector(),
            }
        )
        return self.async_show_form(step_id="behavior", data_schema=schema)

    def _finish(self) -> ConfigFlowResult:
        raise NotImplementedError


class SimawayConfigFlow(_SimawaySteps, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.async_step_devices(user_input)

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(title=NAME, data={}, options=self._data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SimawayOptionsFlow()


class SimawayOptionsFlow(_SimawaySteps, OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._data = dict(self.config_entry.options)
        return await self.async_step_devices()

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._data)
