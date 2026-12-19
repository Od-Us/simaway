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
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, time, timedelta, tzinfo

KIND_LIGHT = "light"
KIND_COVER = "cover"
KIND_SWITCH = "switch"
KIND_GARDEN = "garden"  # éclairage extérieur (lumière ou prise)
KIND_MEDIA = "media"  # TV, radio, enceinte : animation en journée (prise ou media_player)

DAYTIME_OFF = "off"
DAYTIME_LOW = "low"
DAYTIME_MEDIUM = "medium"
DAYTIME_HIGH = "high"
DAYTIME_LEVELS = [DAYTIME_OFF, DAYTIME_LOW, DAYTIME_MEDIUM, DAYTIME_HIGH]
_DAYTIME_BLOCKS = {DAYTIME_OFF: (0, 0), DAYTIME_LOW: (1, 2), DAYTIME_MEDIUM: (2, 3), DAYTIME_HIGH: (3, 4)}
DAYTIME_SLOT_LABELS = ("matinée", "déjeuner", "après-midi", "fin d'après-midi")


@dataclass(frozen=True)
class DaytimeSlot:
    """Créneau d'activité en journée : le début est tiré entre ``earliest`` et ``latest``."""

    earliest: time
    latest: time
    max_minutes: int  # 0 = créneau désactivé
    label: str = ""

    @property
    def min_minutes(self) -> float:
        return max(15, self.max_minutes / 3)


# Valeurs par défaut (modifiables dans l'assistant de configuration).
DEFAULT_DAYTIME_SLOTS = (
    DaytimeSlot(time(9, 30), time(11, 0), 90, DAYTIME_SLOT_LABELS[0]),
    DaytimeSlot(time(11, 45), time(12, 40), 90, DAYTIME_SLOT_LABELS[1]),
    DaytimeSlot(time(14, 0), time(15, 30), 120, DAYTIME_SLOT_LABELS[2]),
    DaytimeSlot(time(16, 15), time(17, 15), 60, DAYTIME_SLOT_LABELS[3]),
)

ROLE_LIVING = "living"
ROLE_KITCHEN = "kitchen"
ROLE_BEDROOM = "bedroom"
ROLE_BATHROOM = "bathroom"
ROLE_OTHER = "other"
ROLE_OUTDOOR = "outdoor"
ROLES = [ROLE_LIVING, ROLE_KITCHEN, ROLE_BEDROOM, ROLE_BATHROOM, ROLE_OTHER, ROLE_OUTDOOR]

CONSTRAINT_NONE = "none"
CONSTRAINT_DAY = "day"
CONSTRAINT_NIGHT = "night"
CONSTRAINT_CUSTOM = "custom"
CONSTRAINTS = [CONSTRAINT_NONE, CONSTRAINT_DAY, CONSTRAINT_NIGHT, CONSTRAINT_CUSTOM]

SERVICE_ON = "turn_on"
SERVICE_OFF = "turn_off"
SERVICE_OPEN = "open_cover"
SERVICE_CLOSE = "close_cover"
SERVICE_POSITION = "set_cover_position"
ON_SERVICES = {SERVICE_ON, SERVICE_OPEN}

NO_AREA = ""
GARDEN_AREA = "Extérieur"  # pièce par défaut de l'éclairage extérieur sans zone
MIN_ON = timedelta(minutes=2)

_ROLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    # L'ordre compte : « salle de bain » doit être testé avant « salle à manger ».
    ROLE_BATHROOM: (
        "salle de bain", "salle d'eau", "sdb", "bain", "douche", "wc",
        "toilette", "bathroom", "toilet", "shower", "restroom",
    ),
    ROLE_OUTDOOR: (
        "jardin", "exterieur", "terrasse", "balcon", "cour", "allee", "portail",
        "facade", "piscine", "garden", "outdoor", "outside", "patio", "yard", "porch",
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
class Constraint:
    """Plage horaire pendant laquelle un appareil a le droit de fonctionner."""

    mode: str = CONSTRAINT_NONE  # none / day / night / custom
    start: time | None = None  # créneau personnalisé (peut passer minuit)
    end: time | None = None

    def windows(self, day: date, sunrise: datetime, sunset: datetime, tz: tzinfo) -> list[tuple[datetime, datetime]] | None:
        """Fenêtres autorisées couvrant le planning du jour ``day`` (None = aucune limite)."""
        start_of_day = datetime.combine(day, time(0), tzinfo=tz)
        end_of_plan = start_of_day + timedelta(days=2)
        if self.mode == CONSTRAINT_DAY:
            return [(sunrise, sunset)]
        if self.mode == CONSTRAINT_NIGHT:
            next_sunrise = sunrise + timedelta(days=1)
            return [(start_of_day - timedelta(days=1), sunrise), (sunset, next_sunrise)]
        if self.mode == CONSTRAINT_CUSTOM and self.start is not None and self.end is not None:
            if self.start == self.end:
                return None
            windows = []
            for offset in (-1, 0, 1):
                d = day + timedelta(days=offset)
                begin = datetime.combine(d, self.start, tzinfo=tz)
                end = datetime.combine(d if self.start < self.end else d + timedelta(days=1), self.end, tzinfo=tz)
                if end > start_of_day - timedelta(days=1) and begin < end_of_plan:
                    windows.append((begin, end))
            return windows
        return None


@dataclass(frozen=True)
class Device:
    """Un appareil piloté par le simulateur."""

    entity_id: str
    kind: str  # light / cover / switch / garden / media
    area: str = NO_AREA  # nom de la pièce
    constraint: Constraint | None = None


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
    cover_half: bool = True  # volets parfois à mi-hauteur l'après-midi
    cover_half_position: int = 50  # position « mi-hauteur » (%)
    cover_half_probability_summer: float = 0.6  # jours longs (chaleur)
    cover_half_probability: float = 0.15  # autres jours
    garden_off_time: time = time(22, 30)  # extinction de l'éclairage extérieur (± aléa)
    garden_morning: bool = True  # éclairage extérieur au départ du matin s'il fait nuit
    garden_outing_probability: float = 0.4  # courte sortie au jardin le soir
    daytime_level: str = DAYTIME_MEDIUM  # activité en journée (appareils « journée »)
    daytime_slots: tuple[DaytimeSlot, ...] = DEFAULT_DAYTIME_SLOTS
    media_session_probability: float = 0.7  # TV/radio allumée pendant une session (matin, soir)
    media_min_session: int = 15  # minutes : pas de TV/radio pour un simple passage


@dataclass(frozen=True, order=True)
class Action:
    """Une action planifiée sur un appareil."""

    when: datetime
    entity_id: str = field(compare=False)
    service: str = field(compare=False)
    area: str = field(compare=False, default=NO_AREA)
    reason: str = field(compare=False, default="")
    position: int | None = field(compare=False, default=None)  # set_cover_position

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]

    @property
    def is_on(self) -> bool:
        if self.service == SERVICE_POSITION:
            return bool(self.position)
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
        roles = dict(roles or {})
        self.areas: dict[str, list[Device]] = {}
        for dev in self.devices:
            self.areas.setdefault(dev.area, []).append(dev)
        self.roles: dict[str, str] = {
            area: roles.get(area) or guess_role(area) for area in self.areas
        }
        # Éclairage extérieur : désigné explicitement, ou lumière/prise d'une zone « extérieur ».
        self.garden: list[Device] = [
            d for d in self.devices
            if d.kind == KIND_GARDEN
            or (d.kind in (KIND_LIGHT, KIND_SWITCH) and self.roles.get(d.area) == ROLE_OUTDOOR)
        ]
        garden_ids = {d.entity_id for d in self.garden}
        for area, devs in self.areas.items():
            # Une zone ne contenant que de l'éclairage extérieur n'est jamais « occupée ».
            if devs and all(d.entity_id in garden_ids or d.kind == KIND_COVER for d in devs) and any(
                d.entity_id in garden_ids for d in devs
            ):
                self.roles[area] = ROLE_OUTDOOR
        self.constraints = {d.entity_id: d.constraint for d in self.devices if d.constraint}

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

        # ----------------------------------------------- éclairage extérieur
        garden_actions = self._garden_actions(
            rng, day, tz, sunrise, sunset, wake, breakfast_end, home_from, bed, jitter
        ) if self.garden else []

        # ------------------------------------------------- activité en journée
        daytime = self._daytime_sessions(rng, day, tz, breakfast_end, home_from, weekend_morning)

        # ------------------------------------------------------ conversion
        actions: list[Action] = list(garden_actions)
        dawn_end = sunrise + timedelta(minutes=cfg.darkness_margin)
        dusk_start = sunset - timedelta(minutes=cfg.darkness_margin)
        for area, merged in self._merge(sessions).items():
            actions += self._session_actions(rng, area, merged, dawn_end, dusk_start)
        for session, device in daytime:
            actions += self._session_actions(rng, session.area, [session], dawn_end, dusk_start, only_media=device)
        actions = self._normalize(actions)
        actions += self._cover_actions(rng, open_at, SERVICE_OPEN, "ouverture des volets", morning=True)
        actions += self._cover_actions(rng, close_at, SERVICE_CLOSE, "fermeture des volets", morning=False)
        if cfg.cover_half:
            actions += self._half_cover_actions(rng, day, tz, sunrise, sunset, open_at, close_at)
        if self.constraints:
            actions = self._apply_constraints(actions, day, sunrise, sunset, tz)
        return sorted(actions)

    # ------------------------------------------------------------ jardin
    def _garden_actions(
        self,
        rng: random.Random,
        day: date,
        tz: tzinfo,
        sunrise: datetime,
        sunset: datetime,
        wake: datetime,
        leave: datetime,
        home_from: datetime,
        bed: datetime,
        jitter,
    ) -> list[Action]:
        """Éclairage extérieur : début de soirée, sortie éventuelle, matin d'hiver."""
        cfg = self.config
        intervals: list[tuple[datetime, datetime, str]] = []
        # Soirée : à la tombée de la nuit (si on est rentré), jusqu'à l'heure d'extinction.
        on = max(sunset + self._minutes(rng, 0, 20), home_from)
        off_t = cfg.garden_off_time
        off = self._at(day + timedelta(days=1) if off_t < time(12) else day, off_t, tz) + jitter()
        off = min(off, bed - self._minutes(rng, 10, 30))
        if off - on >= MIN_ON:
            intervals.append((on, off, "éclairage du jardin (soirée)"))
        # Courte sortie (poubelles, chien...) après l'extinction, avant le coucher.
        if rng.random() < cfg.garden_outing_probability:
            start = max(off, sunset) + self._minutes(rng, 10, 45)
            if start + timedelta(minutes=10) < bed:
                intervals.append((start, start + self._minutes(rng, 3, 8), "sortie au jardin"))
        # Matin : départ avant le lever du jour.
        if cfg.garden_morning and leave < sunrise:
            start = max(wake + self._minutes(rng, 10, 20), leave - self._minutes(rng, 15, 25))
            end = min(leave + self._minutes(rng, 0, 5), sunrise)
            if end - start >= MIN_ON:
                intervals.append((start, end, "éclairage du jardin (départ)"))

        actions: list[Action] = []
        for start, end, reason in intervals:
            for device in self.garden:
                area = device.area or GARDEN_AREA
                actions.append(Action(start + timedelta(seconds=rng.uniform(0, 30)), device.entity_id, SERVICE_ON, area, reason))
                actions.append(Action(end + timedelta(seconds=rng.uniform(0, 30)), device.entity_id, SERVICE_OFF, area, reason))
        return actions

    # --------------------------------------------------------- contraintes
    def _apply_constraints(
        self, actions: list[Action], day: date, sunrise: datetime, sunset: datetime, tz: tzinfo
    ) -> list[Action]:
        """Restreint chaque appareil contraint à ses plages horaires autorisées.

        - lumières / prises : les périodes allumées sont rognées aux plages ;
        - volets : l'action est décalée à la limite autorisée la plus proche.
        """
        result: list[Action] = []
        by_entity: dict[str, list[Action]] = {}
        for action in actions:
            by_entity.setdefault(action.entity_id, []).append(action)
        for entity_id, entity_actions in by_entity.items():
            constraint = self.constraints.get(entity_id)
            windows = constraint.windows(day, sunrise, sunset, tz) if constraint else None
            if windows is None:
                result += entity_actions
                continue
            entity_actions.sort()
            if entity_actions[0].domain == "cover":
                for action in entity_actions:
                    when = _clamp(action.when, windows)
                    if when is not None:
                        result.append(replace(action, when=when))
                continue
            pending: Action | None = None
            for action in entity_actions:
                if action.is_on:
                    pending = action
                    continue
                if pending is None:
                    continue
                for begin, end in windows:
                    start, stop = max(pending.when, begin), min(action.when, end)
                    if stop - start >= MIN_ON:
                        result.append(replace(pending, when=start))
                        result.append(replace(action, when=stop))
                pending = None
        return result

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

    def _daytime_sessions(
        self,
        rng: random.Random,
        day: date,
        tz: tzinfo,
        not_before: datetime,
        not_after: datetime,
        weekend: bool,
    ) -> list[tuple[Session, Device]]:
        """Quelques plages d'activité en journée, chacune sur UN appareil « journée »."""
        media = [d for d in self.devices if d.kind == KIND_MEDIA]
        low, high = _DAYTIME_BLOCKS.get(self.config.daytime_level, (0, 0))
        if not media or high == 0:
            return []
        available = sorted(
            (slot for slot in self.config.daytime_slots if slot.max_minutes > 0), key=lambda slot: slot.earliest
        )
        if not available:
            return []
        count = min(len(available), rng.randint(low, high) + (1 if weekend else 0))
        slots = sorted(rng.sample(range(len(available)), count))
        result: list[tuple[Session, Device]] = []
        last_end = not_before + self._minutes(rng, 20, 40)
        previous: Device | None = None
        for index in slots:
            slot = available[index]
            span = max(0.0, (datetime.combine(day, slot.latest) - datetime.combine(day, slot.earliest)).total_seconds() / 60)
            start = self._at(day, slot.earliest, tz) + timedelta(minutes=rng.uniform(0, span))
            start = max(start, last_end + self._minutes(rng, 10, 25))
            end = start + self._minutes(rng, slot.min_minutes, max(slot.min_minutes, slot.max_minutes))
            if index + 1 < len(available):  # ne déborde pas sur le créneau suivant
                next_start = self._at(day, available[index + 1].earliest, tz)
                if next_start > start:
                    end = min(end, next_start)
            label = slot.label or DAYTIME_SLOT_LABELS[min(index, len(DAYTIME_SLOT_LABELS) - 1)]
            end = min(end, not_after - self._minutes(rng, 10, 20))
            if end - start < timedelta(minutes=15):
                continue
            # Varie les appareils d'un créneau à l'autre.
            choices = [d for d in media if d != previous] or media
            device = rng.choice(choices)
            previous = device
            result.append((Session(device.area, start, end, f"journée · {label}"), device))
            last_end = end
        return result

    @staticmethod
    def _normalize(actions: list[Action]) -> list[Action]:
        """Fusionne les périodes d'allumage qui se chevauchent pour un même appareil."""
        result: list[Action] = []
        by_entity: dict[str, list[Action]] = {}
        for action in sorted(actions):
            by_entity.setdefault(action.entity_id, []).append(action)
        for entity_actions in by_entity.values():
            if entity_actions[0].domain == "cover":
                result += entity_actions
                continue
            depth = 0
            for action in entity_actions:
                if action.is_on:
                    if depth == 0:
                        result.append(action)
                    depth += 1
                elif depth > 0:
                    depth -= 1
                    if depth == 0:
                        result.append(action)
        return result

    def _session_actions(
        self,
        rng: random.Random,
        area: str,
        sessions: list[Session],
        dawn_end: datetime,
        dusk_start: datetime,
        only_media: Device | None = None,
    ) -> list[Action]:
        devices = self.areas.get(area, [])
        lights = [d for d in devices if d.kind == KIND_LIGHT]
        switches = [d for d in devices if d.kind == KIND_SWITCH]
        media = [d for d in devices if d.kind == KIND_MEDIA]
        if only_media is not None:
            # Activité de journée : l'appareil choisi seul (+ une lumière s'il fait sombre).
            switches, media = [], [only_media]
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
            if lights and any(end - start >= min_len for start, end in windows):
                chosen = rng.sample(lights, 1 if only_media else rng.randint(1, len(lights)))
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
            # TV / radio : toujours pour une activité de journée ; souvent pendant
            # les sessions assez longues (petit-déjeuner, soirée), jamais pour un passage.
            if media and session.end - session.start >= timedelta(minutes=self.config.media_min_session):
                for device in media:
                    if only_media is None and rng.random() >= self.config.media_session_probability:
                        continue
                    start = session.start + timedelta(minutes=rng.uniform(1, 5))
                    end = session.end - timedelta(minutes=rng.uniform(0, 3))
                    actions.append(Action(start, device.entity_id, SERVICE_ON, area, session.reason))
                    actions.append(Action(end, device.entity_id, SERVICE_OFF, area, session.reason))
        return actions

    def _half_cover_actions(
        self,
        rng: random.Random,
        day: date,
        tz: tzinfo,
        sunrise: datetime,
        sunset: datetime,
        open_at: datetime,
        close_at: datetime,
    ) -> list[Action]:
        """Certains après-midi, volets d'une ou deux pièces à mi-hauteur, puis rouverts."""
        areas = sorted(a for a, devs in self.areas.items() if any(d.kind == KIND_COVER for d in devs))
        if not areas:
            return []
        cfg = self.config
        long_day = sunset - sunrise >= timedelta(hours=13, minutes=30)
        if rng.random() >= (cfg.cover_half_probability_summer if long_day else cfg.cover_half_probability):
            return []
        # Les chambres d'abord (on protège de la chaleur), puis une autre pièce au hasard.
        bedrooms = [a for a in areas if self.roles.get(a) == ROLE_BEDROOM]
        others = [a for a in areas if a not in bedrooms]
        rng.shuffle(bedrooms)
        rng.shuffle(others)
        chosen = (bedrooms + others)[: rng.randint(1, min(2, len(areas)))]
        lower = self._at(day, time(13), tz) + self._minutes(rng, 0, 90)
        lower = max(lower, open_at + timedelta(minutes=30))
        raise_at = self._at(day, time(16, 30), tz) + self._minutes(rng, 0, 90)
        if lower >= close_at - timedelta(minutes=30):
            return []
        actions: list[Action] = []
        for area in chosen:
            for cover in (d for d in self.areas[area] if d.kind == KIND_COVER):
                actions.append(
                    Action(lower + timedelta(seconds=rng.uniform(0, 90)), cover.entity_id, SERVICE_POSITION,
                           area, "mi-hauteur (après-midi)", cfg.cover_half_position)
                )
                # Rouverts en fin d'après-midi, sauf si la fermeture du soir arrive avant.
                if raise_at < close_at - timedelta(minutes=20):
                    actions.append(
                        Action(raise_at + timedelta(seconds=rng.uniform(0, 90)), cover.entity_id, SERVICE_OPEN,
                               area, "fin de mi-hauteur")
                    )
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


def _clamp(when: datetime, windows: list[tuple[datetime, datetime]]) -> datetime | None:
    """Instant autorisé le plus proche de ``when`` (None si aucune fenêtre)."""
    best: datetime | None = None
    for begin, end in windows:
        candidate = min(max(when, begin), end)
        if best is None or abs(candidate - when) < abs(best - when):
            best = candidate
    return best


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
