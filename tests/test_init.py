"""Tests d'intégration dans un Home Assistant de test."""

from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import voluptuous as vol
from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
)

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.homeon.const import DOMAIN

OPTIONS = {
    "lights": ["light.salon", "light.cuisine"],
    "covers": ["cover.salon"],
    "switches": ["switch.tv"],
    "rooms": {},
    "auto_start": True,
    "presence_entity": "zone.home",
    "departure_delay": 10,
    "auto_stop": True,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def isolated_config_dir(hass: HomeAssistant, tmp_path):
    """Chaque test a son propre dossier de configuration (fichiers de sauvegarde)."""
    hass.config.config_dir = str(tmp_path)
    yield


@pytest.fixture
async def setup(hass: HomeAssistant):
    await hass.config.async_set_time_zone("Europe/Paris")
    hass.config.latitude, hass.config.longitude = 48.85, 2.35
    area_reg = ar.async_get(hass)
    ent_reg = er.async_get(hass)
    for entity_id, area in (("light.salon", "Salon"), ("light.cuisine", "Cuisine"), ("cover.salon", "Salon"), ("switch.tv", "Salon")):
        domain, obj = entity_id.split(".")
        entry = ent_reg.async_get_or_create(domain, "test", obj, suggested_object_id=obj)
        area_id = (area_reg.async_get_area_by_name(area) or area_reg.async_create(area)).id
        ent_reg.async_update_entity(entry.entity_id, area_id=area_id)
        hass.states.async_set(entity_id, "closed" if domain == "cover" else "off")
    hass.states.async_set("zone.home", "2")
    calls = {
        # NB : switch.* n'est pas simulé, l'intégration charge le vrai domaine switch.
        (d, s): async_mock_service(hass, d, s)
        for d, s in (("light", "turn_on"), ("light", "turn_off"), ("cover", "open_cover"), ("cover", "close_cover"))
    }
    entry = MockConfigEntry(domain=DOMAIN, options=OPTIONS, title="HomeOn")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, calls


async def test_entities_created(hass: HomeAssistant, setup):
    assert hass.states.get("switch.simulateur_de_presence_presence_simulation").state == "off"
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"
    assert hass.states.get("switch.simulateur_de_presence_test_mode_accelerated") is not None
    assert hass.states.get("button.simulateur_de_presence_preview_schedule") is not None
    assert hass.states.get("datetime.simulateur_de_presence_scheduled_start") is not None


async def test_manual_start_stop(hass: HomeAssistant, setup):
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    state = hass.states.get("sensor.simulateur_de_presence_status")
    assert state.state == "active"
    assert state.attributes["upcoming"]
    assert hass.states.get("sensor.simulateur_de_presence_next_action").state not in ("unknown", None)
    await hass.services.async_call(DOMAIN, "stop", {}, blocking=True)
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"


async def test_scheduled_start(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    await hass.services.async_call(DOMAIN, "start", {"delay": 30}, blocking=True)
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "scheduled"
    assert hass.states.get("switch.simulateur_de_presence_presence_simulation").state == "on"
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "active"


async def test_presence_auto_start_and_stop(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    hass.states.async_set("zone.home", "0")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "scheduled"
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "active"
    hass.states.async_set("zone.home", "1")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"


async def test_test_mode_runs_and_restores(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    _, calls = setup
    await hass.services.async_call(DOMAIN, "test", {"period": "evening", "speed": 600}, blocking=True)
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "test"
    # ~10 h de soirée à ×600 = ~1 minute
    for _ in range(40):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert calls[("light", "turn_on")]
    assert calls[("cover", "close_cover")]
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"


async def test_dry_run_does_not_control(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    _, calls = setup
    await hass.services.async_call(DOMAIN, "test", {"speed": 600, "dry_run": True}, blocking=True)
    for _ in range(40):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not any(calls.values())


async def test_preview_response(hass: HomeAssistant, setup):
    result = await hass.services.async_call(
        DOMAIN, "preview", {"hours": 24, "notify": True}, blocking=True, return_response=True
    )
    actions = result["actions"]
    assert actions
    assert {a["area"] for a in actions} <= {"Salon", "Cuisine"}


async def test_config_flow(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "devices"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "no_devices"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"lights": ["light.x"]})
    assert result["step_id"] == "rooms"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"(sans pièce)": "living"})
    assert result["step_id"] == "constraints"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"light.x (light.x)": "custom"}
    )
    assert result["step_id"] == "slots"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"light.x (light.x) – début": "20:00:00", "light.x (light.x) – fin": "20:00:00"}
    )
    assert result["errors"] == {"base": "empty_slot"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"light.x (light.x) – début": "22:00:00", "light.x (light.x) – fin": "06:00:00"}
    )
    assert result["step_id"] == "schedule"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "behavior"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["options"]["lights"] == ["light.x"]
    assert result["options"]["rooms"] == {"": "living"}
    assert result["options"]["constraints"] == {
        "light.x": {"mode": "custom", "start": "22:00:00", "end": "06:00:00"}
    }


async def test_resume_after_restart(hass: HomeAssistant, setup):
    entry, _ = setup
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "active"


@pytest.mark.freeze_time("2026-12-16 20:00:00+00:00")  # 21h à Paris : soirée au salon
async def test_catch_up_when_leaving_in_the_evening(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    entry, calls = setup
    hass.config_entries.async_update_entry(entry, options={**entry.options, "discreet": False})
    await hass.async_block_till_done()
    events = async_capture_events(hass, "homeon_action")
    hass.states.async_set("cover.salon", "open")
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    freezer.tick(timedelta(minutes=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    done = {(e.data["entity_id"], e.data["service"]) for e in events}
    # À 21h : salon allumé (lumière + TV), volets fermés, cuisine déjà éteinte.
    assert {("light.salon", "turn_on"), ("switch.tv", "turn_on"), ("cover.salon", "close_cover")} <= done
    assert [c.data["entity_id"] for c in calls[("light", "turn_on")]] == ["light.salon"]
    assert [c.data["entity_id"] for c in calls[("cover", "close_cover")]] == ["cover.salon"]


async def test_datetime_entity_schedules(hass: HomeAssistant, setup):
    when = dt_util.now() + timedelta(hours=2)
    await hass.services.async_call(
        "datetime", "set_value",
        {"entity_id": "datetime.simulateur_de_presence_scheduled_start", "datetime": when.replace(microsecond=0)},
        blocking=True,
    )
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "scheduled"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.simulateur_de_presence_presence_simulation"}, blocking=True
    )
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"


async def test_options_flow(hass: HomeAssistant, setup):
    entry, _ = setup
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    assert result["step_id"] == "devices"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"lights": ["light.salon"], "covers": [], "switches": []})
    assert result["step_id"] == "rooms"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"Salon": "living"})
    assert result["step_id"] == "constraints"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"salon (light.salon)": "night"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"jitter": 5})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["lights"] == ["light.salon"] and entry.options["jitter"] == 5
    assert entry.options["constraints"] == {"light.salon": {"mode": "night"}}


async def test_next_action_description(hass: HomeAssistant, setup):
    assert hass.states.get("sensor.simulateur_de_presence_next_action_details").state == "Aucune action prévue"
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    desc = hass.states.get("sensor.simulateur_de_presence_next_action_details").state
    nxt = hass.states.get("sensor.simulateur_de_presence_next_action")
    assert nxt.attributes["description"] == desc
    # ex. « 17:06 · Fermer salon (Salon, fermeture des volets) »
    assert " · " in desc and any(v in desc for v in ("Allumer", "Éteindre", "Ouvrir", "Fermer"))


async def test_preview_response_is_descriptive(hass: HomeAssistant, setup):
    result = await hass.services.async_call(
        DOMAIN, "preview", {"hours": 24, "notify": False}, blocking=True, return_response=True
    )
    first = result["actions"][0]
    assert {"time", "day", "name", "verb", "icon", "description"} <= first.keys()
    assert first["day"].split()[0] in ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


async def test_card_is_registered(hass: HomeAssistant, hass_client):
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

    assert await async_setup_component(hass, "frontend", {})
    entry = MockConfigEntry(domain=DOMAIN, options=OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert any("/homeon/homeon-card.js" in url for url in hass.data[DATA_EXTRA_MODULE_URL].urls)
    client = await hass_client()
    resp = await client.get("/homeon/homeon-card.js")
    assert resp.status == 200
    assert "customElements.define(\"homeon-card\"" in await resp.text()


async def test_garden_and_constraints_in_preview(hass: HomeAssistant, setup):
    entry, _ = setup
    hass.states.async_set("light.jardin", "off", {"friendly_name": "Jardin"})
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "garden_lights": ["light.jardin"],
            "constraints": {"switch.tv": {"mode": "custom", "start": "20:00:00", "end": "22:00:00"}},
        },
    )
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        DOMAIN, "preview", {"hours": 48, "notify": False}, blocking=True, return_response=True
    )
    actions = result["actions"]
    garden = [a for a in actions if a["entity_id"] == "light.jardin"]
    assert garden and all(a["icon"] == "🌳" and a["area"] == "Extérieur" for a in garden)
    for a in actions:
        if a["entity_id"] == "switch.tv":
            assert "20:00" <= a["time"] <= "22:00"
    days = {a["day"] for a in actions}
    assert len(days) >= 2  # aperçu sur 48 h


async def test_daytime_media_player_plays_stream(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    entry, _ = setup
    features = 4 | 128 | 256 | 512 | 4096  # volume, on, off, play_media, stop
    hass.states.async_set("media_player.enceinte", "off", {"supported_features": features, "volume_level": 0.6})
    mp = {s: async_mock_service(hass, "media_player", s) for s in ("turn_on", "turn_off", "volume_set", "play_media", "media_stop")}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            "daytime_devices": ["media_player.enceinte"],
            "daytime_level": "high",
            "media_content_id": "http://radio.example/live.mp3",
            "media_volume": 25,
        },
    )
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "test", {"period": "daytime", "speed": 600}, blocking=True)
    for _ in range(40):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        if mp["volume_set"] and hass.states.get("media_player.enceinte").attributes["volume_level"] == 0.6:
            # l'enceinte (simulée) applique le volume demandé
            hass.states.async_set("media_player.enceinte", "playing", {"supported_features": features, "volume_level": 0.25})
    assert mp["turn_on"] and mp["play_media"] and mp["media_stop"] and mp["turn_off"]
    assert mp["play_media"][0].data["media_content_id"] == "http://radio.example/live.mp3"
    assert mp["volume_set"][0].data["volume_level"] == 0.25
    # fin du test : le volume d'origine est restauré
    assert mp["volume_set"][-1].data["volume_level"] == 0.6
    assert hass.states.get("sensor.simulateur_de_presence_status").state == "off"


async def test_config_flow_daytime_step(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"daytime_devices": ["media_player.enceinte", "switch.prise_tv"]}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"(sans pièce)": "living"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # contraintes
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # habitudes
    assert result["step_id"] == "daytime"
    assert "media_content_id" in result["data_schema"].schema
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"daytime_level": "low", "media_content_id": "http://x/y.mp3", "media_volume": 30}
    )
    assert result["step_id"] == "daytime_slots"
    slots = {
        "slot1_earliest": "10:00:00", "slot1_latest": "09:00:00", "slot1_duration": 60,
        "slot2_earliest": "12:00:00", "slot2_latest": "12:30:00", "slot2_duration": 45,
        "slot3_earliest": "15:00:00", "slot3_latest": "16:00:00", "slot3_duration": 0,
        "slot4_earliest": "17:00:00", "slot4_latest": "17:30:00", "slot4_duration": 30,
    }
    result = await hass.config_entries.flow.async_configure(result["flow_id"], slots)
    assert result["errors"] == {"slot1_latest": "slot_order"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**slots, "slot1_latest": "10:30:00"})
    assert result["step_id"] == "behavior"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["options"]["daytime_level"] == "low"
    assert result["options"]["media_volume"] == 30
    assert result["options"]["daytime_slots"][0] == {"earliest": "10:00:00", "latest": "10:30:00", "duration": 60}
    assert result["options"]["daytime_slots"][2]["duration"] == 0


# ------------------------------------------------------------ confidentialité
async def test_planning_attributes_not_recorded(hass: HomeAssistant, setup):
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    status = hass.states.get("sensor.simulateur_de_presence_status")
    assert status.attributes["upcoming"]  # visibles en direct…
    from homeassistant.helpers import entity_platform

    entities = {
        e.entity_id: e
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        for e in platform.entities.values()
    }
    unrecorded = entities["sensor.simulateur_de_presence_status"]._unrecorded_attributes
    # …mais jamais écrits dans l'historique
    assert {"upcoming", "last_action", "scheduled_start", "started_at", "source"} <= unrecorded
    assert {"description", "entity_id", "area", "reason"} <= entities[
        "sensor.simulateur_de_presence_next_action"
    ]._unrecorded_attributes


async def test_discreet_mode_no_logbook_no_events(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    events = async_capture_events(hass, "homeon_action")
    states = async_capture_events(hass, "homeon_state_changed")
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    for _ in range(30):
        freezer.tick(timedelta(minutes=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not events and not states
    # en test, les actions restent visibles
    await hass.services.async_call(DOMAIN, "stop", {}, blocking=True)
    await hass.services.async_call(DOMAIN, "test", {"speed": 600}, blocking=True)
    for _ in range(40):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert events and all(e.data["test"] for e in events)


async def test_seed_rotates_after_simulation(hass: HomeAssistant, setup):
    def plan():
        return [(a.when, a.entity_id, a.service) for a in engine.preview(48)]

    engine = hass.config_entries.async_entries(DOMAIN)[0].runtime_data
    before = plan()
    assert plan() == before  # l'aperçu est stable…
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    assert plan() == before  # …et correspond à ce qui est exécuté
    await hass.services.async_call(DOMAIN, "stop", {}, blocking=True)
    assert plan() != before  # nouveau tirage pour le prochain départ


# ------------------------------------------------------------ vigilance météo
async def test_vigilance_closes_covers_until_end(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    entry, calls = setup
    hass.states.async_set("sensor.vigilance", "Vert", {"Vent violent": "Vert"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "vigilance_entity": "sensor.vigilance"})
    await hass.async_block_till_done()
    hass.states.async_set("cover.salon", "open")
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    calls[("cover", "close_cover")].clear()
    # Jaune : rien ne change
    hass.states.async_set("sensor.vigilance", "Jaune", {"Vent violent": "Jaune"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").attributes["weather_alert"] is False
    # Orange (dans un attribut Météo-France) : fermeture de tous les volets
    hass.states.async_set("sensor.vigilance", "Orange", {"Vent violent": "Orange", "Orages": "Jaune"})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.simulateur_de_presence_status").attributes["weather_alert"] is True
    freezer.tick(timedelta(minutes=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    closes = calls[("cover", "close_cover")]
    assert closes and {c.data["entity_id"] for c in closes} == {"cover.salon"}
    # Pendant l'alerte : aucune ouverture ni mi-hauteur, sur 48 h
    for _ in range(96):
        freezer.tick(timedelta(minutes=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert not calls[("cover", "open_cover")]


async def test_vigilance_meteoalarm_red_and_threshold(hass: HomeAssistant):
    from custom_components.homeon.engine import alert_level
    from homeassistant.core import State

    assert alert_level(State("binary_sensor.meteoalarm", "on", {"awareness_level": "4; red"})) == 4
    assert alert_level(State("binary_sensor.meteoalarm", "off", {})) == 1
    assert alert_level(State("sensor.vigilance", "Rouge", {})) == 4
    assert alert_level(State("sensor.vigilance", "Jaune", {"friendly_name": "Orange county alert"})) == 2
    assert alert_level(State("sensor.vigilance", "unavailable", {})) == 0


async def test_vigilance_end_resumes_plan_and_half_height_execution(hass: HomeAssistant, setup):
    from custom_components.homeon.planner import Action

    entry, calls = setup
    calls[("cover", "set_cover_position")] = async_mock_service(hass, "cover", "set_cover_position")
    engine = entry.runtime_data
    now = dt_util.utcnow()
    # Volet sans réglage de position : la mi-hauteur est ignorée
    hass.states.async_set("cover.salon", "open", {"supported_features": 3})
    await engine._async_execute(Action(now, "cover.salon", "set_cover_position", "Salon", "test", 50))
    assert not calls[("cover", "set_cover_position")]
    # Volet positionnable : envoyé avec la position
    hass.states.async_set("cover.salon", "open", {"supported_features": 15, "current_position": 100})
    await engine._async_execute(Action(now, "cover.salon", "set_cover_position", "Salon", "test", 50))
    await hass.async_block_till_done()
    assert calls[("cover", "set_cover_position")][0].data == {"entity_id": "cover.salon", "position": 50}
    # Pendant une vigilance, ni ouverture ni mi-hauteur
    engine.weather_alert = True
    await engine._async_execute(Action(now, "cover.salon", "open_cover", "Salon", "test"))
    await engine._async_execute(Action(now, "cover.salon", "set_cover_position", "Salon", "test", 50))
    await hass.async_block_till_done()
    assert not calls[("cover", "open_cover")] and len(calls[("cover", "set_cover_position")]) == 1


@pytest.mark.freeze_time("2026-12-16 10:00:00+00:00")  # 11h : volets normalement ouverts
async def test_vigilance_end_reopens_covers(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    entry, calls = setup
    hass.states.async_set("sensor.vigilance", "Rouge", {})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "vigilance_entity": "sensor.vigilance"})
    await hass.async_block_till_done()
    hass.states.async_set("cover.salon", "closed")
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    freezer.tick(timedelta(minutes=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not calls[("cover", "open_cover")]  # rouge au démarrage : reste fermé
    hass.states.async_set("sensor.vigilance", "Vert", {})
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in calls[("cover", "open_cover")]] == ["cover.salon"]


async def test_options_flow_vigilance_and_discreet(hass: HomeAssistant, setup):
    entry, _ = setup
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"lights": [], "covers": ["cover.salon"], "switches": []})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"Salon": "living"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})  # contraintes
    assert result["step_id"] == "schedule"
    assert {"cover_half", "vigilance_entity", "vigilance_level"} <= {str(k) for k in result["data_schema"].schema}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"vigilance_entity": "sensor.vigilance", "vigilance_level": "red", "cover_half_position": 40}
    )
    assert result["step_id"] == "behavior"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"discreet": False})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["vigilance_entity"] == "sensor.vigilance"
    assert entry.options["vigilance_level"] == "red"
    assert entry.options["cover_half_position"] == 40
    assert entry.options["discreet"] is False


# ------------------------------------------- commandes marche/arrêt (bascule)
async def test_no_off_command_without_prior_on(hass: HomeAssistant, setup):
    from custom_components.homeon.planner import Action

    entry, calls = setup
    engine = entry.runtime_data
    now = dt_util.utcnow()
    # Lampe affichée « allumée » mais jamais allumée par la simulation : aucun arrêt envoyé
    hass.states.async_set("light.salon", "on")
    await engine._async_execute(Action(now, "light.salon", "turn_off", "Salon", "test"))
    await hass.async_block_till_done()
    assert not calls[("light", "turn_off")]
    # Allumée par la simulation → l'arrêt est envoyé
    await engine._async_execute(Action(now, "light.salon", "turn_on", "Salon", "test"))
    await engine._async_execute(Action(now, "light.salon", "turn_on", "Salon", "test"))  # 2e marche ignorée
    await engine._async_execute(Action(now, "light.salon", "turn_off", "Salon", "test"))
    await engine._async_execute(Action(now, "light.salon", "turn_off", "Salon", "test"))  # 2e arrêt ignoré
    await hass.async_block_till_done()
    assert len(calls[("light", "turn_on")]) == 1
    assert len(calls[("light", "turn_off")]) == 1


@pytest.mark.freeze_time("2026-12-16 20:00:00+00:00")  # 21h à Paris
async def test_catch_up_only_turns_on(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    _, calls = setup
    # La cuisine semble allumée et le salon aussi : au départ on les suppose éteints,
    # donc pas d'arrêt de rattrapage pour la cuisine, et le salon est allumé (une fois).
    hass.states.async_set("light.cuisine", "on")
    hass.states.async_set("light.salon", "on")
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    freezer.tick(timedelta(minutes=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not calls[("light", "turn_off")]
    assert [c.data["entity_id"] for c in calls[("light", "turn_on")]] == ["light.salon"]


async def test_stop_turns_off_only_what_simulation_turned_on(hass: HomeAssistant, setup):
    from custom_components.homeon.planner import Action

    entry, calls = setup
    engine = entry.runtime_data
    hass.states.async_set("light.cuisine", "on")  # allumée par l'occupant, pas par la simulation
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    engine._queue.clear()
    await engine._async_execute(Action(dt_util.utcnow(), "light.salon", "turn_on", "Salon", "test"))
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "stop", {"restore": True}, blocking=True)
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in calls[("light", "turn_off")]] == ["light.salon"]
    assert len(calls[("light", "turn_on")]) == 1  # jamais de « remise en marche » de la cuisine


async def test_turned_on_survives_restart(hass: HomeAssistant, setup):
    from custom_components.homeon.planner import Action

    entry, calls = setup
    await hass.services.async_call(DOMAIN, "start", {}, blocking=True)
    await entry.runtime_data._async_execute(Action(dt_util.utcnow(), "light.salon", "turn_on", "Salon", "test"))
    await entry.runtime_data._async_save()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    engine = entry.runtime_data
    await engine._async_execute(Action(dt_util.utcnow(), "light.salon", "turn_off", "Salon", "test"))
    await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in calls[("light", "turn_off")]] == ["light.salon"]


async def test_test_mode_balanced_commands(hass: HomeAssistant, setup, freezer: FrozenDateTimeFactory):
    _, calls = setup
    hass.states.async_set("light.cuisine", "on")
    await hass.services.async_call(DOMAIN, "test", {"period": "full_day", "speed": 600}, blocking=True)
    for _ in range(60):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    for entity in ("light.salon", "light.cuisine"):
        ons = [c for c in calls[("light", "turn_on")] if c.data["entity_id"] == entity]
        offs = [c for c in calls[("light", "turn_off")] if c.data["entity_id"] == entity]
        assert len(offs) <= len(ons), entity  # jamais plus d'arrêts que de marches


# ------------------------------------------------- sauvegarde / restauration
async def test_backup_written_on_setup_and_change(hass: HomeAssistant, setup):
    import json

    entry, _ = setup
    path = Path(hass.config.path("homeon_sauvegarde.json"))
    data = json.loads(path.read_text())
    assert data["format"] == "homeon-configuration"
    assert data["options"]["lights"] == entry.options["lights"]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "jitter": 7})
    await hass.async_block_till_done()
    assert json.loads(path.read_text())["options"]["jitter"] == 7
    previous = json.loads(Path(hass.config.path("homeon_sauvegarde.precedente.json")).read_text())
    assert previous["options"].get("jitter") != 7


async def test_config_flow_restores_backup(hass: HomeAssistant, setup):
    entry, _ = setup
    saved = dict(entry.options)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu" and result["menu_options"] == ["restore", "devices"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "restore"})
    assert result["step_id"] == "restore"
    assert result["description_placeholders"]["missing"] == "aucun"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
    assert result["options"]["lights"] == saved["lights"]
    assert result["options"]["rooms"] == saved["rooms"]


async def test_config_flow_without_backup_goes_to_devices(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "devices"
    Path(hass.config.path("homeon_sauvegarde.json")).write_text("pas du json")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "devices"


async def test_restore_service_and_options_menu(hass: HomeAssistant, setup):
    import json

    entry, _ = setup
    path = Path(hass.config.path("autre.json"))
    path.write_text(json.dumps({
        "format": "homeon-configuration", "version": 1,
        "options": {**entry.options, "lights": ["light.salon", "light.disparue"], "inconnu": 1},
    }))
    response = await hass.services.async_call(
        DOMAIN, "restore", {"file": "autre.json"}, blocking=True, return_response=True
    )
    await hass.async_block_till_done()
    assert response["missing_entities"] == ["light.disparue"]
    assert entry.options["lights"] == ["light.salon", "light.disparue"]
    assert "inconnu" not in entry.options
    # Le service de sauvegarde écrit dans le dossier de configuration seulement
    response = await hass.services.async_call(DOMAIN, "backup", {"file": "copie.json"}, blocking=True, return_response=True)
    assert json.loads(Path(response["file"]).read_text())["options"]["lights"][1] == "light.disparue"
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "backup", {"file": "../x.json"}, blocking=True, return_response=True)
    # Options : menu → restaurer depuis la sauvegarde par défaut
    Path(hass.config.path("homeon_sauvegarde.json")).write_text("{}")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "restore"})
    assert result["type"] == "abort" and result["reason"] == "invalid_backup"


async def test_migration_from_legacy_simaway_entry(hass: HomeAssistant, setup):
    entry, _ = setup
    options = dict(entry.options)
    assert await hass.config_entries.async_remove(entry.entry_id)
    Path(hass.config.path("homeon_sauvegarde.json")).unlink()
    # Ancienne installation « simaway » : entrée et entité encore présentes
    legacy = MockConfigEntry(domain="simaway", options={**options, "jitter": 9}, title="Simulateur de présence")
    legacy.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "switch", "simaway", "x_simulation", suggested_object_id="simulateur_de_presence_presence_simulation",
        config_entry=legacy,
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "menu"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "restore"})
    assert "simaway" in result["description_placeholders"]["source"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert result["type"] == "create_entry" and result["options"]["jitter"] == 9
    assert not hass.config_entries.async_entries("simaway")
    assert hass.states.get("switch.simulateur_de_presence_presence_simulation") is not None
    assert hass.states.get("switch.simulateur_de_presence_presence_simulation_2") is None
