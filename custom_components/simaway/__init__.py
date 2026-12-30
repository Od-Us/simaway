"""Simulateur de présence (HomeOn) pour Home Assistant."""

from __future__ import annotations

from datetime import timedelta
import logging
from pathlib import Path

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    PERIODS,
    PLATFORMS,
    SERVICE_PREVIEW,
    SERVICE_START,
    SERVICE_STOP,
    SERVICE_TEST,
)
from .backup import async_read_backup, async_write_backup, missing_entities
from .engine import SimawayEngine

type SimawayConfigEntry = ConfigEntry[SimawayEngine]

_LOGGER = logging.getLogger(__name__)

CARD_URL = f"/{DOMAIN}/simaway-card.js"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

START_SCHEMA = vol.Schema(
    {
        vol.Exclusive("start_at", "when"): cv.datetime,
        vol.Exclusive("delay", "when"): vol.All(vol.Coerce(int), vol.Range(min=0, max=7 * 24 * 60)),
    }
)
STOP_SCHEMA = vol.Schema({vol.Optional("restore"): cv.boolean})
TEST_SCHEMA = vol.Schema(
    {
        vol.Optional("period"): vol.In(PERIODS),
        vol.Optional("speed"): vol.All(vol.Coerce(float), vol.Range(min=1, max=600)),
        vol.Optional("dry_run"): cv.boolean,
    }
)
BACKUP_SCHEMA = vol.Schema({vol.Optional("file"): vol.All(cv.string, vol.Match(r"^[\w.-]+\.json$"))})
PREVIEW_SCHEMA = vol.Schema(
    {
        vol.Optional("hours", default=48): vol.All(vol.Coerce(int), vol.Range(min=1, max=72)),
        vol.Optional("notify", default=True): cv.boolean,
    }
)


def _engine(hass: HomeAssistant) -> SimawayEngine:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    raise HomeAssistantError("Le simulateur de présence n'est pas configuré")


async def _async_register_card(hass: HomeAssistant) -> None:
    """Sert la carte et la charge dans le frontend (visible dans « Ajouter une carte »)."""
    if hass.http is None or "frontend" not in hass.config.components:
        return
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    path = Path(__file__).parent / "frontend" / "simaway-card.js"
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(path), cache_headers=False)])
    integration = await async_get_integration(hass, DOMAIN)
    add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Enregistre les services et la carte du tableau de bord."""
    await _async_register_card(hass)

    async def start(call: ServiceCall) -> None:
        start_at = call.data.get("start_at")
        if start_at is not None:
            start_at = dt_util.as_utc(
                start_at if start_at.tzinfo else start_at.replace(tzinfo=dt_util.get_default_time_zone())
            )
        elif delay := call.data.get("delay"):
            start_at = dt_util.utcnow() + timedelta(minutes=delay)
        await _engine(hass).async_start(start_at)

    async def stop(call: ServiceCall) -> None:
        await _engine(hass).async_stop(call.data.get("restore"))

    async def test(call: ServiceCall) -> None:
        await _engine(hass).async_test(call.data.get("period"), call.data.get("speed"), call.data.get("dry_run"))

    async def preview(call: ServiceCall) -> ServiceResponse:
        engine = _engine(hass)
        actions = engine.preview(call.data["hours"])
        if call.data["notify"]:
            persistent_notification.async_create(
                hass,
                engine.format_preview(actions),
                f"Planning du simulateur ({call.data['hours']} h)",
                f"{DOMAIN}_preview",
            )
        return {"actions": [engine.action_info(a) for a in actions]}

    async def backup(call: ServiceCall) -> ServiceResponse:
        entry = _engine(hass).entry
        integration = await async_get_integration(hass, DOMAIN)
        path = await async_write_backup(hass, entry.options, integration.version, call.data.get("file"))
        return {"file": str(path)}

    async def restore(call: ServiceCall) -> ServiceResponse:
        entry = _engine(hass).entry
        data = await async_read_backup(hass, call.data.get("file"))
        if data is None:
            raise HomeAssistantError("Aucune sauvegarde trouvée dans le dossier de configuration")
        missing = missing_entities(hass, data["options"])
        hass.config_entries.async_update_entry(entry, options=data["options"])
        return {"created": data.get("created"), "missing_entities": missing}

    hass.services.async_register(DOMAIN, SERVICE_START, start, START_SCHEMA)
    hass.services.async_register(
        DOMAIN, "backup", backup, BACKUP_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "restore", restore, BACKUP_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(DOMAIN, SERVICE_STOP, stop, STOP_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_TEST, test, TEST_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_PREVIEW, preview, PREVIEW_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SimawayConfigEntry) -> bool:
    engine = SimawayEngine(hass, entry)
    entry.runtime_data = engine
    await engine.async_setup()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    # Sauvegarde automatique : conserve la configuration en cas de réinstallation.
    try:
        integration = await async_get_integration(hass, DOMAIN)
        await async_write_backup(hass, entry.options, integration.version)
    except HomeAssistantError as err:
        _LOGGER.warning("%s", err)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: SimawayConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SimawayConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_unload()
    return unloaded
