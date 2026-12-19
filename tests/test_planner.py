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
    opens = [a for a in actions if a.service == "open_cover" and a.reason == "ouverture des volets"]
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


# ------------------------------------------------------------ jardin
from custom_components.simaway.planner import (  # noqa: E402
    CONSTRAINT_CUSTOM,
    CONSTRAINT_DAY,
    CONSTRAINT_NIGHT,
    GARDEN_AREA,
    KIND_GARDEN,
    ROLE_OUTDOOR,
    Constraint,
)


def test_guess_outdoor_role():
    assert guess_role("Jardin") == ROLE_OUTDOOR
    assert guess_role("Terrasse") == ROLE_OUTDOOR
    assert guess_role("Extérieur") == ROLE_OUTDOOR


def _garden_plan(day=WINTER, extra=(), config=None, rise=time(8, 40), set_=time(16, 55)):
    devices = DEVICES + [Device("light.jardin", KIND_GARDEN), *extra]
    sunrise, sunset = sun(day, rise, set_)
    return Planner(devices, config=config, seed="s").plan_day(day, sunrise, sunset, TZ), sunrise, sunset


def test_garden_lights_early_evening():
    actions, sunrise, sunset = _garden_plan()
    garden = [a for a in actions if a.entity_id == "light.jardin"]
    assert garden and all(a.area == GARDEN_AREA for a in garden)
    evening = [a for a in garden if "soirée" in a.reason]
    on, off = evening[0], evening[1]
    assert on.service == "turn_on" and off.service == "turn_off"
    assert sunset <= on.when <= sunset + timedelta(hours=3)  # à la tombée de la nuit / au retour
    assert time(21, 50) <= off.when.time() <= time(23, 0)  # vers 22h30 ± 20 min
    # Le jardin n'est jamais une pièce « occupée » par les sessions intérieures.
    assert all("jardin" in a.reason or "départ" in a.reason for a in garden)


def test_garden_morning_only_when_dark():
    winter, sunrise, _ = _garden_plan()
    assert any("départ" in a.reason for a in winter if a.entity_id == "light.jardin")
    summer, _, _ = _garden_plan(SUMMER, rise=time(5, 50), set_=time(21, 55))
    assert not any("départ" in a.reason for a in summer)


def test_light_in_garden_area_is_outdoor():
    devices = DEVICES + [Device("light.terrasse", KIND_LIGHT, "Terrasse")]
    sunrise, sunset = sun(WINTER, time(8, 40), time(16, 55))
    actions = Planner(devices, seed="s").plan_day(WINTER, sunrise, sunset, TZ)
    reasons = {a.reason for a in actions if a.entity_id == "light.terrasse"}
    assert reasons and all("jardin" in r or "départ" in r for r in reasons)


# -------------------------------------------------------- contraintes
def _constrained(constraint, entity="light.salon", kind=KIND_LIGHT, area="Salon"):
    devices = [d for d in DEVICES if d.entity_id != entity] + [Device(entity, kind, area, constraint)]
    sunrise, sunset = sun(WINTER, time(8, 40), time(16, 55))
    return Planner(devices, seed="s").plan_day(WINTER, sunrise, sunset, TZ), sunrise, sunset


def _on_intervals(actions, entity):
    seq = [a for a in actions if a.entity_id == entity]
    assert len(seq) % 2 == 0
    return [(seq[i].when, seq[i + 1].when) for i in range(0, len(seq), 2)]


def test_constraint_custom_slot_clips_intervals():
    unconstrained = _on_intervals(_constrained(None)[0], "light.salon")
    assert any(s.time() < time(18) for s, _ in unconstrained)
    actions, _, _ = _constrained(Constraint(CONSTRAINT_CUSTOM, time(18, 0), time(23, 0)))
    intervals = _on_intervals(actions, "light.salon")
    expected = []
    for start, end in unconstrained:
        begin = max(start, start.replace(hour=18, minute=0, second=0, microsecond=0))
        stop = min(end, start.replace(hour=23, minute=0, second=0, microsecond=0))
        if stop - begin >= timedelta(minutes=2):
            expected.append((begin, stop))
    assert intervals == expected and intervals
    for start, end in intervals:
        assert time(18, 0) <= start.time() and end.time() <= time(23, 0)


def test_constraint_custom_slot_across_midnight():
    actions, _, _ = _constrained(Constraint(CONSTRAINT_CUSTOM, time(22, 0), time(6, 0)))
    for start, end in _on_intervals(actions, "light.salon"):
        assert start.time() >= time(22, 0) or end.time() <= time(6, 0)


def test_constraint_day_only_for_plug():
    actions, sunrise, sunset = _constrained(Constraint(CONSTRAINT_DAY), "switch.tv", KIND_SWITCH)
    for start, end in _on_intervals(actions, "switch.tv"):
        assert sunrise <= start and end <= sunset
    # en hiver la TV ne tourne que le soir, après le coucher du soleil : plus rien
    assert not _on_intervals(actions, "switch.tv")


def test_constraint_night_only():
    actions, sunrise, sunset = _constrained(Constraint(CONSTRAINT_NIGHT), "switch.tv", KIND_SWITCH)
    intervals = _on_intervals(actions, "switch.tv")
    assert intervals
    for start, end in intervals:
        assert end <= sunrise or start >= sunset


def test_constraint_clamps_covers():
    actions, _, _ = _constrained(
        Constraint(CONSTRAINT_CUSTOM, time(9, 30), time(16, 30)), "cover.salon", KIND_COVER
    )
    times = {a.service: a.when.time() for a in actions if a.entity_id == "cover.salon"}
    assert times["open_cover"] == time(9, 30)  # ouverture prévue ~9h → décalée à 9h30
    assert times["close_cover"] == time(16, 30)  # fermeture prévue ~17h10 → avancée à 16h30


# ----------------------------------------------------- activité en journée
from custom_components.simaway.planner import KIND_MEDIA  # noqa: E402

MEDIA = [
    Device("switch.prise_tv", KIND_MEDIA, "Salon"),
    Device("media_player.radio_cuisine", KIND_MEDIA, "Cuisine"),
    Device("media_player.enceinte_bureau", KIND_MEDIA, "Bureau"),
]


def _media_plan(day=WINTER, level="medium", devices=None):
    sunrise, sunset = sun(day, time(8, 40), time(16, 55))
    cfg = ScheduleConfig(daytime_level=level)
    return Planner(devices or DEVICES + MEDIA, config=cfg, seed="s").plan_day(day, sunrise, sunset, TZ)


def _daytime(actions):
    return [a for a in actions if a.reason.startswith("journée")]


def test_daytime_activity_uses_only_media_devices():
    for offset in range(14):
        day = WINTER + timedelta(days=offset)
        actions = _daytime(_media_plan(day))
        assert actions, day
        media_ids = {d.entity_id for d in MEDIA}
        on = [a for a in actions if a.service == "turn_on" and a.entity_id in media_ids]
        assert 2 <= len(on) <= 4  # niveau moyen : 2-3 plages (+1 le week-end)
        for a in actions:
            if a.entity_id not in media_ids:
                # seule exception : une lumière de la pièce s'il fait sombre
                assert a.entity_id.startswith("light.") and a.when.time() >= time(16, 30), a
            assert time(9, 0) <= a.when.time() <= time(18, 30), a


def test_daytime_one_device_at_a_time():
    actions = _daytime(_media_plan())
    media_ids = {d.entity_id for d in MEDIA}
    playing: set[str] = set()
    for a in sorted(actions):
        if a.entity_id not in media_ids:
            continue
        if a.service == "turn_on":
            assert not playing, f"{a.entity_id} alors que {playing} tourne déjà"
            playing.add(a.entity_id)
        else:
            playing.discard(a.entity_id)


def test_daytime_levels():
    count = lambda level: sum(
        len([a for a in _daytime(_media_plan(WINTER + timedelta(days=i), level)) if a.service == "turn_on" and "." in a.entity_id and a.entity_id in {d.entity_id for d in MEDIA}])
        for i in range(14)
    )
    assert count("off") == 0
    assert count("low") < count("medium") < count("high")


def test_no_daytime_without_media_devices():
    assert not _daytime(_media_plan(devices=DEVICES))


def test_media_balanced_and_never_overlapping():
    for offset in range(7):
        actions = _media_plan(WINTER + timedelta(days=offset), "high")
        for device in MEDIA:
            seq = [a.service for a in actions if a.entity_id == device.entity_id]
            assert seq == ["turn_on", "turn_off"] * (len(seq) // 2), (device, seq)


def test_custom_daytime_slots():
    from custom_components.simaway.planner import DaytimeSlot

    slots = (
        DaytimeSlot(time(10, 0), time(10, 30), 60, "matinée"),
        DaytimeSlot(time(13, 0), time(13, 15), 0, "déjeuner"),  # désactivé
        DaytimeSlot(time(15, 0), time(15, 20), 40, "après-midi"),
    )
    sunrise, sunset = sun(WINTER, time(8, 40), time(16, 55))
    for offset in range(10):
        day = WINTER + timedelta(days=offset)
        cfg = ScheduleConfig(daytime_level="high", daytime_slots=slots)
        actions = _daytime(Planner(DEVICES + MEDIA, config=cfg, seed="s").plan_day(day, *sun(day, time(8, 40), time(16, 55)), TZ))
        ons = [a for a in actions if a.service == "turn_on"]
        assert len(ons) == 2  # seuls les 2 créneaux actifs
        for a in ons:
            assert time(10, 0) <= a.when.time() <= time(10, 36) or time(15, 0) <= a.when.time() <= time(15, 26), a
        for a in actions:
            assert "déjeuner" not in a.reason
        offs = [a for a in actions if a.service == "turn_off"]
        for on, off in zip(sorted(ons), sorted(offs)):
            # plage de 15 à 60 min ; l'appareil démarre 1-5 min après le début et s'arrête 0-3 min avant la fin
            assert timedelta(minutes=7) <= off.when - on.when <= timedelta(minutes=60)



# ------------------------------------------------------------ mi-hauteur
def test_half_height_covers_in_summer_afternoons():
    days = [SUMMER + timedelta(days=i) for i in range(20)]
    half_days = 0
    for day in days:
        sunrise, sunset = sun(day, time(5, 50), time(21, 55))
        actions = Planner(DEVICES, seed="s").plan_day(day, sunrise, sunset, TZ)
        half = [a for a in actions if a.service == "set_cover_position"]
        if not half:
            continue
        half_days += 1
        for a in half:
            assert a.position == 50 and time(13, 0) <= a.when.time() <= time(14, 32)
            # rouvert en fin d'après-midi, avant la fermeture du soir
            reopen = [b for b in actions if b.entity_id == a.entity_id and b.reason == "fin de mi-hauteur"]
            close = [b for b in actions if b.entity_id == a.entity_id and b.service == "close_cover"]
            assert reopen and reopen[0].when < close[0].when
    assert 6 <= half_days <= 18  # ~60 % des jours longs


def test_half_height_rare_in_winter_and_can_be_disabled():
    count = lambda cfg: sum(
        bool([a for a in Planner(DEVICES, config=cfg, seed="s").plan_day(
            WINTER + timedelta(days=i), *sun(WINTER + timedelta(days=i), time(8, 40), time(16, 55)), TZ
        ) if a.service == "set_cover_position"])
        for i in range(40)
    )
    assert count(ScheduleConfig()) <= 12
    assert count(ScheduleConfig(cover_half=False)) == 0
