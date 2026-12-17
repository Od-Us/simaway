"""Tests du générateur de planning (sans Home Assistant)."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from custom_components.simaway.planner import (
    KIND_COVER,
    KIND_LIGHT,
    KIND_SWITCH,
    ROLE_BATHROOM,
    ROLE_BEDROOM,
    ROLE_KITCHEN,
    ROLE_LIVING,
    ROLE_OTHER,
    Device,
    Planner,
    ScheduleConfig,
    desired_states,
    guess_role,
)

TZ = ZoneInfo("Europe/Paris")
WINTER = date(2026, 12, 16)  # mercredi
SUMMER = date(2026, 6, 17)  # mercredi

DEVICES = [
    Device("light.salon", KIND_LIGHT, "Salon"),
    Device("light.salon_lampadaire", KIND_LIGHT, "Salon"),
    Device("switch.tv", KIND_SWITCH, "Salon"),
    Device("light.cuisine", KIND_LIGHT, "Cuisine"),
    Device("light.chambre", KIND_LIGHT, "Chambre parentale"),
    Device("light.sdb", KIND_LIGHT, "Salle de bain"),
    Device("light.bureau", KIND_LIGHT, "Bureau"),
    Device("cover.salon", KIND_COVER, "Salon"),
    Device("cover.cuisine", KIND_COVER, "Cuisine"),
    Device("cover.chambre", KIND_COVER, "Chambre parentale"),
]


def sun(day, rise, set_):
    return datetime.combine(day, rise, TZ), datetime.combine(day, set_, TZ)


def plan(day, rise=time(8, 40), set_=time(16, 55), config=None, seed="s"):
    sunrise, sunset = sun(day, rise, set_)
    return Planner(DEVICES, config=config, seed=seed).plan_day(day, sunrise, sunset, TZ), sunrise, sunset


def test_guess_role():
    assert guess_role("Salon") == ROLE_LIVING
    assert guess_role("Séjour") == ROLE_LIVING
    assert guess_role("Cuisine") == ROLE_KITCHEN
    assert guess_role("Chambre d'Emma") == ROLE_BEDROOM
    assert guess_role("Salle de bain") == ROLE_BATHROOM
    assert guess_role("Salle à manger") == ROLE_LIVING
    assert guess_role("WC") == ROLE_BATHROOM
    assert guess_role("Bureau") == ROLE_OTHER


def test_deterministic_and_varies_between_days():
    a, _, _ = plan(WINTER)
    b, _, _ = plan(WINTER)
    assert [(x.when, x.entity_id, x.service) for x in a] == [(x.when, x.entity_id, x.service) for x in b]
    c, _, _ = plan(WINTER + timedelta(days=7))
    times_a = sorted(x.when.time() for x in a)
    times_c = sorted(x.when.time() for x in c)
    assert times_a != times_c


def test_every_on_has_matching_off_and_balanced():
    actions, _, _ = plan(WINTER)
    for entity in {a.entity_id for a in actions if not a.entity_id.startswith("cover")}:
        seq = [a.service for a in actions if a.entity_id == entity]
        assert seq.count("turn_on") == seq.count("turn_off"), entity
        # alternance on/off, finit éteint
        assert seq[-1] == "turn_off", entity


def test_covers_follow_sun():
    actions, sunrise, sunset = plan(WINTER)
    opens = [a for a in actions if a.service == "open_cover"]
    closes = [a for a in actions if a.service == "close_cover"]
    assert len(opens) == len(closes) == 3
    for a in opens:
        assert a.when >= sunrise  # jamais avant le lever (offset 15 ± 5 min)
    for a in closes:
        assert abs(a.when - sunset) < timedelta(minutes=30)
    # coordination par pièce : tout le groupe en quelques minutes
    assert max(a.when for a in opens) - min(a.when for a in opens) < timedelta(minutes=10)
    # le matin, la chambre s'ouvre en dernier
    assert opens[-1].entity_id == "cover.chambre"


def test_lights_only_when_dark():
    margin = timedelta(minutes=ScheduleConfig().darkness_margin)
    for day, rise, set_ in ((WINTER, time(8, 40), time(16, 55)), (SUMMER, time(5, 50), time(21, 55))):
        actions, sunrise, sunset = plan(day, rise, set_)
        for a in actions:
            if a.entity_id.startswith("light") and a.service == "turn_on":
                assert a.when <= sunrise + margin + timedelta(minutes=1) or a.when >= sunset - margin, a


def test_summer_has_fewer_light_actions():
    winter, _, _ = plan(WINTER)
    summer, _, _ = plan(SUMMER, time(5, 50), time(21, 55))
    count = lambda acts: sum(1 for a in acts if a.entity_id.startswith("light"))
    assert count(summer) < count(winter)


def test_evening_route_is_coordinated():
    actions, _, _ = plan(WINTER)
    first_on = {}
    for a in actions:
        if a.service == "turn_on" and a.when.hour >= 12:
            first_on.setdefault(a.area, a.when)
    # Retour au salon, puis cuisine (dîner), puis chambre (coucher).
    assert first_on["Salon"] < first_on["Cuisine"] < first_on["Chambre parentale"]
    # Le salon s'éteint vers l'heure du coucher (23h ± 20 min).
    last_off = max(a.when for a in actions if a.area == "Salon" and a.service == "turn_off" and a.entity_id.startswith("light"))
    assert time(22, 15) <= last_off.time() <= time(23, 30)


def test_jitter_zero_still_works_and_weekend_shift():
    cfg = ScheduleConfig(jitter=0)
    sat = date(2026, 12, 19)
    week, _, _ = plan(WINTER, config=cfg)
    weekend, _, _ = plan(sat, config=cfg)
    first = lambda acts: min(a.when for a in acts if a.area == "Chambre parentale").time()
    assert first(week).hour == 7
    assert first(weekend) > first(week)


def test_desired_states_catch_up():
    actions, _, _ = plan(WINTER)
    now = datetime.combine(WINTER, time(21, 0), TZ)
    desired = desired_states(actions, now, timedelta(hours=18))
    assert desired["cover.salon"].service == "close_cover"
    assert desired["switch.tv"].service == "turn_on"


def test_house_without_areas():
    devices = [Device("light.a", KIND_LIGHT), Device("cover.b", KIND_COVER), Device("switch.c", KIND_SWITCH)]
    sunrise, sunset = sun(WINTER, time(8, 40), time(16, 55))
    actions = Planner(devices, seed="x").plan_day(WINTER, sunrise, sunset, TZ)
    assert {a.entity_id for a in actions} == {"light.a", "cover.b", "switch.c"}
