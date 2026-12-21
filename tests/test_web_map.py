"""The WebView map, Python side: what is sent to the page and what its messages do. The page itself is exercised in a
browser, not here; none of these tests say anything about frame rate on a phone."""
from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.ui_prefs import UiPrefs
from app.ui.components.web_map import PAGE_PATH, MapMode, ThreatMap
from app.ui.views import fullscreen_map_view
from app.ui.views.movement_view import MovementView
from app.ukraine_geo import project_lat_lon_exact

KYIV = project_lat_lon_exact(50.45, 30.52)
LVIV = (49.84, 24.03)


def movement(i="m1", origin=KYIV, dest=None, **kw):
    now = datetime.now()
    return ThreatMovement(id=i, threat_type=ThreatType.SHAHED, channel_username="@c", received_at=now, text="t",
                          first_seen_at=now, origin_point=origin, destination_point=dest, **kw)


def ready(m: ThreatMap) -> list[dict]:
    """Pretend the page is mounted and loaded; returns the list that collects every apply() payload."""
    sent: list[dict] = []
    web = MagicMock()
    web.run_javascript = lambda js: sent.append(json.loads(js[len("window.AirMap.apply("):-2]))
    m.webview = web
    say(m, t="ready")
    return sent


def say(m: ThreatMap, **message):
    m._handle_console(SimpleNamespace(message="AAMAP:" + json.dumps(message)))


def test_page_and_every_file_it_loads_are_bundled():
    root = PAGE_PATH.parent
    for name in ("index.html", "map.js", "map.css", "maplibre-gl.js", "maplibre-gl.css",
                 "data/base.js", "data/villages.js", "data/icons.js"):
        assert (root / name).stat().st_size > 0, name


def test_state_is_sent_only_when_it_changes():
    m = ThreatMap(fullscreen=True)
    sent = ready(m)
    m.update_movements([movement()])
    n = len(sent)
    m.update_movements([movement()])
    say(m, t="camera", lng=30, lat=50, zoom=7)
    m.resume()
    assert len(sent) == n


def test_suspended_map_sends_once_on_resume():
    m = ThreatMap(fullscreen=True)
    sent = ready(m)
    m.suspend()
    m.update_movements([movement()])
    m.set_map_mode(MapMode.TACTICAL)
    assert len(sent) == 1
    m.resume()
    assert len(sent) == 2 and sent[-1]["mode"] == "tactical" and len(sent[-1]["movements"]) == 1


def test_movement_payload_direction_colour_and_labels():
    m = ThreatMap(fullscreen=True)
    m.update_movements([movement(dest=project_lat_lon_exact(49.23, 28.47), origin_name="Київ",
                                 destination_name="Вінниця", group_count=2),
                        movement("m2", origin=None, dest=KYIV, destination_name="Київ"),
                        movement("m3", origin=None)])
    route, point = m.state()["movements"]                                       # nothing for the unlocated one
    assert route["from"] == pytest.approx([30.52, 50.45], abs=1e-3) and route["to"][1] == pytest.approx(49.23, abs=1e-3)
    assert (route["count"], route["fromName"], route["toName"]) == (2, "Київ", "Вінниця")
    assert route["color"] and point["to"] is None and point["fromName"] == "Київ"
    assert m.state()["corridor"]                                                # settlements along the route


def test_tap_priority_and_selection_gate():
    got, regions, districts = [], [], []
    m = ThreatMap(fullscreen=True, on_movement_tap=got.append, on_region_tap=regions.append,
                  on_district_tap=lambda r, n: districts.append((r, n)))
    target = movement()
    m.update_movements([target])
    say(m, t="tap", lat=50.45, lon=30.52, id="m1")
    assert got == [target]
    m.set_selected_regions({Region.KYIV_OBLAST})
    say(m, t="tap", lat=LVIV[0], lon=LVIV[1], id=None)
    assert not regions and not districts                                        # outside the selection
    say(m, t="tap", lat=50.35, lon=30.95, id=None)                              # Boryspil
    assert districts == [(Region.KYIV_OBLAST, "Бориспільський район")]
    m.set_overview(True)
    say(m, t="tap", lat=LVIV[0], lon=LVIV[1], id=None)
    assert regions == [Region.LVIV]


def test_card_ignores_taps_and_camera_but_opens_fullscreen():
    opened, got = [], []
    m = ThreatMap(on_open_fullscreen=lambda: opened.append(1), on_movement_tap=got.append)
    say(m, t="tap", lat=50.45, lon=30.52, id="m1")
    say(m, t="camera", lng=30, lat=50, zoom=9)
    say(m, t="open")
    assert opened == [1] and not got and m.state()["camera"] is None and m.state()["fullscreen"] is False


def test_bad_messages_are_ignored():
    m = ThreatMap(fullscreen=True)
    for text in ("hello", "AAMAP:{", "AAMAP:{}", 'AAMAP:{"t":"tap"}', None):
        m._handle_console(SimpleNamespace(message=text))


def test_camera_survives_reopening_and_is_dropped_when_the_default_view_changes():
    m = ThreatMap(fullscreen=True)
    say(m, t="camera", lng=30.5, lat=50.4, zoom=8.5)
    assert ready(m)[-1]["camera"] == [30.5, 50.4, 8.5]
    m.set_map_mode(MapMode.SATELLITE)
    assert m.state()["camera"] == [30.5, 50.4, 8.5]
    m.set_overview(True)
    assert m.state()["camera"] is None


def test_orange_and_preferences_reach_the_page():
    m = ThreatMap(fullscreen=True)
    m.set_orange_districts({(Region.KYIV_OBLAST, "Бориспільський район"): "toward"})
    m.set_ui_prefs(UiPrefs(text_size_percent=120))
    state = m.state()
    assert state["orange"] == [{"k": f"{Region.KYIV_OBLAST.value}|Бориспільський район", "strong": True}]
    assert state["textScale"] == 1.2


def test_javascript_is_enabled_before_the_local_page_is_loaded():
    m = ThreatMap()
    calls = []

    class Web:
        def __setattr__(self, name, value):
            calls.append((name, value))

        def load_file(self, path):
            calls.append(("load_file", path))

    m.webview = Web()
    m._handle_page_ended(SimpleNamespace(data="about:blank"))
    assert calls == [("enable_javascript", True), ("load_file", str(PAGE_PATH))]
    m._handle_page_ended(SimpleNamespace(data="file:///x/index.html"))
    assert len(calls) == 2


def test_unsupported_platform_shows_a_notice_and_no_map(monkeypatch):
    monkeypatch.setattr(ft.Control, "update", lambda self: None)
    m = ThreatMap()
    monkeypatch.setattr(ThreatMap, "page", property(lambda self: SimpleNamespace(
        platform=ft.PagePlatform.LINUX, width=360)), raising=False)
    m.did_mount()
    assert m.webview is None and isinstance(m._frame.content, ft.Text)


def test_fullscreen_round_trip():
    view = MovementView(on_open_fullscreen=lambda: None)
    page = MagicMock()
    page.width, page.height, page.media, page.views = 360.0, 740.0, None, [ft.View()]
    assert fullscreen_map_view.open_fullscreen_map(page, view)
    fm = view.fullscreen_map
    assert view.movement_map._suspended and not fm._suspended
    fm.set_map_mode(MapMode.SATELLITE)
    assert fullscreen_map_view.close_fullscreen_map(page, view)
    assert view.movement_map.map_mode is MapMode.SATELLITE and not view.movement_map._suspended and fm._suspended


# --- focus button: what Python tells the page ---------------------------------------------------------------------

BORYSPIL = "Київська область|Бориспільський район"


def test_focus_target_is_none_without_a_selection_and_carries_real_ids():
    m = ThreatMap(fullscreen=True)
    assert m.focus_target() is None and m.state()["focus"] is None
    m.set_selected_regions({Region.KYIV_OBLAST})
    assert m.state()["focus"] == {"kind": "oblast", "ids": ["Київська область"]}
    m.set_selected_districts([BORYSPIL])
    assert m.state()["focus"] == {"kind": "district", "ids": [BORYSPIL]}


def test_focus_target_follows_the_most_recent_change_and_falls_back():
    m = ThreatMap(fullscreen=True)
    m.set_selected_regions({Region.KYIV_OBLAST})
    m.set_selected_districts([BORYSPIL])
    assert m.focus_target()["kind"] == "district"
    m.set_selected_regions({Region.KYIV_OBLAST, Region.LVIV})          # the oblast selection changed last
    assert m.focus_target() == {"kind": "oblast", "ids": ["Київська область", "Львівська область"]}
    m.set_selected_regions(set())                                      # nothing left of that kind: the other one
    assert m.focus_target() == {"kind": "district", "ids": [BORYSPIL]}
    m.set_selected_districts([])
    assert m.focus_target() is None


def test_unknown_district_keys_are_ignored():
    m = ThreatMap(fullscreen=True)
    m.set_selected_districts(["Київська область|Немає такого району", "", BORYSPIL])
    assert m.focus_target() == {"kind": "district", "ids": [BORYSPIL]}


def test_selection_never_changes_the_world_bounds_the_zoom_floor_comes_from():
    m = ThreatMap(fullscreen=True)
    world = m.state()["worldBounds"]
    m.set_selected_regions({Region.KYIV_OBLAST})
    m.set_selected_districts([BORYSPIL])
    state = m.state()
    assert state["worldBounds"] == world
    assert state["bounds"] != world                                    # the START view is still the selection
    m.set_overview(True)
    assert m.state()["bounds"] == world


def test_changing_the_focus_target_alone_does_not_move_the_start_view():
    m = ThreatMap(fullscreen=True)
    m.set_selected_regions({Region.KYIV_OBLAST})
    bounds = m.state()["bounds"]
    sent = ready(m)
    m.set_selected_districts([BORYSPIL])
    assert sent[-1]["bounds"] == bounds and sent[-1]["focus"]["kind"] == "district"


def test_view_state_hand_over_keeps_the_districts_and_focus_kind():
    card = ThreatMap()
    card.set_selected_regions({Region.KYIV_OBLAST})
    card.set_selected_districts([BORYSPIL])
    full = ThreatMap(fullscreen=True)
    full.restore_view_state(card.export_view_state())
    assert full.focus_target() == card.focus_target() == {"kind": "district", "ids": [BORYSPIL]}


def test_movement_view_forwards_districts_to_both_maps():
    view = MovementView()
    view.build_fullscreen_map(lambda: None)
    view.set_selected_regions({Region.KYIV_OBLAST})
    view.set_selected_districts((BORYSPIL,))
    assert view.movement_map.focus_target() == view.fullscreen_map.focus_target() == {"kind": "district", "ids": [BORYSPIL]}
