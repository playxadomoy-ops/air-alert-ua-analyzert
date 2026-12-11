"""District-level geography and the optional Orange early-warning level.

Geographic anchors (measured on the app's own polygons, not assumed): Бориспіль and Переяслав are inside the
Бориспільський район; Пирятин is 27 km from that district and 27 km from Київська область; Прилуки is 24 km from the
oblast and 29 km from the district; Ніжин is 47 km from the oblast; Біла Церква is inside the oblast but 62 km from
the district; Суми is ~196 km from both. The tests assert those premises where a result depends on them.
"""
from __future__ import annotations

import dataclasses
import time
from datetime import datetime, timedelta

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.orange_prefs import OrangePrefs
from app.models.settings_models import AppSettings
from app.services import district_geo as geo
from app.services.orange_coordinator import OrangeCoordinator
from app.services.orange_warning import (
    OrangeConfig, OrangeEngine, OrangeKind, Reliability, assess, matches_for_scope, route_reliability,
)
from app.ukraine_geo import project_lat_lon as P

NOW = datetime(2026, 11, 25, 12, 0, 0)
BORYSPIL_DISTRICT = geo.district_from_key("Київська область|Бориспільський район")
KYIV_CITY_UNIT = geo.district_from_key("м. Київ|м. Київ")
PLACES = {
    "Бориспіль": (50.35, 30.95), "Переяслав": (50.07, 31.45), "Пирятин": (50.25, 32.51), "Прилуки": (50.59, 32.39),
    "Чернігів": (51.50, 31.30), "Ніжин": (51.05, 31.89), "Суми": (50.91, 34.80), "Біла Церква": (49.80, 30.12),
    "Київ": (50.45, 30.52), "Кийлів": (50.1445, 30.8865), "Бровари": (50.51, 30.79), "Одеса": (46.48, 30.73), "Львів": (49.84, 24.03),
}


def mv(mid, origin=None, dest=None, *, status="explicit", age=1.0, region=None, **kw) -> ThreatMovement:
    return ThreatMovement(
        id=mid, threat_type=ThreatType.SHAHED, channel_username="@c", received_at=NOW - timedelta(minutes=age),
        text="t", origin_name="з" if origin else None, destination_name="на" if dest else None,
        origin_point=P(*PLACES[origin]) if origin else None, destination_point=P(*PLACES[dest]) if dest else None,
        target_status=status, destination_region=region, **kw)


def prefs(**kw) -> OrangePrefs:
    base = dict(enabled=True, district_key=BORYSPIL_DISTRICT.key)
    base.update(kw)
    return OrangePrefs(**base)


def kinds(movement, oblast=Region.KYIV_OBLAST, district=BORYSPIL_DISTRICT, config=OrangeConfig()):
    a = assess(movement, NOW, config)
    return {m.kind for m in matches_for_scope(movement, a, oblast, district, config)}


# ============================================================ datasets and geography

def test_catalogue_is_136_raions_plus_the_two_city_units_and_keys_roundtrip():
    units = geo.all_districts()
    assert len(units) == 138 == len({u.key for u in units})
    assert sum(1 for u in units if u.is_city_unit) == 2
    assert all(geo.district_from_key(u.key) == u and geo.rings_of(u) for u in units)
    assert BORYSPIL_DISTRICT.region is Region.KYIV_OBLAST
    for junk in ("", "x", None, 5, "Київська область|Невідомий район", "Одеська область|Бориспільський район"):
        assert geo.district_from_key(junk) is None


@pytest.mark.parametrize("place,district", [("Бориспіль", "Бориспільський район"), ("Переяслав", "Бориспільський район"),
                                            ("Біла Церква", "Білоцерківський район"), ("Чернігів", "Чернігівський район"),
                                            ("Одеса", "Одеський район"), ("Львів", "Львівський район")])
def test_settlements_are_placed_in_the_right_district_by_coordinates(place, district):
    placement = geo.locate(P(*PLACES[place]))
    assert placement.district is not None and placement.district.name == district
    assert placement.region is placement.district.region


def test_kyiv_city_and_sevastopol_are_single_units_not_inside_the_surrounding_oblast():
    kyiv = geo.locate(P(*PLACES["Київ"]))
    assert kyiv.region is Region.KYIV_CITY and kyiv.district == KYIV_CITY_UNIT
    assert kyiv.district.is_city_unit and kyiv.district.label_uk == "м. Київ"
    sev = geo.locate(P(44.6, 33.5))
    assert sev.region is Region.SEVASTOPOL and sev.district.is_city_unit
    assert geo.locate(P(50.51, 30.79)).district.region is Region.KYIV_OBLAST        # Бровари: the oblast, not the city


def test_points_outside_the_polygons_get_no_district_instead_of_a_guess():
    for lat, lon in ((52.5, 30.0), (40.0, 30.0), (46.0, 25.0)):                       # Belarus-ish, Black Sea, Romania
        placement = geo.locate(P(lat, lon))
        assert placement.district is None and placement.margin_km == float("inf")


def test_distances_are_zero_inside_positive_outside_and_match_the_known_anchors():
    rings = geo.rings_of(BORYSPIL_DISTRICT)
    assert geo.distance_to_rings_km(P(*PLACES["Бориспіль"]), rings) == 0.0
    assert 20 < geo.distance_to_rings_km(P(*PLACES["Пирятин"]), rings) < 35
    assert geo.distance_to_rings_km(P(*PLACES["Суми"]), rings, limit_km=50) == float("inf")   # early-out when far
    assert 150 < geo.distance_to_rings_km(P(*PLACES["Суми"]), rings) < 250
    assert geo.distance_to_rings_km(P(*PLACES["Бориспіль"]), []) == float("inf")


def test_a_route_that_crosses_a_district_is_distance_zero_even_when_both_ends_are_outside():
    rings = geo.rings_of(BORYSPIL_DISTRICT)
    a, b = P(*PLACES["Пирятин"]), P(*PLACES["Київ"])
    assert not geo.inside(a, rings) and not geo.inside(b, rings)
    assert geo.segment_distance_to_rings_km(a, b, rings) == 0.0
    assert geo.segment_distance_to_rings_km(P(*PLACES["Одеса"]), P(*PLACES["Львів"]), rings, 10) > 10   # far: "inf" or exact
    assert geo.segment_distance_to_rings_km(P(*PLACES["Суми"]), P(*PLACES["Львів"]), rings) < 10   # a real straight-line pass


def test_border_uncertainty_is_reported_for_points_close_to_a_district_edge():
    odesa = geo.locate(P(*PLACES["Одеса"]))                                              # ~2 km from its district's edge
    assert odesa.near_border and odesa.margin_km < geo.BORDER_UNCERTAINTY_KM
    deep = geo.locate(P(*PLACES["Бориспіль"]))                                           # ~10 km from every edge
    assert not deep.near_border and deep.margin_km > geo.BORDER_UNCERTAINTY_KM
    assert "біля межі" in assess(mv("a", "Одеса", "Одеса"), NOW).label_uk


# ============================================================ preferences

def test_orange_is_opt_in_and_defaults_are_the_documented_ones():
    d = OrangePrefs()
    assert (d.enabled, d.nearby, d.toward_district, d.toward_oblast, d.push, d.voice, d.sound, d.district_key) == \
        (False, True, True, True, True, False, True, "")
    assert d.is_default and d.active_kinds == ()
    assert OrangePrefs(enabled=True).active_kinds == ("nearby", "toward_district", "toward_oblast")
    assert OrangePrefs(enabled=True, nearby=False).active_kinds == ("toward_district", "toward_oblast")


def test_prefs_roundtrip_and_garbage_falls_back_field_by_field():
    p = prefs(nearby=False, voice=True, district_key=KYIV_CITY_UNIT.key)
    assert OrangePrefs.from_dict(p.to_dict()) == p
    broken = OrangePrefs.from_dict({"enabled": "yes", "nearby": 0, "push": None, "sound": False, "district_key": "нема"})
    assert broken == OrangePrefs(sound=False)                                           # only the valid field survived
    for blob in (None, [], "x", 3):
        assert OrangePrefs.from_dict(blob) == OrangePrefs()


def test_orange_prefs_are_stored_with_the_app_settings_and_old_settings_still_load():
    settings = dataclasses.replace(AppSettings.default(), orange_prefs=prefs(sound=False))
    assert AppSettings.from_dict(settings.to_dict()).orange_prefs == prefs(sound=False)
    legacy = settings.to_dict()
    del legacy["orange_prefs"]
    assert AppSettings.from_dict(legacy).orange_prefs == OrangePrefs()
    assert AppSettings.default().orange_prefs.enabled is False


# ============================================================ evidence and confidence

def test_route_reliability_levels_follow_the_servers_target_status():
    assert route_reliability(mv("a", "Пирятин", "Бориспіль", status="explicit")) is Reliability.EXPLICIT
    assert route_reliability(mv("a", "Пирятин", "Бориспіль", status="heading")) is Reliability.STATED
    assert route_reliability(mv("a", "Пирятин", None, status="region", region=Region.KYIV_OBLAST)) is Reliability.REGION
    for status in ("ambiguous", "unrecognized", "waypoint_only", "context_only"):
        assert route_reliability(mv("a", "Пирятин", "Бориспіль", status=status)) is Reliability.NONE
    assert route_reliability(mv("a", "Пирятин", None, status="explicit")) is Reliability.NONE   # no resolved point
    assert route_reliability(mv("a", "Пирятин", "Бориспіль", status="not_stated")) is Reliability.STATED  # older server


@pytest.mark.parametrize("movement,reason", [
    (mv("a", None, None, status="not_stated"), "no_position"),
    (mv("a", "Пирятин", None, status="not_stated", age=60), "stale"),
    (mv("a", None, None, status="region", region=None), "vague_target"),
    (mv("a", None, None, status="ambiguous"), "vague_target"),
    (mv("a", "Пирятин", "Бориспіль", destroyed_at=NOW), "inactive"),
    (mv("a", "Пирятин", "Бориспіль", age=-30), "bad_time"),
])
def test_insufficient_or_untrusted_evidence_is_unconfirmed_with_a_reason(movement, reason):
    a = assess(movement, NOW)
    assert not a.confirmed and a.reason == reason
    assert a.label_uk.startswith("Не підтверджено:")
    assert kinds(movement) == set()                                                      # never a warning


def test_an_oblast_only_target_is_confirmed_for_the_oblast_but_is_not_a_location():
    region_only = mv("a", None, None, status="region", region=Region.KYIV_OBLAST)
    a = assess(region_only, NOW)
    assert a.confirmed and a.position is None and a.route is Reliability.REGION
    assert kinds(region_only) == {OrangeKind.TOWARD_OBLAST}
    assert "лише область" in a.label_uk


def test_a_stale_position_cannot_support_nearby_but_a_fresh_route_still_counts_as_confirmed():
    old = mv("a", "Бориспіль", "Київ", age=25)                                           # position 25 min old (> 20)
    a = assess(old, NOW)
    assert not a.position_fresh and a.route_fresh and a.confirmed
    assert OrangeKind.NEARBY_DISTRICT not in kinds(old)
    assert OrangeKind.NEARBY_DISTRICT in kinds(mv("a", "Бориспіль", "Київ", age=5))


def test_assessment_label_says_where_the_threat_is():
    assert "Бориспільський район" in assess(mv("a", "Бориспіль", "Київ"), NOW).label_uk
    assert "Маршрут: ціль вказано" in assess(mv("a", "Бориспіль", "Київ"), NOW).label_uk


# ============================================================ nearby / toward matching

def test_nearby_district_needs_a_fresh_position_inside_or_within_the_threshold():
    assert OrangeKind.NEARBY_DISTRICT in kinds(mv("a", "Переяслав"))                     # inside
    assert OrangeKind.NEARBY_DISTRICT not in kinds(mv("a", "Пирятин"))                   # 27 km > 15 km
    assert OrangeKind.NEARBY_DISTRICT in kinds(mv("a", "Пирятин"), config=OrangeConfig(nearby_district_km=40))


def test_nearby_oblast_uses_its_own_larger_threshold():
    assert kinds(mv("a", "Пирятин")) == {OrangeKind.NEARBY_OBLAST}                        # 27 km <= 30 km
    assert kinds(mv("a", "Ніжин")) == set()                                               # 47 km
    assert OrangeKind.NEARBY_OBLAST in kinds(mv("a", "Біла Церква"))                      # inside the oblast, far from the district
    assert OrangeKind.NEARBY_DISTRICT not in kinds(mv("a", "Біла Церква"))


def test_toward_district_when_the_stated_target_is_inside_it():
    assert OrangeKind.TOWARD_DISTRICT in kinds(mv("a", "Пирятин", "Бориспіль"))


def test_toward_district_when_the_stated_route_crosses_it():
    assert OrangeKind.TOWARD_DISTRICT in kinds(mv("a", "Пирятин", "Київ"))


def test_toward_is_not_claimed_for_a_route_leading_away_or_missing():
    assert OrangeKind.TOWARD_DISTRICT not in kinds(mv("a", "Бориспіль", "Пирятин"))       # leaving the district
    assert OrangeKind.TOWARD_DISTRICT not in kinds(mv("a", "Пирятин", None, status="not_stated"))
    assert OrangeKind.TOWARD_DISTRICT not in kinds(mv("a", "Чернігів", "Одеса"))
    assert OrangeKind.TOWARD_DISTRICT not in kinds(mv("a", "Пирятин", "Бориспіль", status="ambiguous"))


def test_direction_only_reports_are_accepted_by_default_and_can_be_excluded():
    heading = mv("a", "Пирятин", "Бориспіль", status="heading")
    assert OrangeKind.TOWARD_DISTRICT in kinds(heading)
    assert OrangeKind.TOWARD_DISTRICT not in kinds(heading, config=OrangeConfig(accept_heading_routes=False))


def test_far_away_threats_do_not_trigger_toward_warnings_unless_the_limit_is_raised():
    far = mv("a", "Суми", "Бориспіль")
    assert kinds(far) == set()
    assert OrangeKind.TOWARD_DISTRICT in kinds(far, config=OrangeConfig(toward_max_distance_km=300))


def test_a_stale_route_no_longer_supports_toward():
    assert OrangeKind.TOWARD_DISTRICT in kinds(mv("a", "Пирятин", "Бориспіль", age=29))
    assert OrangeKind.TOWARD_DISTRICT not in kinds(mv("a", "Пирятин", "Бориспіль", age=31))


def test_target_without_a_known_position_still_supports_toward_but_never_nearby():
    only_target = mv("a", None, "Бориспіль")
    assert kinds(only_target) == {OrangeKind.TOWARD_DISTRICT, OrangeKind.TOWARD_OBLAST}


def test_oblast_wide_report_warns_about_the_oblast_only_never_a_district():
    region_only = mv("a", "Чернігів", None, status="region", region=Region.KYIV_OBLAST)
    assert kinds(region_only) == {OrangeKind.TOWARD_OBLAST}
    result = OrangeEngine().evaluate([region_only], prefs(), Region.KYIV_OBLAST, NOW)
    assert [n.kind for n in result.notices] == [OrangeKind.TOWARD_OBLAST]
    # The report's TARGET is only an oblast, so no district of that oblast is marked. The only district marked is
    # the one where the threat was reported (Чернігів), and only as "nearby": evidence of position, not of target.
    assert {u.region for u in result.district_states} == {Region.CHERNIHIV}
    assert all(s.level == "nearby" for s in result.district_states.values())
    assert not [u for u in result.district_states if u.region is Region.KYIV_OBLAST]
    other_oblast = mv("a", "Чернігів", None, status="region", region=Region.ODESA)
    assert kinds(other_oblast) == set()


def test_thresholds_and_ages_are_configurable():
    tight = OrangeConfig(nearby_district_km=1, nearby_oblast_km=1, max_position_age_min=2)
    assert kinds(mv("a", "Пирятин"), config=tight) == set()
    assert kinds(mv("a", "Переяслав", age=3), config=tight) == set()
    assert OrangeKind.NEARBY_DISTRICT in kinds(mv("a", "Переяслав", age=1), config=tight)


def test_kyiv_city_is_a_district_of_its_own():
    assert OrangeKind.NEARBY_DISTRICT in kinds(mv("a", "Київ"), Region.KYIV_CITY, KYIV_CITY_UNIT)
    assert OrangeKind.TOWARD_DISTRICT in kinds(mv("a", "Пирятин", "Київ"), Region.KYIV_CITY, KYIV_CITY_UNIT)
    assert kinds(mv("a", "Одеса"), Region.KYIV_CITY, KYIV_CITY_UNIT) == set()           # hundreds of km away
    assert OrangeKind.TOWARD_OBLAST in kinds(mv("a", "Пирятин", "Київ"), Region.KYIV_CITY, KYIV_CITY_UNIT)


# ============================================================ the engine: which warning, how often

def run(engine, movements, at=NOW, **pref_kw):
    return engine.evaluate(movements, prefs(**pref_kw), Region.KYIV_OBLAST, at)


def test_disabled_orange_produces_nothing_and_forgets_everything():
    engine = OrangeEngine()
    result = engine.evaluate([mv("a", "Пирятин", "Бориспіль")], OrangePrefs(district_key=BORYSPIL_DISTRICT.key),
                             Region.KYIV_OBLAST, NOW)
    assert result.notices == [] and result.active == [] and result.district_states == {} and result.banner_text == ""


def test_the_most_specific_enabled_kind_wins_and_notice_wording_is_ukrainian():
    result = run(OrangeEngine(), [mv("a", "Пирятин", "Бориспіль")])
    assert [n.kind for n in result.notices] == [OrangeKind.TOWARD_DISTRICT]
    assert result.notices[0].text_uk == "Увага! Повітряна загроза рухається в бік вашого району."
    assert "Бориспільський район" in result.notices[0].detail_uk and "не офіційна" in result.notices[0].detail_uk
    texts = {k: k.text_uk for k in OrangeKind}
    assert texts[OrangeKind.NEARBY_DISTRICT] == "Увага! Повітряну загрозу виявлено поблизу вашого району."
    assert texts[OrangeKind.NEARBY_OBLAST] == "Увага! Повітряну загрозу виявлено поблизу вашої області."
    assert texts[OrangeKind.TOWARD_OBLAST] == "Увага! Повітряна загроза рухається в бік вашої області."


def test_each_warning_type_can_be_switched_off_independently():
    threat = [mv("a", "Пирятин", "Бориспіль")]
    assert [n.kind for n in run(OrangeEngine(), threat, toward_district=False).notices] == [OrangeKind.TOWARD_OBLAST]
    only_nearby = run(OrangeEngine(), threat, toward_district=False, toward_oblast=False)
    assert [n.kind for n in only_nearby.notices] == [OrangeKind.NEARBY_OBLAST]            # 27 km from the oblast
    assert run(OrangeEngine(), threat, toward_district=False, toward_oblast=False, nearby=False).notices == []
    near = [mv("a", "Переяслав")]
    assert run(OrangeEngine(), near, nearby=False).notices == []
    assert [n.kind for n in run(OrangeEngine(), near).notices] == [OrangeKind.NEARBY_DISTRICT]


def test_without_a_district_only_oblast_level_warnings_apply_to_the_primary_oblast():
    threat = [mv("a", "Переяслав", "Бориспіль")]
    result = OrangeEngine().evaluate(threat, OrangePrefs(enabled=True), Region.KYIV_OBLAST, NOW)
    assert {n.kind for n in result.notices} <= {OrangeKind.TOWARD_OBLAST, OrangeKind.NEARBY_OBLAST} and result.notices


def test_the_same_threat_and_district_is_announced_once():
    engine = OrangeEngine()
    threat = [mv("a", "Пирятин", "Бориспіль")]
    assert len(run(engine, threat).notices) == 1
    for seconds in (10, 60, 400, 3000):
        assert run(engine, threat, NOW + timedelta(seconds=seconds)).notices == []


def test_escalation_from_nearby_to_toward_is_announced_immediately():
    engine = OrangeEngine()
    assert [n.kind for n in run(engine, [mv("a", "Пирятин")]).notices] == [OrangeKind.NEARBY_OBLAST]
    later = run(engine, [mv("a", "Пирятин", "Бориспіль")], NOW + timedelta(seconds=5))
    assert [n.kind for n in later.notices] == [OrangeKind.TOWARD_DISTRICT]


def test_de_escalation_is_not_news():
    engine = OrangeEngine()
    run(engine, [mv("a", "Пирятин", "Бориспіль")])
    assert run(engine, [mv("a", "Переяслав", None, status="not_stated")], NOW + timedelta(seconds=90)).notices == []


def test_a_changed_direction_updates_the_warning_but_only_after_the_cooldown():
    engine = OrangeEngine()
    assert run(engine, [mv("a", "Пирятин", "Бориспіль")]).notices
    redirected = [mv("a", "Пирятин", "Київ")]                                            # new target, still crosses the district
    assert run(engine, redirected, NOW + timedelta(seconds=20)).notices == []             # within 60 s: wait
    again = run(engine, redirected, NOW + timedelta(seconds=90))
    assert [n.kind for n in again.notices] == [OrangeKind.TOWARD_DISTRICT]


def test_a_swarm_toward_the_same_district_is_coalesced_into_one_notification():
    engine = OrangeEngine()
    swarm = [mv(f"t{i}", "Пирятин", "Бориспіль") for i in range(5)]
    assert len(run(engine, swarm).notices) == 1
    assert len(run(engine, swarm, NOW + timedelta(seconds=30)).notices) == 0
    assert len(run(engine, swarm, NOW + timedelta(seconds=200)).notices) == 0             # the others are covered, not queued
    newcomer = swarm + [mv("t9", "Пирятин", "Бориспіль", age=0)]
    assert [n.threat_id for n in run(engine, newcomer, NOW + timedelta(seconds=210)).notices] == ["t9"]  # a genuinely new threat


def test_a_threat_that_leaves_and_comes_back_is_announced_again():
    engine = OrangeEngine()
    assert run(engine, [mv("a", "Пирятин", "Бориспіль")]).notices
    run(engine, [], NOW + timedelta(seconds=700))                                         # gone for > rearm_s
    assert run(engine, [mv("a", "Пирятин", "Бориспіль")], NOW + timedelta(seconds=800)).notices


def test_changing_the_district_starts_fresh_through_the_coordinator():
    log = []
    state = {"prefs": prefs()}
    coordinator = OrangeCoordinator(
        get_prefs=lambda: state["prefs"], get_primary_oblast=lambda: Region.KYIV_OBLAST,
        get_movements=lambda: [mv("a", "Пирятин", "Бориспіль")], is_muted=lambda: False,
        show_push=log.append, play_sound=lambda: None, clock=lambda: NOW)
    coordinator.refresh()
    coordinator.refresh()
    assert len(log) == 1
    state["prefs"] = prefs(district_key="Київська область|Броварський район")
    coordinator.refresh()
    assert len(log) == 2                                                                  # a different unit: announced again


# ============================================================ per-district state (map)

def test_districts_get_their_own_states_and_the_oblast_is_not_copied_to_all_of_them():
    result = run(OrangeEngine(), [mv("a", "Пирятин", "Бориспіль")])
    states = result.district_states
    assert states[BORYSPIL_DISTRICT].level == "toward"
    oblast_districts = geo.districts_of(Region.KYIV_OBLAST)
    marked = [u for u in oblast_districts if u in states]
    assert 0 < len(marked) < len(oblast_districts)                                        # NOT every district of the oblast
    assert all(s.threat_ids == ("a",) for s in states.values())


def test_toward_outranks_nearby_in_a_districts_state_and_unrelated_districts_stay_clear():
    result = run(OrangeEngine(), [mv("a", "Переяслав"), mv("b", "Пирятин", "Бориспіль")])
    assert result.district_states[BORYSPIL_DISTRICT].level == "toward"
    assert set(result.district_states[BORYSPIL_DISTRICT].threat_ids) == {"a", "b"}
    assert geo.district_from_key("Одеська область|Одеський район") not in result.district_states


def test_unconfirmed_threats_mark_no_district():
    assert run(OrangeEngine(), [mv("a", None, None, status="ambiguous")]).district_states == {}


# ============================================================ delivery and independence from official alerts

def make_coordinator(movements, *, muted=False, **pref_kw):
    out = dict(push=[], sound=[], voice=[], banner=[], states=[])
    state = {"prefs": prefs(**pref_kw), "movements": movements, "muted": muted}
    coordinator = OrangeCoordinator(
        get_prefs=lambda: state["prefs"], get_primary_oblast=lambda: Region.KYIV_OBLAST,
        get_movements=lambda: state["movements"], is_muted=lambda: state["muted"],
        show_push=out["push"].append, play_sound=lambda: out["sound"].append(1), speak=out["voice"].append,
        set_banner=out["banner"].append, set_district_states=out["states"].append, clock=lambda: NOW)
    return coordinator, out, state


def test_delivery_channels_follow_the_user_choices():
    coordinator, out, _ = make_coordinator([mv("a", "Пирятин", "Бориспіль")], voice=True)
    coordinator.refresh()
    assert len(out["push"]) == 1 and out["sound"] == [1] and len(out["voice"]) == 1
    coordinator, out, _ = make_coordinator([mv("a", "Пирятин", "Бориспіль")], push=False, sound=False)
    coordinator.refresh()
    assert out["push"] == [] and out["sound"] == [] and out["voice"] == [] and out["banner"][-1] == ""


def test_banner_shows_while_active_and_clears_when_the_threat_goes_stale():
    coordinator, out, state = make_coordinator([mv("a", "Пирятин", "Бориспіль")])
    coordinator.refresh()
    assert out["banner"][-1].startswith("Помаранчевий рівень") and "вашого району" in out["banner"][-1]
    state["movements"] = []
    coordinator.refresh()
    assert out["banner"][-1] == "" and out["states"][-1] == {}


def test_muting_notifications_silences_delivery_but_not_the_banner_or_the_map():
    coordinator, out, _ = make_coordinator([mv("a", "Пирятин", "Бориспіль")], muted=True)
    coordinator.refresh()
    assert out["push"] == [] and out["sound"] == []
    assert out["banner"][-1] and out["states"][-1]


def test_disabling_orange_clears_the_banner_and_map_and_delivers_nothing():
    coordinator, out, state = make_coordinator([mv("a", "Пирятин", "Бориспіль")])
    coordinator.refresh()
    state["prefs"] = dataclasses.replace(state["prefs"], enabled=False)
    out["push"].clear()
    coordinator.refresh()
    assert out["banner"][-1] == "" and out["states"][-1] == {} and out["push"] == []


def test_the_periodic_tick_respects_its_interval_and_a_failure_never_escapes():
    coordinator, out, state = make_coordinator([mv("a", "Пирятин", "Бориспіль")])
    assert coordinator.refresh_if_due() is not None
    assert coordinator.refresh_if_due() is None                                          # too soon
    state["movements"] = None                                                            # a broken source
    coordinator.refresh()                                                                # must not raise


def test_orange_never_touches_the_official_alert_path():
    """Structural guarantee: no Orange module imports or calls the red-alert code, or reads the alert settings."""
    import inspect

    import app.models.orange_prefs as m_prefs
    import app.services.district_geo as m_geo
    import app.services.orange_coordinator as m_coord
    import app.services.orange_warning as m_warn

    for module in (m_prefs, m_geo, m_coord, m_warn):
        source = inspect.getsource(module)
        assert "alert_service" not in source and "on_region_alert" not in source and "region_alert" not in source
        assert "notifications_enabled" not in source      # the bell reaches Orange only through the ``is_muted`` callback


def test_official_alert_settings_are_not_changed_by_any_orange_setting():
    base = AppSettings.default()
    toggled = dataclasses.replace(base, orange_prefs=prefs(push=False, sound=False))
    for name in ("notifications_enabled", "vibration_enabled", "risk_change_alerts_enabled", "selected_region",
                 "watched_regions"):
        assert getattr(toggled, name) == getattr(base, name)


# ============================================================ UI: settings card, map layer, banner

def _walk(control):
    stack, seen = [control], []
    while stack:
        c = stack.pop()
        seen.append(c)
        for attr in ("content", "controls"):
            sub = getattr(c, attr, None)
            if sub is not None:
                stack.extend(sub if isinstance(sub, list) else [sub])
    return seen


def test_settings_card_edits_every_preference_and_reports_each_change():
    from app.ui.components.orange_settings import OrangeSettingsCard

    got = []
    card = OrangeSettingsCard(on_changed=got.append)
    assert card.prefs == OrangePrefs() and card._nearby.disabled and card._push.disabled      # off: dependents locked
    card._enabled.value = True
    card._handle_switch(None)
    assert got[-1].enabled and not card._nearby.disabled and not card._push.disabled
    for switch, field in ((card._nearby, "nearby"), (card._toward_district, "toward_district"),
                          (card._toward_oblast, "toward_oblast"), (card._push, "push"), (card._sound, "sound")):
        switch.disabled = False
        switch.value = False
        card._handle_switch(None)
        assert getattr(got[-1], field) is False


def test_district_picker_is_a_button_and_dialog_not_a_dropdown_and_is_two_steps():
    from app.ui.components.orange_settings import OrangeSettingsCard

    got = []
    card = OrangeSettingsCard(on_changed=got.append)
    assert not [c for c in _walk(card) if isinstance(c, ft.Dropdown)]                     # the app's convention
    assert card._district_button.text == "Обрати район" and not card._clear_district_button.visible
    card._open_picker(None)
    title, rows = card._picker_step
    assert title == "Оберіть область" and len(rows) == len(list(Region))
    card.choose_oblast(Region.KYIV_OBLAST)                                                # step 2: its raions
    title, rows = card._picker_step
    names = [r.text for r in rows[1:]]
    assert "Київська область" in title and rows[0].text == "← Інша область"
    assert len(names) == 7 and "Бориспільський район" in names and "Білоцерківський район" in names
    assert got == []                                                                       # nothing saved until a district is chosen
    card.choose_district(BORYSPIL_DISTRICT.key)
    assert got[-1].district_key == BORYSPIL_DISTRICT.key
    assert card._district_button.text == "Район: Бориспільський район" and card._clear_district_button.visible
    assert "Бориспільський район" in card._scope_hint.value
    card.choose_district("")
    assert got[-1].district_key == "" and card._district_button.text == "Обрати район"


def test_city_units_are_chosen_in_one_step_and_junk_keys_clear_the_district():
    from app.ui.components.orange_settings import OrangeSettingsCard

    got = []
    card = OrangeSettingsCard(on_changed=got.append)
    card.choose_oblast(Region.KYIV_CITY)
    assert got[-1].district_key == KYIV_CITY_UNIT.key
    card.choose_oblast(Region.SEVASTOPOL)
    assert got[-1].district_key == "м. Севастополь|м. Севастополь"
    card.choose_district("Київська область|Нема такого району")
    assert got[-1].district_key == ""


def test_voice_is_not_offered_as_working_when_no_speech_engine_exists():
    from app.ui.components.orange_settings import VOICE_UNAVAILABLE_UK, OrangeSettingsCard

    card = OrangeSettingsCard()
    card.set_prefs(prefs(voice=True))
    assert card._voice.disabled and card._voice.value is False                            # a stored True is not shown as working
    assert any(isinstance(c, ft.Text) and c.value == VOICE_UNAVAILABLE_UK for c in _walk(card))
    enabled_card = OrangeSettingsCard(voice_available=True)
    enabled_card.set_prefs(prefs(voice=True))
    assert not enabled_card._voice.disabled and enabled_card._voice.value is True          # when an engine exists it works


def test_settings_view_saves_and_restores_orange_prefs_and_card_states_it_is_not_an_official_alert():
    from app.ui.views.settings_view import SettingsView

    saved = []
    view = SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_orange_prefs_changed=saved.append)
    view._orange_card._enabled.value = True
    view._orange_card._handle_switch(None)
    assert saved and saved[-1].enabled
    restored = SettingsView(on_save=lambda s: None, on_reset=lambda: None)
    restored.set_settings(dataclasses.replace(AppSettings.default(), orange_prefs=prefs(district_key=KYIV_CITY_UNIT.key)))
    assert restored.orange_prefs.district_key == KYIV_CITY_UNIT.key
    assert restored._build_settings_from_form().orange_prefs.district_key == KYIV_CITY_UNIT.key
    text = " ".join(c.value for c in _walk(view._orange_card) if isinstance(c, ft.Text) and isinstance(c.value, str))
    assert "а не офіційна повітряна тривога" in text and "Червоні тривоги" in text


def test_map_draws_orange_districts_in_every_mode_and_clears_them():
    from app.ui.components.movement_map import MapMode, MovementMap

    m = MovementMap(fullscreen=True)
    m.set_viewport(360, 740)
    base = len(m._canvas.shapes)
    m.set_orange_districts({(Region.KYIV_OBLAST, "Бориспільський район"): "toward"})
    assert len(m._canvas.shapes) == base + 2                                              # fill + outline
    m.set_orange_districts({(Region.KYIV_OBLAST, "Бориспільський район"): "toward", (Region.KYIV_CITY, "м. Київ"): "nearby"})
    assert len(m._canvas.shapes) == base + 4                                              # the city unit is drawn too
    m.set_overview(True)
    assert len(m._canvas.shapes) == base + 4
    m.set_map_mode(MapMode.SATELLITE)
    m.set_orange_districts({})
    assert len(m._canvas.shapes) <= base


def test_movement_view_forwards_orange_states_to_both_maps():
    from app.ui.views.movement_view import MovementView

    view = MovementView(on_open_fullscreen=lambda: None)
    view.set_orange_districts({(Region.KYIV_OBLAST, "Бориспільський район"): "nearby"})
    full = view.build_fullscreen_map(lambda: None)                                        # built later: still receives them
    assert full._orange_districts == view.movement_map._orange_districts != {}
    view.set_orange_districts({})
    assert full._orange_districts == {} == view.movement_map._orange_districts


def test_home_banner_is_informational_and_does_not_change_the_red_green_indicators():
    from app.ui.components.threat_card import ThreatCard

    card = ThreatCard()
    before = (card._square.bgcolor, card._threat_square.bgcolor, card._status_text.value)
    card.set_orange_notice("Помаранчевий рівень — загроза наближається: тест")
    assert card._orange_banner.visible and "тест" in card._orange_banner.content.value
    assert (card._square.bgcolor, card._threat_square.bgcolor, card._status_text.value) == before
    card.set_orange_notice("")
    assert not card._orange_banner.visible


def test_evaluating_many_threats_is_fast_enough_for_a_refresh_every_few_seconds():
    movements = [mv(f"t{i}", "Пирятин" if i % 2 else "Чернігів", "Бориспіль" if i % 3 else "Київ") for i in range(40)]
    start = time.perf_counter()
    OrangeEngine().evaluate(movements, prefs(), Region.KYIV_OBLAST, NOW)
    assert time.perf_counter() - start < 5.0


# ---- map layer is geographically localized (Shahed "Бориспіль → Вороньків → Кийлів" regression) ----

def test_shahed_route_inside_one_raion_paints_only_that_raion():
    """Both endpoints are in Бориспільський район (Кийлів is ~0.5 km from the Обухівський border). The map must
    not paint the neighbouring raions, Kyiv City, or the rest of the oblast."""
    result = run(OrangeEngine(), [mv("a", "Бориспіль", "Кийлів")])
    assert set(result.district_states) == {BORYSPIL_DISTRICT}
    assert result.district_states[BORYSPIL_DISTRICT].level == "toward"


def test_threat_that_moves_to_another_district_moves_the_paint():
    engine = OrangeEngine()
    first = run(engine, [mv("a", "Бориспіль")])
    assert set(first.district_states) == {BORYSPIL_DISTRICT}
    second = run(engine, [mv("a", "Біла Церква")])                   # same threat, now in Білоцерківський район
    assert set(second.district_states) == {geo.district_from_key("Київська область|Білоцерківський район")}


def test_expired_threat_leaves_no_paint():
    assert run(OrangeEngine(), []).district_states == {}


def test_missile_heading_for_kyiv_city_paints_the_city_unit_only():
    result = run(OrangeEngine(), [mv("m", None, "Київ")])
    assert {u.name for u in result.district_states} == {"м. Київ"}
