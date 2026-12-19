"""Constantes du simulateur de présence."""

from __future__ import annotations

from .planner import DEFAULT_DAYTIME_SLOTS

DOMAIN = "simaway"
NAME = "Simulateur de présence"

# Appareils
CONF_LIGHTS = "lights"
CONF_COVERS = "covers"
CONF_SWITCHES = "switches"
CONF_GARDEN_LIGHTS = "garden_lights"
CONF_DAYTIME_DEVICES = "daytime_devices"  # TV, radio, enceintes (prises ou media_player)
CONF_ROOMS = "rooms"  # {nom de pièce: rôle}
CONF_CONSTRAINTS = "constraints"  # {entity_id: {"mode": ..., "start": "HH:MM:SS", "end": ...}}

# Habitudes
CONF_WAKE_TIME = "wake_time"
CONF_WEEKEND_WAKE_TIME = "weekend_wake_time"
CONF_DINNER_TIME = "dinner_time"
CONF_BEDTIME = "bedtime"
CONF_WEEKEND_BEDTIME = "weekend_bedtime"
CONF_JITTER = "jitter"
CONF_COVER_OPEN_OFFSET = "cover_open_offset"
CONF_COVER_CLOSE_OFFSET = "cover_close_offset"
CONF_COVER_HALF = "cover_half"
CONF_COVER_HALF_POSITION = "cover_half_position"
CONF_VIGILANCE_ENTITY = "vigilance_entity"
CONF_VIGILANCE_LEVEL = "vigilance_level"
CONF_GARDEN_OFF_TIME = "garden_off_time"
CONF_GARDEN_MORNING = "garden_morning"

# Activité en journée
CONF_DAYTIME_LEVEL = "daytime_level"
CONF_DAYTIME_SLOTS = "daytime_slots"  # [{"earliest": "HH:MM:SS", "latest": ..., "duration": min}, ...]
DAYTIME_SLOT_COUNT = 4
CONF_MEDIA_CONTENT_ID = "media_content_id"
CONF_MEDIA_CONTENT_TYPE = "media_content_type"
CONF_MEDIA_VOLUME = "media_volume"

# Présence / comportement
CONF_AUTO_START = "auto_start"
CONF_PRESENCE_ENTITY = "presence_entity"
CONF_DEPARTURE_DELAY = "departure_delay"
CONF_AUTO_STOP = "auto_stop"
CONF_RESTORE_ON_STOP = "restore_on_stop"
CONF_DISCREET = "discreet"  # pas de journal ni d'événements hors test

# Test
CONF_TEST_SPEED = "test_speed"
CONF_TEST_PERIOD = "test_period"
CONF_TEST_DRY_RUN = "test_dry_run"

DEFAULTS: dict = {
    CONF_LIGHTS: [],
    CONF_COVERS: [],
    CONF_SWITCHES: [],
    CONF_GARDEN_LIGHTS: [],
    CONF_DAYTIME_DEVICES: [],
    CONF_ROOMS: {},
    CONF_CONSTRAINTS: {},
    CONF_WAKE_TIME: "07:00:00",
    CONF_WEEKEND_WAKE_TIME: "08:30:00",
    CONF_DINNER_TIME: "19:30:00",
    CONF_BEDTIME: "23:00:00",
    CONF_WEEKEND_BEDTIME: "23:45:00",
    CONF_JITTER: 20,
    CONF_COVER_OPEN_OFFSET: 15,
    CONF_COVER_CLOSE_OFFSET: 15,
    CONF_COVER_HALF: True,
    CONF_COVER_HALF_POSITION: 50,
    CONF_VIGILANCE_ENTITY: "",
    CONF_VIGILANCE_LEVEL: "orange",
    CONF_GARDEN_OFF_TIME: "22:30:00",
    CONF_GARDEN_MORNING: True,
    CONF_DAYTIME_LEVEL: "medium",
    CONF_DAYTIME_SLOTS: [
        {"earliest": f"{s.earliest:%H:%M:%S}", "latest": f"{s.latest:%H:%M:%S}", "duration": s.max_minutes}
        for s in DEFAULT_DAYTIME_SLOTS
    ],
    CONF_MEDIA_CONTENT_ID: "",
    CONF_MEDIA_CONTENT_TYPE: "music",
    CONF_MEDIA_VOLUME: 25,
    CONF_AUTO_START: False,
    CONF_PRESENCE_ENTITY: "zone.home",
    CONF_DEPARTURE_DELAY: 10,
    CONF_AUTO_STOP: True,
    CONF_RESTORE_ON_STOP: False,
    CONF_DISCREET: True,
    CONF_TEST_SPEED: 30,
    CONF_TEST_PERIOD: "evening",
    CONF_TEST_DRY_RUN: False,
}

STATE_OFF = "off"
STATE_SCHEDULED = "scheduled"
STATE_ACTIVE = "active"
STATE_TEST = "test"
STATES = [STATE_OFF, STATE_SCHEDULED, STATE_ACTIVE, STATE_TEST]

PERIOD_EVENING = "evening"
PERIOD_MORNING = "morning"
PERIOD_DAYTIME = "daytime"
PERIOD_FULL_DAY = "full_day"
PERIODS = [PERIOD_EVENING, PERIOD_MORNING, PERIOD_DAYTIME, PERIOD_FULL_DAY]

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"
SOURCE_PRESENCE = "presence"

EVENT_ACTION = f"{DOMAIN}_action"
EVENT_STATE = f"{DOMAIN}_state_changed"

SERVICE_START = "start"
SERVICE_STOP = "stop"
SERVICE_TEST = "test"
SERVICE_PREVIEW = "preview"

PLATFORMS = ["switch", "sensor", "button", "datetime"]

# Listes d'appareils (dans l'ordre de l'assistant)
DEVICE_KEYS = [CONF_LIGHTS, CONF_COVERS, CONF_SWITCHES, CONF_DAYTIME_DEVICES, CONF_GARDEN_LIGHTS]

# Vigilance météo : niveaux reconnus dans l'état ou les attributs de l'entité choisie
VIGILANCE_LEVELS = {"orange": 3, "red": 4}
