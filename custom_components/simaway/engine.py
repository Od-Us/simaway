"""Moteur d'exécution du simulateur de présence."""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AUTO_START,
    CONF_AUTO_STOP,
    CONF_BEDTIME,
    CONF_CONSTRAINTS,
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
    DEFAULTS,
    DEVICE_KEYS,
    DOMAIN,
    EVENT_ACTION,
    EVENT_STATE,
    PERIOD_EVENING,
    PERIOD_DAYTIME,
    PERIOD_MORNING,
    SOURCE_MANUAL,
    SOURCE_PRESENCE,
    STATE_ACTIVE,
    STATE_OFF,
    STATE_SCHEDULED,
    STATE_TEST,
    VIGILANCE_LEVELS,
)
from .planner import (
    KIND_COVER,
    KIND_GARDEN,
    KIND_LIGHT,
    KIND_MEDIA,
    KIND_SWITCH,
    NO_AREA,
    SERVICE_CLOSE,
    SERVICE_POSITION,
    Action,
    DAYTIME_SLOT_LABELS,
    Constraint,
    DaytimeSlot,
    Device,
    Planner,
    ScheduleConfig,
    desired_states,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
CATCH_UP_LOOKBACK = timedelta(hours=18)


def _parse_time(value: str | time) -> time:
    if isinstance(value, time):
        return value
    return time.fromisoformat(value)


VERBS = {
    "turn_on": "Allumer",
    "turn_off": "Éteindre",
    "open_cover": "Ouvrir",
    "close_cover": "Fermer",
    "set_cover_position": "Baisser à mi-hauteur",
}
ICONS = {"light": "💡", "cover": "🪟", "switch": "🔌", "input_boolean": "🔌", "fan": "🌀", "media_player": "🔊"}
MEDIA_ON_STATES = ("on", "playing", "buffering")

# media_player : fonctionnalités (MediaPlayerEntityFeature)
MP_PAUSE, MP_VOLUME_SET, MP_TURN_ON, MP_TURN_OFF = 1, 4, 128, 256
MP_PLAY_MEDIA, MP_STOP, MP_PLAY = 512, 4096, 16384
MEDIA_TIMEOUT = 15
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def format_day(day: date) -> str:
    return f"{DAYS[day.weekday()]} {day:%d/%m}"


COVER_SET_POSITION = 4  # CoverEntityFeature.SET_POSITION
_ALERT_WORDS = (
    (5, ("violet", "purple", "pourpre", "noir", "black")),
    (4, ("rouge", "red")),
    (3, ("orange",)),
    (2, ("jaune", "yellow")),
    (1, ("vert", "green")),
)
_ALERT_IGNORED_ATTRS = {"friendly_name", "icon", "attribution", "device_class", "unit_of_measurement"}


def alert_level(state: Any) -> int:
    """Niveau de vigilance lu dans une entité (Météo-France, Meteoalarm…).

    1 = vert, 2 = jaune, 3 = orange, 4 = rouge, 5 = au-delà ; 0 = inconnu.
    Le niveau le plus élevé trouvé dans l'état et les attributs est retenu
    (Météo-France détaille la couleur par phénomène dans ses attributs).
    """
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return 0
    if state.domain == "binary_sensor" and state.state == "off":
        return 1
    texts = [state.state] + [
        str(value) for key, value in state.attributes.items()
        if key not in _ALERT_IGNORED_ATTRS and isinstance(value, (str, int))
    ]
    level = 0
    for text in texts:
        text = text.lower()
        for value, words in _ALERT_WORDS:
            if any(word in text for word in words):
                level = max(level, value)
                break
    return level


def area_name(hass: HomeAssistant, entity_id: str) -> str:
    """Nom de la pièce d'une entité (via l'entité ou son appareil)."""
    area_id = None
    if entry := er.async_get(hass).async_get(entity_id):
        area_id = entry.area_id
        if area_id is None and entry.device_id:
            device = dr.async_get(hass).async_get(entry.device_id)
            area_id = device.area_id if device else None
    if area_id and (area := ar.async_get(hass).async_get_area(area_id)):
        return area.name
    return NO_AREA


class SimawayEngine:
    """Pilote la simulation : planification, exécution, test, présence."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.state: str = STATE_OFF
        self.source: str | None = None
        self.scheduled_start: datetime | None = None
        self.started_at: datetime | None = None
        self.test_info: dict[str, Any] | None = None
        self.last_action: Action | None = None

        self._queue: list[Action] = []
        self._garden_ids: set[str] = set()
        self._media_ids: set[str] = set()
        self._dry_run = False
        self._snapshot: dict[str, dict[str, Any]] = {}
        # Appareils marche/arrêt allumés par la simulation en cours. Au départ,
        # on les suppose tous éteints : un appareil n'est jamais « éteint » par
        # le simulateur s'il ne l'a pas allumé lui-même (indispensable pour les
        # commandes à bascule, qui envoient le même signal pour marche et arrêt).
        self._turned_on: set[str] = set()
        self._listeners: list[Callable[[], None]] = []
        self._unsub_next: Callable[[], None] | None = None
        self._unsub_start: Callable[[], None] | None = None
        self._unsub_daily: Callable[[], None] | None = None
        self._unsub_presence: Callable[[], None] | None = None
        self._unsub_test_end: Callable[[], None] | None = None
        self._unsub_vigilance: Callable[[], None] | None = None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        # Graine du tirage au sort, renouvelée après chaque simulation : la
        # même date ne donne pas deux fois les mêmes horaires d'un départ à l'autre.
        self._seed: str = secrets.token_hex(16)
        self.weather_alert: bool = False

    # ------------------------------------------------------------- options
    def opt(self, key: str) -> Any:
        return self.entry.options.get(key, self.entry.data.get(key, DEFAULTS[key]))

    @property
    def entity_ids(self) -> list[str]:
        return list(dict.fromkeys(e for key in DEVICE_KEYS for e in self.opt(key)))

    def area_of(self, entity_id: str) -> str:
        return area_name(self.hass, entity_id)

    def constraint_of(self, entity_id: str) -> Constraint | None:
        raw = self.opt(CONF_CONSTRAINTS).get(entity_id)
        if not raw or raw.get("mode", "none") == "none":
            return None
        return Constraint(
            raw["mode"],
            _parse_time(raw["start"]) if raw.get("start") else None,
            _parse_time(raw["end"]) if raw.get("end") else None,
        )

    def daytime_slots(self) -> tuple[DaytimeSlot, ...]:
        slots = []
        for index, raw in enumerate(self.opt(CONF_DAYTIME_SLOTS)):
            label = DAYTIME_SLOT_LABELS[index] if index < len(DAYTIME_SLOT_LABELS) else ""
            slots.append(
                DaytimeSlot(_parse_time(raw["earliest"]), _parse_time(raw["latest"]), int(raw["duration"]), label)
            )
        return tuple(slots)

    def devices(self) -> list[Device]:
        kinds = (
            (CONF_GARDEN_LIGHTS, KIND_GARDEN),  # prioritaire si un appareil est dans deux listes
            (CONF_DAYTIME_DEVICES, KIND_MEDIA),
            (CONF_LIGHTS, KIND_LIGHT),
            (CONF_COVERS, KIND_COVER),
            (CONF_SWITCHES, KIND_SWITCH),
        )
        seen: set[str] = set()
        devices = []
        for conf, kind in kinds:
            for entity_id in self.opt(conf):
                if entity_id in seen:
                    continue
                seen.add(entity_id)
                devices.append(Device(entity_id, kind, self.area_of(entity_id), self.constraint_of(entity_id)))
        return devices

    def planner(self) -> Planner:
        config = ScheduleConfig(
            wake_time=_parse_time(self.opt(CONF_WAKE_TIME)),
            weekend_wake_time=_parse_time(self.opt(CONF_WEEKEND_WAKE_TIME)),
            dinner_time=_parse_time(self.opt(CONF_DINNER_TIME)),
            bedtime=_parse_time(self.opt(CONF_BEDTIME)),
            weekend_bedtime=_parse_time(self.opt(CONF_WEEKEND_BEDTIME)),
            jitter=int(self.opt(CONF_JITTER)),
            cover_open_offset=int(self.opt(CONF_COVER_OPEN_OFFSET)),
            cover_close_offset=int(self.opt(CONF_COVER_CLOSE_OFFSET)),
            garden_off_time=_parse_time(self.opt(CONF_GARDEN_OFF_TIME)),
            garden_morning=bool(self.opt(CONF_GARDEN_MORNING)),
            daytime_level=self.opt(CONF_DAYTIME_LEVEL),
            daytime_slots=self.daytime_slots(),
            cover_half=bool(self.opt(CONF_COVER_HALF)),
            cover_half_position=int(self.opt(CONF_COVER_HALF_POSITION)),
        )
        planner = Planner(
            self.devices(), dict(self.opt(CONF_ROOMS)), config, seed=f"{self.entry.entry_id}|{self._seed}"
        )
        self._garden_ids = {d.entity_id for d in planner.garden}
        self._media_ids = {d.entity_id for d in planner.devices if d.kind == KIND_MEDIA}
        return planner

    def plan_day(self, day: date, planner: Planner | None = None) -> list[Action]:
        planner = planner or self.planner()
        sunrise = get_astral_event_date(self.hass, "sunrise", day)
        sunset = get_astral_event_date(self.hass, "sunset", day)
        tz = dt_util.get_default_time_zone()
        return planner.plan_day(
            day,
            dt_util.as_local(sunrise) if sunrise else None,
            dt_util.as_local(sunset) if sunset else None,
            tz,
        )

    def plan_window(self, start: datetime, end: datetime) -> list[Action]:
        """Toutes les actions prévues entre ``start`` et ``end``."""
        planner = self.planner()
        actions: list[Action] = []
        day = dt_util.as_local(start).date() - timedelta(days=1)
        while day <= dt_util.as_local(end).date():
            actions += [a for a in self.plan_day(day, planner) if start <= a.when < end]
            day += timedelta(days=1)
        return sorted(actions)

    # ----------------------------------------------------------- listeners
    @callback
    def add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        @callback
        def remove() -> None:
            self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    @property
    def next_action(self) -> Action | None:
        return self._queue[0] if self._queue else None

    def upcoming(self, limit: int = 10) -> list[Action]:
        return self._queue[:limit]

    def simulated_time(self) -> datetime | None:
        """En mode test, heure « virtuelle » correspondant à maintenant."""
        if not self.test_info:
            return None
        elapsed = dt_util.utcnow() - self.test_info["real_start"]
        return self.test_info["sim_start"] + elapsed * self.test_info["speed"]

    # ----------------------------------------------------------- lifecycle
    async def async_setup(self) -> None:
        self._unsub_presence = None
        if self.opt(CONF_AUTO_START) or self.opt(CONF_AUTO_STOP):
            self._unsub_presence = async_track_state_change_event(
                self.hass, [self.opt(CONF_PRESENCE_ENTITY)], self._on_presence_change
            )
        stored = await self._store.async_load() or {}
        self._snapshot = stored.get("snapshot") or {}
        self._turned_on = set(stored.get("turned_on") or [])
        if stored.get("seed"):
            self._seed = stored["seed"]
        else:
            await self._async_save()
        if vigilance := self.opt(CONF_VIGILANCE_ENTITY):
            self.weather_alert = self._alert_active(self.hass.states.get(vigilance))
            self._unsub_vigilance = async_track_state_change_event(
                self.hass, [vigilance], self._on_vigilance_change
            )
        state = stored.get("state")
        if state == STATE_ACTIVE:
            _LOGGER.info("Reprise de la simulation de présence après redémarrage")
            await self._async_begin(stored.get("source") or SOURCE_MANUAL, resume=True)
            if started := stored.get("started_at"):
                self.started_at = dt_util.parse_datetime(started)
        elif state == STATE_SCHEDULED and (start := stored.get("scheduled_start")):
            await self.async_start(dt_util.parse_datetime(start), stored.get("source") or SOURCE_MANUAL)

    async def async_unload(self) -> None:
        self._cancel_timers()
        for name in ("_unsub_presence", "_unsub_vigilance"):
            if unsub := getattr(self, name):
                unsub()
                setattr(self, name, None)
        if self.state == STATE_TEST:
            await self._async_restore()

    def _cancel_timers(self) -> None:
        for name in ("_unsub_next", "_unsub_start", "_unsub_daily", "_unsub_test_end"):
            if unsub := getattr(self, name):
                unsub()
                setattr(self, name, None)
        self._queue = []

    async def _async_save(self) -> None:
        await self._store.async_save(
            {
                "state": self.state if self.state != STATE_TEST else STATE_OFF,
                "source": self.source,
                "scheduled_start": self.scheduled_start.isoformat() if self.scheduled_start else None,
                "started_at": self.started_at.isoformat() if self.started_at else None,
                "snapshot": self._snapshot if self.state == STATE_ACTIVE else {},
                "turned_on": sorted(self._turned_on) if self.state == STATE_ACTIVE else [],
                "seed": self._seed,
            }
        )

    @property
    def discreet(self) -> bool:
        """Mode discret : ni journal ni événements (enregistrés dans l'historique) hors test."""
        return bool(self.opt(CONF_DISCREET)) and self.state != STATE_TEST

    def _set_state(self, state: str) -> None:
        self.state = state
        if not self.opt(CONF_DISCREET):
            self.hass.bus.async_fire(EVENT_STATE, {"state": state, "source": self.source})

    # ------------------------------------------------------- start / stop
    async def async_start(self, start_at: datetime | None = None, source: str = SOURCE_MANUAL) -> None:
        """Démarre la simulation maintenant, ou la programme pour ``start_at``."""
        if not self.entity_ids:
            raise HomeAssistantError("Aucun appareil sélectionné pour la simulation")
        if self.state == STATE_TEST:
            await self.async_stop(restore=True)
        if self.state == STATE_ACTIVE:
            return
        now = dt_util.utcnow()
        if start_at is not None and start_at > now + timedelta(seconds=5):
            self._cancel_timers()
            self.scheduled_start = start_at
            self.source = source
            self._set_state(STATE_SCHEDULED)
            self._unsub_start = async_track_point_in_time(self.hass, self._on_scheduled_start, start_at)
            _LOGGER.info("Simulation de présence programmée pour %s", start_at)
            await self._async_save()
            self._notify()
            return
        await self._async_begin(source)

    async def _on_scheduled_start(self, _now: datetime) -> None:
        self._unsub_start = None
        await self._async_begin(self.source or SOURCE_MANUAL)

    async def _async_begin(self, source: str, resume: bool = False) -> None:
        self._cancel_timers()
        now = dt_util.utcnow()
        if not resume:
            self._snapshot = self._take_snapshot()
            self._turned_on = set()
        self.source = source
        self.scheduled_start = None
        self.started_at = now
        self.test_info = None
        self._dry_run = False
        self._set_state(STATE_ACTIVE)
        self._reschedule(catch_up=True)
        # Chaque nuit, on (re)génère le planning des prochaines 48 heures.
        self._unsub_daily = async_track_time_change(
            self.hass, self._on_daily_tick, hour=3, minute=30, second=0
        )
        _LOGGER.info("Simulation de présence démarrée (%s)", source)
        await self._async_save()
        self._notify()

    @callback
    def _on_daily_tick(self, _now: datetime) -> None:
        self._reschedule(catch_up=False)
        self._notify()

    @callback
    def _reschedule(self, catch_up: bool) -> None:
        now = dt_util.utcnow()
        queue = self.plan_window(now, now + timedelta(hours=48))
        if catch_up:
            # Démarrage en cours de journée : on met la maison dans l'état
            # « attendu » à cet instant, de façon étalée sur quelques minutes.
            past = self.plan_window(now - CATCH_UP_LOOKBACK, now)
            for action in desired_states(past, now, CATCH_UP_LOOKBACK).values():
                if action.domain != "cover":
                    # Marche/arrêt : supposés éteints au départ. On ne rattrape que
                    # les allumages, sans se fier à l'état affiché (souvent supposé
                    # pour les commandes à bascule) ; jamais d'arrêt de rattrapage.
                    if not action.is_on or action.entity_id in self._turned_on:
                        continue
                    delay = timedelta(seconds=random.uniform(5, 180))
                    queue.append(replace(action, when=now + delay, reason=f"{action.reason} (rattrapage)"))
                    continue
                if self.weather_alert:
                    action = replace(action, service=SERVICE_CLOSE, position=None, reason="vigilance météo")
                if not self._already_in_state(action):
                    delay = timedelta(seconds=random.uniform(5, 180))
                    queue.append(replace(action, when=now + delay, reason=f"{action.reason} (rattrapage)"))
        self._queue = sorted(queue)
        self._arm()

    def _already_in_state(self, action: Action) -> bool:
        state = self.hass.states.get(action.entity_id)
        if state is None:
            return True
        if action.domain == "cover":
            if action.service == SERVICE_POSITION:
                current = state.attributes.get("current_position")
                return current is not None and abs(int(current) - int(action.position or 0)) <= 5
            return state.state == ("open" if action.is_on else "closed")
        if action.domain == "media_player":
            return (state.state in MEDIA_ON_STATES) == action.is_on
        return state.state == ("on" if action.is_on else "off")

    async def async_stop(self, restore: bool | None = None) -> None:
        """Arrête la simulation (ou le test) et annule toute programmation."""
        previous = self.state
        self._cancel_timers()
        if restore is None:
            restore = previous == STATE_TEST or bool(self.opt(CONF_RESTORE_ON_STOP))
        if restore and previous in (STATE_ACTIVE, STATE_TEST) and not self._dry_run:
            await self._async_restore()
        self._snapshot = {}
        self._turned_on = set()
        self.scheduled_start = None
        self.started_at = None
        self.test_info = None
        self.source = None
        self._dry_run = False
        if previous == STATE_ACTIVE:
            self._seed = secrets.token_hex(16)  # nouveau tirage pour le prochain départ
        self._set_state(STATE_OFF)
        if previous != STATE_OFF:
            _LOGGER.info("Simulation de présence arrêtée")
        await self._async_save()
        self._notify()

    # --------------------------------------------------------------- test
    async def async_test(
        self,
        period: str | None = None,
        speed: float | None = None,
        dry_run: bool | None = None,
    ) -> None:
        """Rejoue le planning du jour en accéléré, puis éteint ce qu'il a allumé."""
        if self.state in (STATE_ACTIVE, STATE_SCHEDULED):
            raise HomeAssistantError("Arrêtez la simulation avant de lancer un test")
        if not self.entity_ids:
            raise HomeAssistantError("Aucun appareil sélectionné pour la simulation")
        period = period or self.opt(CONF_TEST_PERIOD)
        speed = float(speed or self.opt(CONF_TEST_SPEED))
        dry_run = self.opt(CONF_TEST_DRY_RUN) if dry_run is None else dry_run
        if self.state == STATE_TEST:
            await self.async_stop(restore=True)

        today = dt_util.now().date()
        actions = self.plan_day(today)
        noon = datetime.combine(today, time(12), tzinfo=dt_util.get_default_time_zone())
        if period == PERIOD_EVENING:
            actions = [a for a in actions if a.when >= noon]
        elif period == PERIOD_MORNING:
            actions = [a for a in actions if a.when < noon]
        elif period == PERIOD_DAYTIME:
            tz = dt_util.get_default_time_zone()
            # Fenêtre couvrant les créneaux d'activité configurés.
            slots = [s for s in self.daytime_slots() if s.max_minutes > 0] or list(self.daytime_slots())
            begin = datetime.combine(today, min(s.earliest for s in slots), tzinfo=tz) - timedelta(minutes=30)
            end = max(
                datetime.combine(today, s.latest, tzinfo=tz) + timedelta(minutes=s.max_minutes) for s in slots
            ) + timedelta(minutes=30)
            actions = [a for a in actions if begin <= a.when < end]
        if not actions:
            raise HomeAssistantError("Aucune action à simuler pour cette période")

        self._cancel_timers()
        self._snapshot = self._take_snapshot()
        self._turned_on = set()
        now = dt_util.utcnow()
        sim_start = actions[0].when - timedelta(minutes=2)
        real_start = now + timedelta(seconds=2)
        self._queue = [replace(a, when=real_start + (a.when - sim_start) / speed) for a in actions]
        self._dry_run = bool(dry_run)
        self.test_info = {
            "period": period,
            "speed": speed,
            "dry_run": self._dry_run,
            "sim_start": sim_start,
            "sim_end": actions[-1].when,
            "real_start": real_start,
            "real_end": self._queue[-1].when,
            "original": {id(q): a for q, a in zip(self._queue, actions)},
        }
        self.source = SOURCE_MANUAL
        self.started_at = now
        self._set_state(STATE_TEST)
        duration = (self._queue[-1].when - now).total_seconds() / 60
        await self._async_notify_user(
            "Test du simulateur de présence",
            f"Le planning **{period}** du jour ({len(actions)} actions, "
            f"{dt_util.as_local(sim_start):%H:%M} → {dt_util.as_local(actions[-1].when):%H:%M}) "
            f"est rejoué en accéléré ×{speed:g}, soit environ {duration:.0f} min."
            + ("\n\nMode *dry-run* : aucun appareil ne sera piloté, suivez le journal." if dry_run else "")
            + "\n\nAu départ, les appareils marche/arrêt sont supposés éteints ; à la fin du test, "
            "ceux qu'il a allumés sont éteints et les volets reprennent leur position.",
        )
        self._arm()
        self._notify()

    @callback
    def _finish_test(self, _now: datetime) -> None:
        self._unsub_test_end = None
        self.hass.async_create_task(self.async_stop(restore=True))

    # ------------------------------------------------------------ execution
    @callback
    def _arm(self) -> None:
        if self._unsub_next:
            self._unsub_next()
            self._unsub_next = None
        if self._queue:
            self._unsub_next = async_track_point_in_time(self.hass, self._on_timer, self._queue[0].when)
        elif self.state == STATE_TEST and not self._unsub_test_end:
            # Laisse quelques secondes pour observer le résultat final.
            self._unsub_test_end = async_call_later(self.hass, 15, self._finish_test)

    async def _on_timer(self, _now: datetime) -> None:
        self._unsub_next = None
        limit = dt_util.utcnow() + timedelta(seconds=1)
        while self._queue and self._queue[0].when <= limit:
            await self._async_execute(self._queue.pop(0))
        self._arm()
        self._notify()

    async def _async_execute(self, action: Action) -> None:
        self.last_action = action
        state = self.hass.states.get(action.entity_id)
        label = state.name if state else action.entity_id
        verb = {
            "turn_on": "allumé",
            "turn_off": "éteint",
            "open_cover": "ouvert",
            "close_cover": "fermé",
            "set_cover_position": f"mis à {action.position} %",
        }[action.service]
        skip_reason = None
        if action.domain == "cover" and self.weather_alert and action.service != SERVICE_CLOSE:
            skip_reason = "vigilance météo : le volet reste fermé"
        elif action.service == SERVICE_POSITION and state is not None and not (
            int(state.attributes.get("supported_features", 0)) & COVER_SET_POSITION
        ):
            skip_reason = "volet sans réglage de position"
        elif action.domain != "cover":
            if action.is_on and action.entity_id in self._turned_on:
                skip_reason = "déjà allumé par la simulation"
            elif not action.is_on and action.entity_id not in self._turned_on:
                skip_reason = "pas allumé par la simulation : aucune commande d'arrêt"
        if self.state == STATE_TEST and self.test_info:
            original = self.test_info["original"].get(id(action), action)
            when = f"[test {dt_util.as_local(original.when):%H:%M}] "
        else:
            when = ""
        message = f"{when}{verb} ({action.area or 'sans pièce'} · {action.reason})"
        if skip_reason:
            message = f"{when}ignoré : {skip_reason} ({action.area or 'sans pièce'} · {action.reason})"
        if not self.discreet:
            self.hass.bus.async_fire(
                EVENT_ACTION, {**action.as_dict(), "test": self.state == STATE_TEST, "skipped": skip_reason}
            )
        if "logbook" in self.hass.config.components and not self.discreet:
            await self.hass.services.async_call(
                "logbook",
                "log",
                {"name": f"Simulateur · {label}", "message": message, "entity_id": action.entity_id, "domain": DOMAIN},
            )
        if skip_reason:
            _LOGGER.debug("%s : %s", action.entity_id, skip_reason)
            return
        if self._dry_run:
            self._track(action)
            return
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            _LOGGER.debug("%s indisponible, action ignorée", action.entity_id)
            return
        try:
            if action.domain == "media_player":
                await self._async_media(action.entity_id, action.is_on)
            elif action.service == SERVICE_POSITION:
                await self.hass.services.async_call(
                    "cover", SERVICE_POSITION,
                    {ATTR_ENTITY_ID: action.entity_id, "position": action.position}, blocking=False,
                )
            else:
                await self.hass.services.async_call(
                    action.domain, action.service, {ATTR_ENTITY_ID: action.entity_id}, blocking=False
                )
        except Exception:  # noqa: BLE001 - une erreur d'appareil ne doit pas stopper la simulation
            _LOGGER.exception("Échec de l'action %s sur %s", action.service, action.entity_id)
            if action.is_on:
                return  # allumage probablement non effectué : rien à éteindre plus tard
        self._track(action)

    def _track(self, action: Action) -> None:
        """Mémorise les appareils marche/arrêt allumés par la simulation."""
        if action.domain == "cover":
            return
        if action.is_on:
            self._turned_on.add(action.entity_id)
        else:
            self._turned_on.discard(action.entity_id)

    async def _async_media(self, entity_id: str, turn_on: bool, volume: float | None = None) -> None:
        """Pilote un lecteur (enceinte, TV...) selon ce qu'il sait faire.

        Allumage : allume, règle le volume, puis lance le média configuré
        (ex. flux d'une radio) — à défaut, reprend la lecture.
        Extinction : arrête la lecture puis éteint si possible.
        """
        state = self.hass.states.get(entity_id)
        features = int(state.attributes.get("supported_features", 0)) if state else 0
        target = {ATTR_ENTITY_ID: entity_id}

        async def call(service: str, **data: Any) -> None:
            try:
                async with asyncio.timeout(MEDIA_TIMEOUT):
                    await self.hass.services.async_call("media_player", service, {**target, **data}, blocking=True)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("%s : media_player.%s a échoué (%s)", entity_id, service, err)

        if not turn_on:
            if features & MP_STOP:
                await call("media_stop")
            elif features & MP_PAUSE:
                await call("media_pause")
            if features & MP_TURN_OFF:
                await call("turn_off")
            return
        if features & MP_TURN_ON and state and state.state == "off":
            await call("turn_on")
        if volume is None:
            volume = int(self.opt(CONF_MEDIA_VOLUME)) / 100
        if features & MP_VOLUME_SET:
            await call("volume_set", volume_level=volume)
        content = (self.opt(CONF_MEDIA_CONTENT_ID) or "").strip()
        if content and features & MP_PLAY_MEDIA:
            await call(
                "play_media",
                media_content_id=content,
                media_content_type=self.opt(CONF_MEDIA_CONTENT_TYPE) or "music",
            )
        elif features & MP_PLAY:
            await call("media_play")
        elif not features & MP_TURN_ON:
            _LOGGER.info("%s ne sait ni lire un média ni s'allumer : configurez un flux à lire", entity_id)

    # ------------------------------------------------------ snapshot/restore
    def _take_snapshot(self) -> dict[str, dict[str, Any]]:
        snapshot = {}
        for entity_id in self.entity_ids:
            if (state := self.hass.states.get(entity_id)) is None:
                continue
            snapshot[entity_id] = {
                "state": state.state,
                "position": state.attributes.get("current_position"),
                "volume": state.attributes.get("volume_level"),
            }
        return snapshot

    async def _async_restore(self) -> None:
        # Marche/arrêt : supposés éteints au départ, on éteint uniquement ce que
        # la simulation a allumé (une seule commande, même pour une bascule).
        for entity_id in sorted(self._turned_on):
            domain = entity_id.split(".", 1)[0]
            current = self.hass.states.get(entity_id)
            if current is None or current.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                _LOGGER.warning("%s indisponible : impossible de l'éteindre", entity_id)
                continue
            try:
                if domain == "media_player":
                    await self._async_media(entity_id, False)
                else:
                    await self.hass.services.async_call(
                        domain, "turn_off", {ATTR_ENTITY_ID: entity_id}, blocking=False
                    )
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Impossible d'éteindre %s", entity_id)
        self._turned_on = set()
        for entity_id, saved in self._snapshot.items():
            domain = entity_id.split(".", 1)[0]
            current = self.hass.states.get(entity_id)
            if current is None or saved["state"] in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            data: dict[str, Any] = {ATTR_ENTITY_ID: entity_id}
            if domain == "media_player":
                if saved.get("volume") is not None and current.attributes.get("volume_level") != saved["volume"]:
                    try:
                        await self.hass.services.async_call(
                            "media_player", "volume_set", {**data, "volume_level": saved["volume"]}, blocking=False
                        )
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Impossible de restaurer le volume de %s", entity_id)
                continue
            if domain == "cover" and self.weather_alert:
                _LOGGER.info("Vigilance météo en cours : %s reste fermé", entity_id)
                continue
            if domain == "cover":
                if saved.get("position") is not None and current.attributes.get("current_position") is not None:
                    if current.attributes["current_position"] == saved["position"]:
                        continue
                    service, data["position"] = "set_cover_position", saved["position"]
                elif current.state == saved["state"]:
                    continue
                elif saved["state"] in ("open", "opening"):
                    service = "open_cover"
                elif saved["state"] in ("closed", "closing"):
                    service = "close_cover"
                else:
                    continue
            else:
                continue  # marche/arrêt : déjà traités ci-dessus
            try:
                await self.hass.services.async_call(domain, service, data, blocking=False)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Impossible de restaurer %s", entity_id)

    # ------------------------------------------------------------ vigilance
    def _alert_active(self, state: Any) -> bool:
        threshold = VIGILANCE_LEVELS.get(self.opt(CONF_VIGILANCE_LEVEL), 3)
        return alert_level(state) >= threshold

    @callback
    def _on_vigilance_change(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        if new_state is None or new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return  # source indisponible : on garde la dernière situation connue
        active = self._alert_active(new_state)
        if active == self.weather_alert:
            return
        self.weather_alert = active
        if self.state in (STATE_ACTIVE, STATE_TEST):
            now = dt_util.utcnow()
            covers = [e for e in self.opt(CONF_COVERS)]
            if active:
                # Fermeture complète de tous les volets, étalée sur une minute.
                for entity_id in covers:
                    self._queue.append(
                        Action(now + timedelta(seconds=random.uniform(1, 60)), entity_id, SERVICE_CLOSE,
                               self.area_of(entity_id), "vigilance météo")
                    )
            elif self.state == STATE_ACTIVE:
                # Fin d'alerte : les volets reprennent la position prévue par le planning.
                past = [a for a in self.plan_window(now - CATCH_UP_LOOKBACK, now) if a.domain == "cover"]
                for action in desired_states(past, now, CATCH_UP_LOOKBACK).values():
                    if not self._already_in_state(action):
                        when = now + timedelta(seconds=random.uniform(5, 120))
                        self._queue.append(replace(action, when=when, reason=f"{action.reason} (fin de vigilance)"))
            self._queue.sort()
            self._arm()
            persistent_notification.async_create(
                self.hass,
                "Vigilance météo : tous les volets sont fermés et le resteront jusqu'à la fin de l'alerte."
                if active else "Fin de la vigilance météo : les volets reprennent le planning de la simulation.",
                "Simulateur de présence",
                f"{DOMAIN}_vigilance",
            )
        self._notify()

    # ------------------------------------------------------------- presence
    @staticmethod
    def _is_away(value: str) -> bool | None:
        if value in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
            return None
        try:
            return float(value) == 0  # zone.home : nombre de personnes présentes
        except ValueError:
            return value not in ("home", "on", "true")

    @callback
    def _on_presence_change(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is None or (away := self._is_away(new.state)) is None:
            return
        old = event.data["old_state"]
        if old is not None and self._is_away(old.state) == away:
            return
        if away and self.opt(CONF_AUTO_START) and self.state == STATE_OFF:
            start_at = dt_util.utcnow() + timedelta(minutes=int(self.opt(CONF_DEPARTURE_DELAY)))
            self.hass.async_create_task(self.async_start(start_at, SOURCE_PRESENCE))
        elif not away and self.state in (STATE_ACTIVE, STATE_SCHEDULED):
            # Retour à la maison : on annule toujours un départ automatique en
            # attente ; on arrête la simulation si l'option est active.
            if self.opt(CONF_AUTO_STOP) or (self.state == STATE_SCHEDULED and self.source == SOURCE_PRESENCE):
                self.hass.async_create_task(self.async_stop())

    # -------------------------------------------------------------- preview
    def preview(self, hours: int = 24, start: datetime | None = None) -> list[Action]:
        start = start or dt_util.utcnow()
        return self.plan_window(start, start + timedelta(hours=hours))

    def entity_name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.name if state else entity_id

    def display_time(self, action: Action) -> datetime:
        """Heure « affichée » : en test, l'heure simulée d'origine."""
        if self.state == STATE_TEST and self.test_info:
            action = self.test_info["original"].get(id(action), action)
        return dt_util.as_local(action.when)

    def describe(self, action: Action, with_time: bool = True) -> str:
        """Ex. « HH:MM · Allumer Lumière cuisine (Cuisine, dîner) »."""
        text = (
            f"{VERBS[action.service]} {self.entity_name(action.entity_id)} "
            f"({action.area or 'sans pièce'}, {action.reason})"
        )
        if not with_time:
            return text
        prefix = "simulé " if self.state == STATE_TEST else ""
        return f"{prefix}{self.display_time(action):%H:%M} · {text}"

    def action_info(self, action: Action) -> dict[str, Any]:
        local = dt_util.as_local(action.when)
        return {
            **action.as_dict(),
            "name": self.entity_name(action.entity_id),
            "day": format_day(local.date()),
            "time": f"{local:%H:%M}",
            "icon": "🌳" if action.entity_id in self._garden_ids
            else "📺" if action.entity_id in self._media_ids and action.domain != "media_player"
            else ICONS.get(action.domain, "•"),
            "verb": VERBS[action.service],
            "description": self.describe(action, with_time=False),
        }

    def format_preview(self, actions: list[Action]) -> str:
        lines: list[str] = []
        current_day = None
        for action in actions:
            info = self.action_info(action)
            if info["day"] != current_day:
                current_day = info["day"]
                lines.append(f"\n**{current_day.capitalize()}**")
            lines.append(
                f"- `{info['time']}` {info['icon']} **{action.area or 'Sans pièce'}** · "
                f"{info['verb']} {info['name']} _({action.reason})_"
            )
        return "\n".join(lines) if lines else "Aucune action prévue."

    async def _async_notify_user(self, title: str, message: str) -> None:
        persistent_notification.async_create(self.hass, message, title, f"{DOMAIN}_{self.entry.entry_id}")
