"""Tests d'intégration dans un Home Assistant de test."""

from datetime import timedelta
from unittest.mock import patch

import pytest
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

from custom_components.simaway.const import DOMAIN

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
    entry = MockConfigEntry(domain=DOMAIN, options=OPTIONS, title="SimAway")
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
    _, calls = setup
    events = async_capture_events(hass, "simaway_action")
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
    assert any("/simaway/simaway-card.js" in url for url in hass.data[DATA_EXTRA_MODULE_URL].urls)
    client = await hass_client()
    resp = await client.get("/simaway/simaway-card.js")
    assert resp.status == 200
    assert "customElements.define(\"simaway-card\"" in await resp.text()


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
