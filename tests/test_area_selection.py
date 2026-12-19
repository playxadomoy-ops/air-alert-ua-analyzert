"""Searching and selecting oblasts/districts in Settings, and what that does to Orange warnings."""
from datetime import datetime, timedelta

import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.orange_prefs import OrangePrefs
from app.models.settings_models import AppSettings
from app.services import area_search
from app.services.orange_coordinator import OrangeCoordinator
from app.services.orange_warning import OrangeEngine
from app.ui.views.settings_view import SettingsView
from app.ukraine_geo import project_lat_lon

NOW = datetime(2026, 12, 8, 12, 0, 0)
BROVARY = "Київська область|Броварський район"
BORYSPIL = "Київська область|Бориспільський район"
KHARKIV = "Харківська область|Харківський район"
AT_BROVARY, AT_BORYSPIL, AT_KHARKIV = (50.511, 30.790), (50.352, 30.955), (49.99, 36.23)


def mv(ident="a", at=AT_BROVARY):
    return ThreatMovement(id=ident, threat_type=ThreatType.SHAHED, channel_username="@c", received_at=NOW,
                          text="t", origin_name="x", origin_point=project_lat_lon(*at))


def run(watched=(), keys=(), movements=None, engine=None, now=NOW, **prefs):
    return (engine or OrangeEngine()).evaluate(
        movements or [mv()], OrangePrefs(enabled=True, district_keys=tuple(keys), **prefs),
        Region("Львівська область"), now, watched=[Region(v) for v in watched])


@pytest.mark.parametrize("query, label", [
    ("Київська область", "Область · Київська область"),
    ("Броварський район", "Район · Броварський район (Київська область)"),
    ("  бровар ", "Район · Броварський район (Київська область)"),
    ("КИЇВ обл", "Область · Київська область"),
])
def test_search_finds_full_and_partial_ukrainian_names(query, label):
    assert label in [a.label_uk for a in area_search.search(query)]


def test_search_empty_and_unknown():
    assert area_search.search("  ") == [] and area_search.search("qwerty") == []


def test_oblast_selection_covers_a_threat_anywhere_in_it():
    for at in (AT_BROVARY, AT_BORYSPIL):
        result = run(["Київська область"], movements=[mv(at=at)])
        assert len(result.notices) == 1 and "Київська область" in result.notices[0].detail_uk


def test_district_selection_matches_that_district_only():
    assert [n.scope for n in run(keys=[BROVARY]).notices] == [BROVARY]
    assert run(keys=[KHARKIV]).notices == []


def test_several_oblasts_and_districts_at_once():
    result = run(["Харківська область"], [BROVARY], [mv("a"), mv("b", AT_KHARKIV)])
    assert sorted(n.threat_id for n in result.notices) == ["a", "b"]


def test_oblast_plus_its_districts_gives_one_notice_and_no_late_copy():
    engine = OrangeEngine()
    first = run(["Київська область"], [BROVARY, BORYSPIL], engine=engine)
    assert len(first.notices) == 1 and first.notices[0].kind.value == "nearby_district"
    assert run(["Київська область"], [BROVARY, BORYSPIL], engine=engine, now=NOW + timedelta(seconds=200)).notices == []


def test_nothing_selected_falls_back_to_the_primary_oblast():
    assert OrangeEngine.scope_of(OrangePrefs(), Region("Київська область")) == ([Region("Київська область")], [])


def test_changing_the_selection_does_not_repeat_what_was_announced():
    state = {"watched": [Region("Київська область")]}
    sent = []
    c = OrangeCoordinator(
        get_prefs=lambda: OrangePrefs(enabled=True), get_primary_oblast=lambda: None, get_movements=lambda: [mv()],
        is_muted=lambda: False, show_push=sent.append, play_sound=lambda: None, clock=lambda: NOW,
        get_watched_oblasts=lambda: state["watched"])
    c.refresh()
    state["watched"] = state["watched"] + [Region("Харківська область")]
    c.refresh()
    assert len(sent) == 1


def test_old_settings_load_unchanged_and_new_selection_roundtrips():
    old = AppSettings.from_dict({"watched_regions": ["Київська область"],
                                 "orange_prefs": {"enabled": True, "district_key": BORYSPIL}})
    assert old.watched_regions == ["Київська область"]
    assert old.orange_prefs.district_key == BORYSPIL and old.orange_prefs.district_keys == ()
    import json
    new = AppSettings.from_dict(json.loads(json.dumps(
        AppSettings(orange_prefs=OrangePrefs(district_keys=(BROVARY, "bad"))).to_dict())))
    assert new.orange_prefs.district_keys == (BROVARY,)


def test_settings_screen_selects_removes_and_saves():
    saved_prefs, saved_regions = [], []
    view = SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_orange_prefs_changed=saved_prefs.append,
                        on_watched_regions_changed=saved_regions.append)
    view.set_settings(AppSettings(orange_prefs=OrangePrefs(district_key=BORYSPIL)))
    areas = view._areas
    assert areas.district_boxes[BORYSPIL].value

    areas.search_field.value = "Броварський"
    areas.show_results()
    areas.toggle_district(BROVARY, True)
    assert saved_prefs[-1].district_keys == (BROVARY,) and saved_prefs[-1].district_key == BORYSPIL
    assert areas.results.controls[0].value and areas.district_boxes[BROVARY].value
    assert len(areas.selected.controls) == 2
    assert view._build_settings_from_form().orange_prefs == saved_prefs[-1]

    areas.selected.controls[0].on_delete(None)               # remove the own district with its chip
    assert saved_prefs[-1].all_district_keys == (BROVARY,)

    areas.search_field.value = "Київська область"
    areas.show_results()
    box = areas.results.controls[0]
    box.value = True
    box.on_change(type("E", (), {"control": box})())
    assert saved_regions[-1] == {Region("Київська область")}
    assert view._region_checkboxes[Region("Київська область")].value
