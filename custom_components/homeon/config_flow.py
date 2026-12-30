"""Configuration via l'interface : appareils, pièces, habitudes, présence, test."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector

from .const import (
    CONF_AUTO_START,
    CONF_AUTO_STOP,
    CONF_CONSTRAINTS,
    CONF_BEDTIME,
    CONF_COVER_CLOSE_OFFSET,
    CONF_COVER_HALF,
    CONF_COVER_HALF_POSITION,
    CONF_COVER_OPEN_OFFSET,
    CONF_COVERS,
    CONF_DEPARTURE_DELAY,
    CONF_DAYTIME_DEVICES,
    CONF_DAYTIME_LEVEL,
    CONF_DAYTIME_SLOTS,
    CONF_DINNER_TIME,
    CONF_DISCREET,
    CONF_GARDEN_LIGHTS,
    CONF_GARDEN_MORNING,
    CONF_GARDEN_OFF_TIME,
    CONF_JITTER,
    CONF_LIGHTS,
    CONF_MEDIA_CONTENT_ID,
    CONF_MEDIA_CONTENT_TYPE,
    CONF_MEDIA_VOLUME,
    CONF_PRESENCE_ENTITY,
    CONF_RESTORE_ON_STOP,
    CONF_ROOMS,
    CONF_SWITCHES,
    CONF_TEST_DRY_RUN,
    CONF_VIGILANCE_ENTITY,
    CONF_VIGILANCE_LEVEL,
    CONF_TEST_PERIOD,
    CONF_TEST_SPEED,
    CONF_WAKE_TIME,
    CONF_WEEKEND_BEDTIME,
    CONF_WEEKEND_WAKE_TIME,
    DAYTIME_SLOT_COUNT,
    DEFAULTS,
    DEVICE_KEYS,
    DOMAIN,
    NAME,
    PERIODS,
    VIGILANCE_LEVELS,
)
from .backup import async_read_backup, clean_options, legacy_entry, summary
from .engine import area_name
from .planner import DAYTIME_LEVELS, CONSTRAINT_CUSTOM, CONSTRAINT_NONE, CONSTRAINTS, ROLES, guess_role

NO_AREA_LABEL = "(sans pièce)"


def _entities(domains: list[str]) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domains, multiple=True))


def _minutes(low: int, high: int) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=low, max=high, step=1, unit_of_measurement="min", mode=selector.NumberSelectorMode.BOX)
    )


class _HomeOnSteps:
    """Étapes communes à la création et à la modification des options."""

    hass: Any
    _data: dict[str, Any]

    def _get(self, key: str) -> Any:
        return self._data.get(key, DEFAULTS[key])

    async def async_step_devices(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data.update(user_input)
            if not any(user_input.get(k) for k in DEVICE_KEYS):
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
                vol.Optional(CONF_DAYTIME_DEVICES, default=self._get(CONF_DAYTIME_DEVICES)): _entities(
                    ["switch", "input_boolean", "media_player"]
                ),
                vol.Optional(CONF_GARDEN_LIGHTS, default=self._get(CONF_GARDEN_LIGHTS)): _entities(
                    ["light", "switch"]
                ),
            }
        )
        return self.async_show_form(step_id="devices", data_schema=schema, errors=errors)

    def _areas(self) -> list[str]:
        names = {
            area_name(self.hass, entity_id)
            for key in DEVICE_KEYS
            for entity_id in self._get(key)
        }
        return sorted(names)

    def _all_entities(self) -> list[str]:
        return list(dict.fromkeys(e for key in DEVICE_KEYS for e in self._get(key)))

    def _label(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        name = state.name if state else entity_id
        return f"{name} ({entity_id})"

    async def async_step_rooms(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Rôle de chaque pièce : c'est ce qui coordonne le parcours simulé."""
        areas = self._areas()
        labels = {area: area or NO_AREA_LABEL for area in areas}
        if user_input is not None:
            self._data[CONF_ROOMS] = {area: user_input[labels[area]] for area in areas}
            return await self.async_step_constraints()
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

    async def async_step_constraints(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Plage de fonctionnement facultative pour chaque appareil."""
        entities = self._all_entities()
        labels = {e: self._label(e) for e in entities}
        current = self._get(CONF_CONSTRAINTS)
        if user_input is not None:
            constraints = {}
            for entity_id in entities:
                mode = user_input.get(labels[entity_id], CONSTRAINT_NONE)
                if mode != CONSTRAINT_NONE:
                    constraints[entity_id] = {**current.get(entity_id, {}), "mode": mode}
            self._data[CONF_CONSTRAINTS] = constraints
            if any(c["mode"] == CONSTRAINT_CUSTOM for c in constraints.values()):
                return await self.async_step_slots()
            return await self.async_step_schedule()
        mode_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=CONSTRAINTS, translation_key="constraint", mode=selector.SelectSelectorMode.DROPDOWN
            )
        )
        schema = vol.Schema(
            {
                vol.Required(labels[e], default=current.get(e, {}).get("mode", CONSTRAINT_NONE)): mode_selector
                for e in entities
            }
        )
        return self.async_show_form(step_id="constraints", data_schema=schema)

    async def async_step_slots(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Créneaux personnalisés (début / fin, le créneau peut passer minuit)."""
        constraints = self._data[CONF_CONSTRAINTS]
        custom = [e for e, c in constraints.items() if c["mode"] == CONSTRAINT_CUSTOM]
        keys = {e: (f"{self._label(e)} – début", f"{self._label(e)} – fin") for e in custom}
        errors: dict[str, str] = {}
        if user_input is not None:
            for entity_id, (start_key, end_key) in keys.items():
                start, end = user_input[start_key], user_input[end_key]
                if start == end:
                    errors["base"] = "empty_slot"
                constraints[entity_id] = {"mode": CONSTRAINT_CUSTOM, "start": start, "end": end}
            if not errors:
                return await self.async_step_schedule()
        time_sel = selector.TimeSelector()
        fields: dict = {}
        for entity_id, (start_key, end_key) in keys.items():
            saved = constraints[entity_id]
            fields[vol.Required(start_key, default=saved.get("start", "18:00:00"))] = time_sel
            fields[vol.Required(end_key, default=saved.get("end", "23:00:00"))] = time_sel
        return self.async_show_form(step_id="slots", data_schema=vol.Schema(fields), errors=errors)

    async def async_step_schedule(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._data.update(user_input)
            if self._get(CONF_COVERS):
                if CONF_VIGILANCE_ENTITY not in user_input:
                    self._data[CONF_VIGILANCE_ENTITY] = ""  # champ vidé
                self._data[CONF_COVER_HALF_POSITION] = int(self._get(CONF_COVER_HALF_POSITION))
            if self._get(CONF_DAYTIME_DEVICES):
                return await self.async_step_daytime()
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
                vol.Required(CONF_GARDEN_OFF_TIME, default=self._get(CONF_GARDEN_OFF_TIME)): time_sel,
                vol.Required(CONF_GARDEN_MORNING, default=self._get(CONF_GARDEN_MORNING)): selector.BooleanSelector(),
            }
        )
        if self._get(CONF_COVERS):
            schema = schema.extend(
                {
                    vol.Required(CONF_COVER_HALF, default=self._get(CONF_COVER_HALF)): selector.BooleanSelector(),
                    vol.Required(CONF_COVER_HALF_POSITION, default=self._get(CONF_COVER_HALF_POSITION)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=10, max=90, step=5, unit_of_measurement="%", mode=selector.NumberSelectorMode.SLIDER)
                    ),
                    vol.Optional(
                        CONF_VIGILANCE_ENTITY,
                        description={"suggested_value": self._get(CONF_VIGILANCE_ENTITY) or None},
                    ): selector.EntitySelector(selector.EntitySelectorConfig(domain=["sensor", "binary_sensor"])),
                    vol.Required(CONF_VIGILANCE_LEVEL, default=self._get(CONF_VIGILANCE_LEVEL)): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=list(VIGILANCE_LEVELS), translation_key="vigilance_level")
                    ),
                }
            )
        return self.async_show_form(step_id="schedule", data_schema=schema)

    async def async_step_daytime(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Activité en journée : TV, radio, enceintes."""
        if user_input is not None:
            self._data.update(user_input)
            self._data[CONF_MEDIA_VOLUME] = int(self._data.get(CONF_MEDIA_VOLUME, DEFAULTS[CONF_MEDIA_VOLUME]))
            self._data.setdefault(CONF_MEDIA_CONTENT_ID, "")
            if self._data[CONF_DAYTIME_LEVEL] != "off":
                return await self.async_step_daytime_slots()
            return await self.async_step_behavior()
        fields: dict = {
            vol.Required(CONF_DAYTIME_LEVEL, default=self._get(CONF_DAYTIME_LEVEL)): selector.SelectSelector(
                selector.SelectSelectorConfig(options=DAYTIME_LEVELS, translation_key="daytime_level")
            ),
        }
        if any(e.startswith("media_player.") for e in self._get(CONF_DAYTIME_DEVICES)):
            fields.update(
                {
                    vol.Optional(
                        CONF_MEDIA_CONTENT_ID,
                        description={"suggested_value": self._get(CONF_MEDIA_CONTENT_ID)},
                    ): selector.TextSelector(),
                    vol.Required(CONF_MEDIA_CONTENT_TYPE, default=self._get(CONF_MEDIA_CONTENT_TYPE)): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=["music", "audio/mpeg", "channel", "playlist", "url"], custom_value=True)
                    ),
                    vol.Required(CONF_MEDIA_VOLUME, default=self._get(CONF_MEDIA_VOLUME)): selector.NumberSelector(
                        selector.NumberSelectorConfig(min=0, max=100, step=5, unit_of_measurement="%", mode=selector.NumberSelectorMode.SLIDER)
                    ),
                }
            )
        return self.async_show_form(step_id="daytime", data_schema=vol.Schema(fields))

    async def async_step_daytime_slots(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Créneaux d'activité en journée : fenêtre de début et durée maximale."""
        current = list(self._get(CONF_DAYTIME_SLOTS))
        errors: dict[str, str] = {}
        if user_input is not None:
            slots = []
            for i in range(1, DAYTIME_SLOT_COUNT + 1):
                earliest, latest = user_input[f"slot{i}_earliest"], user_input[f"slot{i}_latest"]
                duration = int(user_input[f"slot{i}_duration"])
                if duration and latest < earliest:
                    errors[f"slot{i}_latest"] = "slot_order"
                slots.append({"earliest": earliest, "latest": latest, "duration": duration})
            if not errors:
                self._data[CONF_DAYTIME_SLOTS] = slots
                return await self.async_step_behavior()
            current = slots
        defaults = DEFAULTS[CONF_DAYTIME_SLOTS]
        time_sel = selector.TimeSelector()
        fields: dict = {}
        for i in range(1, DAYTIME_SLOT_COUNT + 1):
            slot = current[i - 1] if i - 1 < len(current) else defaults[i - 1]
            fields[vol.Required(f"slot{i}_earliest", default=slot["earliest"])] = time_sel
            fields[vol.Required(f"slot{i}_latest", default=slot["latest"])] = time_sel
            fields[vol.Required(f"slot{i}_duration", default=slot["duration"])] = _minutes(0, 240)
        return self.async_show_form(step_id="daytime_slots", data_schema=vol.Schema(fields), errors=errors)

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
                vol.Required(CONF_DISCREET, default=self._get(CONF_DISCREET)): selector.BooleanSelector(),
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

    async def async_step_restore(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Restaure la configuration : ancienne intégration « simaway » ou fichier de sauvegarde."""
        legacy = self._legacy_entry()
        if legacy is not None:
            backup = {"legacy": True, "options": clean_options(dict(legacy.options))}
        else:
            try:
                backup = await async_read_backup(self.hass)
            except HomeAssistantError:
                return self.async_abort(reason="invalid_backup")
            if backup is None:
                return self.async_abort(reason="no_backup")
        if user_input is not None:
            self._data = dict(backup["options"])
            if legacy is not None:
                # Supprime l'ancienne entrée : ses entités libèrent leurs noms pour HomeOn.
                await self.hass.config_entries.async_remove(legacy.entry_id)
            return self._finish()
        return self.async_show_form(
            step_id="restore", data_schema=vol.Schema({}), description_placeholders=summary(self.hass, backup)
        )

    def _legacy_entry(self) -> Any:
        return None

    def _finish(self) -> ConfigFlowResult:
        raise NotImplementedError


class HomeOnConfigFlow(_HomeOnSteps, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        try:
            has_backup = await async_read_backup(self.hass) is not None
        except HomeAssistantError:
            has_backup = False
        if has_backup or self._legacy_entry() is not None:
            # Réinstallation : proposer de reprendre la configuration sauvegardée.
            return self.async_show_menu(step_id="user", menu_options=["restore", "devices"])
        return await self.async_step_devices(user_input)

    def _legacy_entry(self) -> Any:
        return legacy_entry(self.hass)

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(title=NAME, data={}, options=self._data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HomeOnOptionsFlow()


class HomeOnOptionsFlow(_HomeOnSteps, OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._data = dict(self.config_entry.options)
        return self.async_show_menu(step_id="init", menu_options=["devices", "restore"])

    def _finish(self) -> ConfigFlowResult:
        return self.async_create_entry(data=self._data)
