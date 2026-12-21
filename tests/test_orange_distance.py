"""User-selectable Orange reaction distance. Isolated synthetic threats only; nothing is sent anywhere."""
import dataclasses
import math
from datetime import datetime, timedelta

import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.orange_prefs import DISTANCE_CHOICES_KM, OrangePrefs
from app.models.settings_models import AppSettings
from app.services import district_geo as geo
from app.services.notification_dispatcher import NotificationDispatcher
from app.services.orange_coordinator import OrangeCoordinator
from app.services.orange_warning import OrangeEngine, OrangeKind
from app.ukraine_geo import bearing_and_distance_km, project_lat_lon, unproject_to_lat_lon

NOW = datetime(2026, 12, 21, 12, 0)
BORYSPIL = next(d for d in geo.districts_of(Region.KYIV_OBLAST) if d.name.startswith("Бориспіль"))
RINGS = geo.rings_of(BORYSPIL)


def east_of(km, rings=RINGS):
    """A point due east of the outline, ``km`` from its nearest boundary (found by bisection)."""
    east = max((p for r in rings for p in r), key=lambda p: p[0])
    lat, lon = unproject_to_lat_lon(east)
    lo, hi = 0.0, 8.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if geo.geodesic_distance_km(project_lat_lon(lat, lon + mid), rings) < km:
            lo = mid
        else:
            hi = mid
    return project_lat_lon(lat, lon + hi)


def inside_point(rings=RINGS):
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    for i in range(1, 20):
        for j in range(1, 20):
            p = (min(xs) + (max(xs) - min(xs)) * i / 20, min(ys) + (max(ys) - min(ys)) * j / 20)
            if geo.inside(p, rings):
                return p
    raise AssertionError("no inside point")


def threat(tid, origin, dest=None, history=(), age=1.0):
    return ThreatMovement(
        id=tid, threat_type=ThreatType.SHAHED, channel_username="test", received_at=NOW - timedelta(minutes=age),
        text="TEST", origin_point=origin, destination_point=dest, position_history=list(history),
        target_status="explicit" if dest else "not_stated")


def prefs(km=30, district=BORYSPIL.key, **kw):
    return OrangePrefs(enabled=True, district_key=district, distance_km=km, **kw)


def run(movements, p, engine=None, oblast=Region.KYIV_OBLAST, now=NOW, watched=()):
    return (engine or OrangeEngine()).evaluate(movements, p, oblast, now, watched=watched)


def toward_in(km, tid="a"):
    return threat(tid, east_of(km), inside_point())


def away(km, tid="b"):
    return threat(tid, east_of(km), east_of(km + 40))


@pytest.mark.parametrize("distance, limit, warned", [(60, 30, False), (25, 30, True), (25, 50, True),
                                                     (60, 75, True), (25, 20, False)])
def test_threshold_gates_an_approaching_target(distance, limit, warned):
    result = run([toward_in(distance)], prefs(limit))
    assert bool(result.notices) is warned
    if warned:
        assert result.notices[0].kind is OrangeKind.TOWARD_DISTRICT
        assert result.district_states[BORYSPIL].level == "toward"


@pytest.mark.parametrize("distance", [5, 25])
def test_target_moving_away_is_not_warned(distance):
    result = run([away(distance)], prefs(30))
    assert not result.notices and not result.active


def test_history_alone_decides_direction_when_no_route_is_stated():
    closing = threat("c", east_of(25), history=[east_of(40)])
    receding = threat("r", east_of(10), history=[east_of(5)])
    assert run([closing], prefs(30)).notices[0].kind is OrangeKind.TOWARD_DISTRICT
    assert not run([receding], prefs(30)).active


def test_unknown_direction_never_claims_approach():
    assert not run([threat("u", east_of(25))], prefs(30)).active      # beyond the standard 15 km
    assert run([threat("u", east_of(10))], prefs(30)).notices[0].kind is OrangeKind.NEARBY_DISTRICT


def test_a_route_that_crosses_and_continues_beyond_counts():
    lat, lon = unproject_to_lat_lon(inside_point())
    far_west = project_lat_lon(lat, lon - 3.0)
    start = east_of(20)
    crossing = threat("x", start, far_west)
    assert geo.segment_distance_to_rings_km(start, far_west, RINGS) == 0.0
    assert run([crossing], prefs(30)).notices[0].kind is OrangeKind.TOWARD_DISTRICT


def test_target_already_inside_is_active():
    result = run([threat("i", inside_point())], prefs(10))
    assert result.notices[0].kind is OrangeKind.NEARBY_DISTRICT


def test_district_selection_measures_to_the_district_and_oblast_selection_to_the_oblast():
    # Inside Kyiv Oblast (or close to it) but far from Boryspil district.
    lat, lon = unproject_to_lat_lon(inside_point())
    point = project_lat_lon(lat, lon - 1.3)
    assert geo.geodesic_distance_km(point, RINGS) > 30
    assert geo.geodesic_distance_km(point, geo.region_rings(Region.KYIV_OBLAST)) < 30
    moving = threat("d", point, inside_point())
    assert not run([moving], prefs(30), watched=[Region.KYIV_OBLAST]).active
    oblast_only = run([moving], prefs(30, district=""), watched=[Region.KYIV_OBLAST])
    assert oblast_only.active


def test_destination_only_report_keeps_the_standard_behaviour():
    m = threat("n", None, inside_point())
    assert run([m], prefs(10)).notices and run([m], prefs(0)).notices


def test_standard_setting_is_the_previous_behaviour():
    assert OrangePrefs().distance_km == 0
    assert run([toward_in(60)], prefs(0)).notices                      # toward: up to 150 km as before
    assert run([threat("u", east_of(10))], prefs(0)).notices
    assert run([away(10)], prefs(0)).notices                           # "detected nearby", as before


def test_two_devices_are_independent():
    cherkasy = geo.region_rings(Region.CHERKASY)
    target = threat("k", east_of(40, cherkasy), inside_point(cherkasy))
    a = run([target], prefs(30, district=""), oblast=Region.KYIV_OBLAST)
    b = run([target], prefs(50, district=""), oblast=Region.CHERKASY)
    assert b.notices and b.notices[0].kind is OrangeKind.TOWARD_OBLAST
    assert not any(n.scope == Region.KYIV_OBLAST.value and "Черкас" in n.detail_uk for n in a.notices)
    assert not run([target], prefs(30, district=""), oblast=Region.CHERKASY).active


def test_targets_are_independent_and_destroying_one_keeps_the_other():
    engine = OrangeEngine()
    a, b = toward_in(20, "a"), away(25, "b")
    assert [m for _, m in run([a, b], prefs(30), engine).active] == ["a"]
    second = toward_in(22, "c")
    assert len(run([a, b, second], prefs(30), engine).active) == 2
    a.destroyed_at = NOW
    assert [m for _, m in run([a, b, second], prefs(30), engine).active] == ["c"]


def test_crossing_the_threshold_notifies_once_and_clears_when_it_leaves():
    engine = OrangeEngine()
    step = lambda m, s: run([m], prefs(30), engine, now=NOW + timedelta(seconds=s))
    assert not step(toward_in(45), 0).notices
    assert len(step(toward_in(28), 20).notices) == 1
    assert not step(toward_in(18), 40).notices
    gone = step(away(25, "a"), 60)
    assert not gone.active and BORYSPIL not in gone.district_states and gone.banner_text == ""


@pytest.mark.parametrize("km", DISTANCE_CHOICES_KM)
def test_setting_survives_a_restart(km):
    stored = dataclasses.replace(AppSettings.default(), orange_prefs=prefs(km)).to_dict()
    assert AppSettings.from_dict(stored).orange_prefs.distance_km == km


@pytest.mark.parametrize("bad", [None, "30", 30.0, True, 31, -10])
def test_damaged_or_old_value_becomes_standard(bad):
    assert OrangePrefs.from_dict({"distance_km": bad}).distance_km == 0


@pytest.mark.parametrize("region", [Region.KYIV_OBLAST, Region.CHERKASY, Region.LVIV, Region.KHERSON])
def test_geodesic_distance_matches_brute_force(region):
    rings = geo.region_rings(region)
    lat, lon = unproject_to_lat_lon(max((p for r in rings for p in r), key=lambda p: p[0]))
    for dlat, dlon in ((0, 0.4), (0.3, 0.8), (-0.5, 1.2)):
        here = (lat + dlat, lon + dlon)
        brute = min(
            bearing_and_distance_km(here, unproject_to_lat_lon(
                (a[0] + (b[0] - a[0]) * i / 200, a[1] + (b[1] - a[1]) * i / 200)))[1]
            for ring in rings for a, b in zip(ring, ring[1:] + ring[:1]) for i in range(201))
        point = project_lat_lon(*here)
        if not geo.inside(point, rings):
            assert math.isclose(geo.geodesic_distance_km(point, rings), brute, rel_tol=0.005, abs_tol=0.1)


def test_delivery_posts_a_system_notification_per_threat_and_speaks_once():
    posted, spoken, toasts, buzz = [], [], [], []

    class Fx:
        def system_notify(self, title, text, **kw):
            posted.append(kw)
            return True

    settings = AppSettings.default()
    dispatcher = NotificationDispatcher.__new__(NotificationDispatcher)
    dispatcher._fx, dispatcher._log = Fx(), lambda m: None
    dispatcher._get_settings = lambda: settings
    dispatcher._critical_ready = lambda: False
    moves, maps = [toward_in(20, "a"), toward_in(25, "c")], []
    engine = OrangeEngine()
    engine.config = dataclasses.replace(engine.config, cooldown_s=0.0)
    coordinator = OrangeCoordinator(
        get_prefs=lambda: prefs(30, voice=True), get_primary_oblast=lambda: Region.KYIV_OBLAST,
        get_movements=lambda: moves, is_muted=lambda: False, show_push=toasts.append,
        play_sound=lambda: buzz.append(1), speak=spoken.append, set_district_states=maps.append,
        system_notify=dispatcher.orange_notify, engine=engine, clock=lambda: NOW)
    coordinator.refresh()
    coordinator.refresh()
    assert len(posted) == 2 and len({p["notification_id"] for p in posted}) == 2
    assert all(p["critical"] is False and 7300 <= p["notification_id"] < 8300 for p in posted)
    assert len(spoken) == 2 and not toasts and not buzz
    assert maps[-1][(BORYSPIL.region, BORYSPIL.name)] == "toward"     # crossed raions are painted too, as before


def test_settings_card_saves_the_choice_and_other_switches_keep_it():
    from app.ui.components.orange_settings import DISTANCE_STANDARD_UK, OrangeSettingsCard

    saved = []
    card = OrangeSettingsCard(on_changed=saved.append)
    card.set_prefs(prefs(0))
    assert card._distance_button.text == DISTANCE_STANDARD_UK
    card.choose_distance(50)
    assert saved[-1].distance_km == 50 and card._distance_button.text == "50 км"
    card._handle_switch(None)
    card.choose_district("")
    assert saved[-1].distance_km == 50
