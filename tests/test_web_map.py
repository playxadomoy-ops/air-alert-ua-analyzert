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
