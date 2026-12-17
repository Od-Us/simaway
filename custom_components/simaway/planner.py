"""Générateur de planning pour le simulateur de présence.

Ce module est volontairement indépendant de Home Assistant : il ne manipule que
des dates, des appareils et des pièces. Il est donc testable unitairement et
déterministe : pour une même journée et une même graine, il produit exactement
le même planning (ce qui permet un « aperçu » fidèle de ce qui sera exécuté).

Principe :
  1. On simule le parcours d'occupants dans la maison sous forme de *sessions*
     (une pièce occupée entre deux instants) : réveil, salle de bain, petit
     déjeuner, retour le soir, préparation du dîner, soirée au salon, coucher...
  2. Chaque horaire de référence (réveil, dîner, coucher) reçoit un aléa, et
     les volets suivent le lever / coucher du soleil.
  3. Les sessions sont converties en actions sur les appareils de la pièce :
     les lumières ne s'allument que s'il fait sombre, les prises suivent la
     présence dans la pièce, les volets bougent pièce par pièce.
"""

from __future__ import annotations

import random
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

KIND_LIGHT = "light"
KIND_COVER = "cover"
KIND_SWITCH = "switch"

ROLE_LIVING = "living"
ROLE_KITCHEN = "kitchen"
ROLE_BEDROOM = "bedroom"
ROLE_BATHROOM = "bathroom"
ROLE_OTHER = "other"
ROLES = [ROLE_LIVING, ROLE_KITCHEN, ROLE_BEDROOM, ROLE_BATHROOM, ROLE_OTHER]

SERVICE_ON = "turn_on"
SERVICE_OFF = "turn_off"
SERVICE_OPEN = "open_cover"
SERVICE_CLOSE = "close_cover"
ON_SERVICES = {SERVICE_ON, SERVICE_OPEN}

NO_AREA = ""

_ROLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    # L'ordre compte : « salle de bain » doit être testé avant « salle à manger ».
    ROLE_BATHROOM: (
        "salle de bain", "salle d'eau", "sdb", "bain", "douche", "wc",
        "toilette", "bathroom", "toilet", "shower", "restroom",
    ),
    ROLE_KITCHEN: ("cuisine", "kitchen", "kitchenette"),
    ROLE_BEDROOM: ("chambre", "bedroom", "suite", "parental", "dortoir"),
    ROLE_LIVING: (
        "salon", "sejour", "living", "salle a manger", "piece de vie",
        "lounge", "dining", "family", "tv", "tele",
    ),
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c)).replace("’", "'")


def guess_role(area_name: str) -> str:
    """Devine le rôle d'une pièce à partir de son nom (FR / EN)."""
    if not area_name:
        return ROLE_LIVING
    name = _normalize(area_name)
    for role, keywords in _ROLE_KEYWORDS.items():
        if any(k in name for k in keywords):
            return role
    return ROLE_OTHER


@dataclass(frozen=True)
class Device:
    """Un appareil piloté par le simulateur."""

    entity_id: str
    kind: str  # light / cover / switch
    area: str = NO_AREA  # nom de la pièce


@dataclass
class ScheduleConfig:
    """Paramètres des habitudes simulées."""

    wake_time: time = time(7, 0)
    weekend_wake_time: time = time(8, 30)
    dinner_time: time = time(19, 30)
    bedtime: time = time(23, 0)
    weekend_bedtime: time = time(23, 45)
    jitter: int = 20  # aléa maximal (minutes, +/-) sur les horaires de référence
    cover_open_offset: int = 15  # minutes après le lever du soleil (au plus tôt)
    cover_close_offset: int = 15  # minutes après le coucher du soleil
    darkness_margin: int = 20  # les lumières sont utiles jusqu'à lever+marge / dès coucher-marge
    night_visit_probability: float = 0.3  # passage nocturne (salle de bain)


@dataclass(frozen=True, order=True)
class Action:
    """Une action planifiée sur un appareil."""

    when: datetime
    entity_id: str = field(compare=False)
    service: str = field(compare=False)
    area: str = field(compare=False, default=NO_AREA)
    reason: str = field(compare=False, default="")

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def is_on(self) -> bool:
        return self.service in ON_SERVICES

    def as_dict(self) -> dict:
        data = asdict(self)
        data["when"] = self.when.isoformat()
        return data


@dataclass
class Session:
    """Occupation simulée d'une pièce."""

    area: str
    start: datetime
    end: datetime
    reason: str


class Planner:
    """Construit le planning d'une journée."""

    def __init__(
        self,
        devices: list[Device],
        roles: dict[str, str] | None = None,
        config: ScheduleConfig | None = None,
        seed: str = "simaway",
    ) -> None:
        self.devices = list(devices)
        self.config = config or ScheduleConfig()
        self.seed = seed
        roles = roles or {}
        self.areas: dict[str, list[Device]] = {}
        for dev in self.devices:
            self.areas.setdefault(dev.area, []).append(dev)
        self.roles: dict[str, str] = {
            area: roles.get(area) or guess_role(area) for area in self.areas
        }

    # ------------------------------------------------------------------ utils
    def _areas_with_role(self, role: str) -> list[str]:
        return sorted(a for a, r in self.roles.items() if r == role)

    def _pick(self, rng: random.Random, *roles: str) -> str | None:
        """Choisit une pièce du premier rôle disponible dans la liste."""
        for role in roles:
            if candidates := self._areas_with_role(role):
                return rng.choice(candidates)
        return None

    @staticmethod
    def _at(day: date, t: time, tz: tzinfo) -> datetime:
        return datetime.combine(day, t, tzinfo=tz)

    @staticmethod
    def _minutes(rng: random.Random, low: float, high: float) -> timedelta:
        return timedelta(minutes=rng.uniform(low, high))

    # --------------------------------------------------------------- planning
    def plan_day(
        self,
        day: date,
        sunrise: datetime | None,
        sunset: datetime | None,
        tz: tzinfo,
    ) -> list[Action]:
        """Planning de la journée ``day`` (du réveil jusqu'à la fin de la nuit)."""
        cfg = self.config
        rng = random.Random(f"{self.seed}|{day.isoformat()}")
        jit = cfg.jitter

        def jitter(scale: float = 1.0) -> timedelta:
            return self._minutes(rng, -jit * scale, jit * scale)

        sunrise = sunrise or self._at(day, time(7, 30), tz)
        sunset = sunset or self._at(day, time(19, 0), tz)
        weekend_morning = day.weekday() >= 5  # samedi, dimanche
        weekend_night = day.weekday() in (4, 5)  # vendredi, samedi soir

        sessions: list[Session] = []

        def add(area: str | None, start: datetime, end: datetime, reason: str) -> None:
            if area is not None and end > start:
                sessions.append(Session(area, start, end, reason))

        # ---------------------------------------------------------- matin
        wake = self._at(day, cfg.weekend_wake_time if weekend_morning else cfg.wake_time, tz)
        wake += jitter()
        bedrooms = self._areas_with_role(ROLE_BEDROOM)
        rng.shuffle(bedrooms)
        for i, bedroom in enumerate(bedrooms):
            start = wake + (self._minutes(rng, 0, 15) if i else timedelta())
            add(bedroom, start, start + self._minutes(rng, 4, 10), "réveil")

        t = wake + self._minutes(rng, 3, 8)
        bathroom = self._pick(rng, ROLE_BATHROOM)
        if bathroom is not None:
            end = t + self._minutes(rng, 8, 18)
            add(bathroom, t, end, "toilette")
            t = end - self._minutes(rng, 0, 2)
        kitchen = self._pick(rng, ROLE_KITCHEN, ROLE_LIVING)
        breakfast_end = t + self._minutes(rng, 15, 30)
        add(kitchen, t, breakfast_end, "petit-déjeuner")
        if rng.random() < 0.5:
            living = self._pick(rng, ROLE_LIVING)
            start = breakfast_end - self._minutes(rng, 5, 10)
            add(living, start, start + self._minutes(rng, 10, 20), "matinée")

        open_at = max(
            wake + self._minutes(rng, 10, 30),
            sunrise + timedelta(minutes=cfg.cover_open_offset),
        ) + jitter(0.25)

        # --------------------------------------------------------- soirée
        bed_t = cfg.weekend_bedtime if weekend_night else cfg.bedtime
        bed = self._at(day + timedelta(days=1) if bed_t < time(12) else day, bed_t, tz)
        bed += jitter()
        dinner = self._at(day, cfg.dinner_time, tz) + jitter()
        home_from = dinner - self._minutes(rng, 60, 120)

        living = self._pick(rng, ROLE_LIVING, ROLE_KITCHEN, ROLE_OTHER, ROLE_BEDROOM, ROLE_BATHROOM)
        kitchen = self._pick(rng, ROLE_KITCHEN, ROLE_LIVING)
        cooking = dinner - self._minutes(rng, 20, 40)
        dinner_end = dinner + self._minutes(rng, 30, 50)
        add(living, home_from, cooking + self._minutes(rng, 0, 5), "retour à la maison")
        add(kitchen, cooking, dinner_end, "dîner")
        add(living, dinner_end - self._minutes(rng, 0, 3), bed - self._minutes(rng, 5, 15), "soirée")

        # Courts passages dans les autres pièces pendant la soirée.
        visit_rooms = self._areas_with_role(ROLE_BATHROOM) + self._areas_with_role(ROLE_OTHER)
        if visit_rooms:
            span = (bed - home_from).total_seconds() / 60
            for _ in range(rng.randint(1, 3)):
                start = home_from + timedelta(minutes=rng.uniform(15, max(16, span - 40)))
                add(rng.choice(visit_rooms), start, start + self._minutes(rng, 3, 12), "passage")

        # Coucher : salle de bain puis chambre(s).
        bathroom = self._pick(rng, ROLE_BATHROOM)
        if bathroom is not None:
            start = bed - self._minutes(rng, 15, 25)
            add(bathroom, start, start + self._minutes(rng, 8, 15), "avant le coucher")
        for i, bedroom in enumerate(bedrooms):
            if i == 0:
                add(bedroom, bed - self._minutes(rng, 10, 20), bed + self._minutes(rng, 10, 35), "coucher")
            else:  # autres chambres (enfants, amis...) un peu plus tôt
                start = bed - self._minutes(rng, 20, 75)
                add(bedroom, start, start + self._minutes(rng, 15, 30), "coucher")

        # Passage nocturne éventuel.
        if bathroom is not None and rng.random() < cfg.night_visit_probability:
            start = bed + self._minutes(rng, 120, 240)
            add(bathroom, start, start + self._minutes(rng, 2, 5), "nuit")

        close_at = sunset + timedelta(minutes=cfg.cover_close_offset) + jitter(0.25)
        close_at = min(close_at, bed - self._minutes(rng, 10, 20))

        # ------------------------------------------------------ conversion
        actions: list[Action] = []
        dawn_end = sunrise + timedelta(minutes=cfg.darkness_margin)
        dusk_start = sunset - timedelta(minutes=cfg.darkness_margin)
        for area, merged in self._merge(sessions).items():
            actions += self._session_actions(rng, area, merged, dawn_end, dusk_start)
        actions += self._cover_actions(rng, open_at, SERVICE_OPEN, "ouverture des volets", morning=True)
        actions += self._cover_actions(rng, close_at, SERVICE_CLOSE, "fermeture des volets", morning=False)
        return sorted(actions)

    @staticmethod
    def _merge(sessions: list[Session]) -> dict[str, list[Session]]:
        """Fusionne les sessions d'une même pièce qui se chevauchent."""
        by_area: dict[str, list[Session]] = {}
        for session in sorted(sessions, key=lambda s: s.start):
            merged = by_area.setdefault(session.area, [])
            if merged and session.start <= merged[-1].end + timedelta(minutes=2):
                last = merged[-1]
                if session.end > last.end:
                    last.end = session.end
                    last.reason = session.reason
            else:
                merged.append(Session(session.area, session.start, session.end, session.reason))
        return by_area

    def _session_actions(
        self,
        rng: random.Random,
        area: str,
        sessions: list[Session],
        dawn_end: datetime,
        dusk_start: datetime,
    ) -> list[Action]:
        devices = self.areas.get(area, [])
        lights = [d for d in devices if d.kind == KIND_LIGHT]
        switches = [d for d in devices if d.kind == KIND_SWITCH]
        actions: list[Action] = []
        min_len = timedelta(minutes=2)

        def seconds(high: float) -> timedelta:
            return timedelta(seconds=rng.uniform(0, high))

        for session in sessions:
            # Lumières : seulement pendant la partie sombre de la session.
            windows = []
            if session.start < dawn_end:
                windows.append((session.start, min(session.end, dawn_end)))
            if session.end > dusk_start:
                windows.append((max(session.start, dusk_start), session.end))
            if lights:
                chosen = rng.sample(lights, rng.randint(1, len(lights)))
                for start, end in windows:
                    if end - start < min_len:
                        continue
                    for light in chosen:
                        actions.append(Action(start + seconds(40), light.entity_id, SERVICE_ON, area, session.reason))
                        actions.append(Action(end + seconds(40), light.entity_id, SERVICE_OFF, area, session.reason))
            # Prises : suivent l'occupation de la pièce, de jour comme de nuit.
            if session.end - session.start >= min_len:
                for plug in switches:
                    actions.append(Action(session.start + seconds(60), plug.entity_id, SERVICE_ON, area, session.reason))
                    actions.append(Action(session.end + seconds(30), plug.entity_id, SERVICE_OFF, area, session.reason))
        return actions

    def _cover_actions(
        self, rng: random.Random, base: datetime, service: str, reason: str, morning: bool
    ) -> list[Action]:
        """Volets : pièce par pièce, avec quelques minutes entre chaque pièce."""
        areas = [a for a, devs in self.areas.items() if any(d.kind == KIND_COVER for d in devs)]
        if not areas:
            return []
        # Le matin, on ouvre d'abord les pièces de vie et les chambres en dernier.
        order = {ROLE_LIVING: 0, ROLE_KITCHEN: 1, ROLE_OTHER: 2, ROLE_BATHROOM: 3, ROLE_BEDROOM: 4}
        rng.shuffle(areas)
        if morning:
            areas.sort(key=lambda a: order.get(self.roles[a], 2))
        actions: list[Action] = []
        t = base
        for area in areas:
            for cover in (d for d in self.areas[area] if d.kind == KIND_COVER):
                when = t + timedelta(seconds=rng.uniform(0, 45))
                actions.append(Action(when, cover.entity_id, service, area, reason))
            t += self._minutes(rng, 0.5, 3)
        return actions


def desired_states(actions: list[Action], now: datetime, lookback: timedelta) -> dict[str, Action]:
    """Dernière action passée (dans la fenêtre ``lookback``) pour chaque appareil.

    Sert à remettre les appareils dans l'état « attendu » quand la simulation
    démarre en cours de journée (ex. départ à 21h : le salon doit être allumé).
    """
    result: dict[str, Action] = {}
    for action in sorted(actions):
        if now - lookback <= action.when <= now:
            result[action.entity_id] = action
    return result
