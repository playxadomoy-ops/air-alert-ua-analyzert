"""Regression tests for the movement-map rendering bug ("Карта руху загроз"): shrinking map / exposed background,
jerky pinch, black areas, glitches on open.

What these tests prove and what they do not
-------------------------------------------
They drive the REAL control tree (the same ``MovementMap`` the app uses, with Flet 0.28.3 controls) and read back the
properties that would be sent to the client (``Container.scale`` / ``offset`` / ``left`` / ``width`` ...). They check the
geometry independently of the code under test (``covers_viewport`` works from the transformed corners).

They do NOT prove how a phone renders: no Flutter engine and no device are involved. Whether Android now looks right
has to be confirmed on the Samsung Galaxy A07 (see IMPLEMENTATION_REPORT.md).
"""
from __future__ import annotations

import asyncio
import itertools
import math
from datetime import datetime
from types import SimpleNamespace

import flet as ft
import pytest

from app.data import map_data
from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.ui.components import movement_map as mm
from app.ui.components import tile_layer as tl
from app.ui.components.map_gesture import (
    MAX_PREVIEW_FACTOR,
    Preview,
    clamp_preview,
    covers_viewport,
    min_covering_factor,
    overscan_margin,
    preview_is_covered,
)
from app.ui.components.map_projection import MercatorProjection
from app.ui.components.movement_map import MapMode, MovementMap
from app.ui.components.settlement_labels import Rect, select_labels
from app.ui.views.movement_view import MovementView
from app.ukraine_geo import project_lat_lon

map_data.load_settlements()
map_data.load_roads()

VIEW = (360.0, 740.0)
ALL_MODES = (MapMode.MAP, MapMode.TACTICAL, MapMode.SATELLITE)


def _movement(i: int = 1) -> ThreatMovement:
    return ThreatMovement(
        id=str(i), threat_type=ThreatType.SHAHED, channel_username="@c", received_at=datetime(2026, 12, 3, 9, 0, 0),
        text="t", origin_name="Суми", destination_name="Київ",
        origin_point=project_lat_lon(50.9, 34.8), destination_point=project_lat_lon(50.45, 30.5),
    )


def _fullscreen(mode: MapMode = MapMode.MAP, steps: float = 0.0) -> MovementMap:
    m = MovementMap(fullscreen=True)
    m.set_viewport(*VIEW)
    m.update_movements([_movement()])
    if mode is not MapMode.MAP:
        m.set_map_mode(mode)
    if mode is MapMode.SATELLITE:
        m._tile_status = "ok"
        m._refresh_view()
    if steps:
        m._set_view(steps, m._center)
    return m


def _ev(pointer_count=2, scale=1.0, x=180.0, y=370.0):
    return SimpleNamespace(pointer_count=pointer_count, scale=scale, local_focal_point_x=x, local_focal_point_y=y)


@pytest.fixture
def clock(monkeypatch):
    """A fake monotonic clock that advances 50 ms per call, so neither throttle ever blocks a test event."""
    state = {"t": 1000.0}

    def monotonic() -> float:
        state["t"] += 0.05
        return state["t"]

    monkeypatch.setattr(mm, "time", SimpleNamespace(monotonic=monotonic))
    return state


def _applied(m: MovementMap) -> tuple[tuple[float, float], Preview]:
    """The (anchor, preview) that the world layer's REAL scale/offset properties currently describe."""
    layer = m._world_layer
    w, h = m._surface_w, m._surface_h
    al = layer.scale.alignment
    anchor = (((al.x + 1.0) / 2.0) * w, ((al.y + 1.0) / 2.0) * h) if al is not None else (w / 2.0, h / 2.0)
    return anchor, Preview(layer.scale.scale, layer.offset.x * w, layer.offset.y * h)


def _assert_window_covered(m: MovementMap) -> None:
    anchor, pv = _applied(m)
    assert covers_viewport(m._render_width, m._render_height, m._margin, anchor, pv), (anchor, pv)


# =============================================================================== pure geometry

@pytest.mark.parametrize("view", [(360.0, 740.0), (412.0, 915.0), (800.0, 360.0), (240.0, 240.0)])
def test_clamped_preview_never_exposes_the_background(view):
    """Brute force: for every anchor / factor / translation the fingers could ask for, the clamped result covers."""
    w, h = view
    margin = overscan_margin(w, h)
    sw, sh = w + 2 * margin, h + 2 * margin
    anchors = [(x * sw, y * sh) for x, y in itertools.product((0.0, 0.2, 0.5, 0.8, 1.0), repeat=2)]
    factors = [0.05, 0.3, 0.6, min_covering_factor(w, h, margin), 0.9, 1.0, 1.5, 2.0, 7.0]
    shifts = [-5000.0, -300.0, -40.0, 0.0, 40.0, 300.0, 5000.0]
    for anchor, f, tx, ty in itertools.product(anchors, factors, shifts, shifts):
        pv = clamp_preview(w, h, margin, anchor, f, tx, ty)
        assert covers_viewport(w, h, margin, anchor, pv), (anchor, f, tx, ty, pv)
        assert min_covering_factor(w, h, margin) - 1e-9 <= pv.factor <= MAX_PREVIEW_FACTOR + 1e-9


def test_without_an_overscan_margin_any_zoom_out_or_pan_exposes_the_background():
    """The original design (surface == window): documents WHY the margin is needed."""
    w, h = VIEW
    assert not covers_viewport(w, h, 0.0, (w / 2, h / 2), Preview(0.6, 0.0, 0.0))  # zoom out: shrinks into a rectangle
    assert not covers_viewport(w, h, 0.0, (w / 2, h / 2), Preview(1.0, 25.0, 0.0))  # pan: an edge slides into view
    m = overscan_margin(w, h)
    anchor = (w / 2 + m, h / 2 + m)                                                 # surface centre
    assert covers_viewport(w, h, m, anchor, Preview(0.85, 0.0, 0.0))               # with the margin both are fine
    assert covers_viewport(w, h, m, anchor, Preview(1.0, 25.0, 0.0))


def test_preview_is_covered_agrees_with_the_corner_check():
    w, h = VIEW
    margin = overscan_margin(w, h)
    sw, sh = w + 2 * margin, h + 2 * margin
    for anchor in ((0.0, 0.0), (sw / 2, sh / 2), (sw, sh), (100.0, 600.0)):
        for f, tx, ty in itertools.product((0.5, 0.75, 1.0, 1.7, 2.0, 2.5), (-120.0, -40.0, 0.0, 60.0, 130.0), (-90.0, 0.0, 90.0)):
            expected = f <= MAX_PREVIEW_FACTOR and covers_viewport(w, h, margin, anchor, Preview(f, tx, ty))
            assert preview_is_covered(w, h, margin, anchor, f, tx, ty) == expected, (anchor, f, tx, ty)


# =============================================================================== fixed viewport

@pytest.mark.parametrize("mode", ALL_MODES)
def test_viewport_dimensions_never_change_with_zoom_pan_or_mode(clock, mode):
    m = _fullscreen(mode, steps=2.0)
    window = (m._viewport.width, m._viewport.height)
    assert window == VIEW
    seen = set()

    def snap():
        seen.add((m._viewport.width, m._viewport.height, m._gesture_detector.width, m._gesture_detector.height,
                  m._map_frame.width, m._map_frame.height, m._render_width, m._render_height))

    snap()
    for action in (m.zoom_in, m.zoom_out, m.zoom_out, m.zoom_out, m.zoom_out, m.reset_view):
        action()
        snap()
    m._handle_scale_start(_ev(2, 1.0))
    for scale in (1.4, 0.9, 0.4, 0.1, 3.0):
        m._handle_scale_update(_ev(2, scale))
        snap()
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    snap()
    for other in ALL_MODES:
        m.set_map_mode(other)
        snap()
    assert len(seen) == 1, seen                                             # one single set of dimensions, throughout


@pytest.mark.parametrize("mode", ALL_MODES)
def test_the_drawn_surface_is_the_window_plus_a_margin_centred_on_it(mode):
    m = _fullscreen(mode, steps=1.0)
    mg = m._margin
    assert mg >= 24 and mg == overscan_margin(*VIEW)
    assert (m._world_layer.left, m._world_layer.top) == (-mg, -mg)
    for control in (m._world_layer, m._overlay_stack, m._canvas):
        assert (control.width, control.height) == (VIEW[0] + 2 * mg, VIEW[1] + 2 * mg)
    # the window centre is the projection's centre: nothing is shifted off to one side
    centre = m._projection.lat_lon_to_pixel(*m._center)
    assert centre == pytest.approx((m._surface_w / 2, m._surface_h / 2), abs=1e-6)
    assert m.surface_to_view(*centre) == pytest.approx((VIEW[0] / 2, VIEW[1] / 2), abs=1e-6)


def test_taps_use_window_pixels():
    taps = []
    m = MovementMap(fullscreen=True, on_region_tap=taps.append)
    m.set_viewport(*VIEW)
    m.set_overview(True)
    lat, lon = 50.0, 30.0                                                    # Kyiv oblast
    vx, vy = m.surface_to_view(*m._projection.lat_lon_to_pixel(lat, lon))
    m._handle_map_tap_up(SimpleNamespace(local_x=vx, local_y=vy))
    assert taps == [Region.KYIV_OBLAST]


# =============================================================================== the confirmed bug, end to end









# =============================================================================== buttons and pinch share one pipeline





def test_zoom_buttons_respect_the_limits_and_enable_state():
    m = _fullscreen(MapMode.MAP)
    assert m._zoom_out_button.disabled and not m._zoom_in_button.disabled
    for _ in range(20):
        m.zoom_in()
    assert m.zoom_steps == pytest.approx(m._max_steps()) and m._zoom_in_button.disabled
    for _ in range(20):
        m.zoom_out()
    assert m.zoom_steps == 0.0 and m._zoom_out_button.disabled


# =============================================================================== clipping, tiles, no empty window

def _window_points():
    w, h = VIEW
    return [(x * w, y * h) for x, y in itertools.product((0.0, 0.25, 0.5, 0.75, 1.0), repeat=2)]


def _holders(m):
    return [c for c in m._overlay_stack.controls if isinstance(c, ft.Container) and isinstance(c.content, ft.Image)
            and c.rotate is None]


@pytest.mark.parametrize("steps", [0.0, 0.7, 1.0, 2.5, 4.0])
def test_tiles_cover_the_whole_window_and_surface(steps):
    m = _fullscreen(MapMode.SATELLITE, steps=steps)
    holders = _holders(m)
    detail = [h for h in holders if h in [c for *_, c in m._current_tiles]]
    assert detail
    sw, sh = m._surface_w, m._surface_h
    for x, y in _window_points() + [(-m._margin + 1, -m._margin + 1), (VIEW[0] + m._margin - 1, VIEW[1] + m._margin - 1)]:
        sx, sy = m.view_to_surface(x, y)
        assert any(h.left <= sx <= h.left + h.width and h.top <= sy <= h.top + h.height for h in detail), (steps, x, y)
    assert len(m._current_tiles) <= tl.MAX_TILES and sw > VIEW[0] and sh > VIEW[1]


def test_the_tile_cap_can_only_trim_the_outer_margin(monkeypatch):
    proj = MercatorProjection.centered(50.0, 31.0, 256 * 2 ** 6.2, 540, 920)
    full = tl.visible_tiles(proj, 540, 920, tl.EOX_S2_CLOUDLESS_2016)
    monkeypatch.setattr(tl, "MAX_TILES", 8)
    capped = tl.visible_tiles(proj, 540, 920, tl.EOX_S2_CLOUDLESS_2016)
    assert len(capped) == 8 and capped == full[:8]                            # the 8 tiles nearest the centre
    cx, cy = 270, 460
    assert any(t.left <= cx <= t.left + t.width and t.top <= cy <= t.top + t.height for t in capped)


def test_changing_the_tile_level_keeps_geographically_correct_imagery_underneath():
    """Every +/- press changes the tile level. The previous level and a coarse base stay under the new tiles."""
    m = _fullscreen(MapMode.SATELLITE, steps=2.0)
    before = {c.content.src: c for *_, c in m._current_tiles}
    z_before = m._current_tiles[0][0]
    m.zoom_in()
    z_after = m._current_tiles[0][0]
    assert z_after == z_before + 1
    assert m._retained_tiles and all(rz == z_before for rz, *_ in m._retained_tiles)
    stack = m._overlay_stack.controls
    detail_first = min(stack.index(c) for *_, c in m._current_tiles)
    retained_last = max(stack.index(c) for *_, c in m._retained_tiles)
    assert retained_last < detail_first                                       # drawn BELOW the new tiles
    for rz, rx, ry, holder in m._retained_tiles:                              # ... and placed for the NEW view
        assert (holder.left, holder.top, holder.width, holder.height) == tl.tile_rect(m._projection, rz, rx, ry)
        assert holder.content.src in before
    base = [c for c in _holders(m) if c.content.src in m._tile_controls and
            f"/{m._base_tile_z}/" in c.content.src]
    assert base and stack.index(base[0]) < stack.index(m._retained_tiles[0][3])   # coarse base is the lowest layer


def test_a_failed_tile_is_transparent_so_lower_imagery_shows_instead_of_a_hole():
    m = _fullscreen(MapMode.SATELLITE, steps=2.0)
    for holder in _holders(m):
        err = holder.content.error_content
        assert isinstance(err, ft.Container) and err.bgcolor is None
    errors = [h.content.error_content for h in _holders(m)]
    assert len({id(e) for e in errors}) == len(errors)                       # one control per image, never shared


def test_tile_controls_are_bounded_and_released_when_leaving_satellite():
    m = _fullscreen(MapMode.SATELLITE, steps=0.0)
    for _ in range(5):
        m.zoom_in()
    for _ in range(5):
        m.zoom_out()
    assert len(_holders(m)) <= 3 * tl.MAX_TILES
    assert set(m._tile_controls) == {c.content.src for c in _holders(m)}
    m.set_map_mode(MapMode.MAP)
    assert m._tile_controls == {} and m._retained_tiles == [] and m._current_tiles == [] and not _holders(m)
    m.set_map_mode(MapMode.SATELLITE)
    assert _holders(m)


def test_labels_stay_inside_the_visible_window_not_the_overscan_margin():
    m = _fullscreen(MapMode.MAP, steps=1.5)
    texts = [s for s in m._canvas.shapes if type(s).__name__ == "Rect" and s.border_radius == 3]
    assert texts
    lo_x, lo_y = m._margin, m._margin
    hi_x, hi_y = m._margin + VIEW[0], m._margin + VIEW[1]
    for r in texts:
        assert r.x >= lo_x and r.y >= lo_y and r.x + r.width <= hi_x and r.y + r.height <= hi_y


def test_select_labels_honours_an_origin():
    s = map_data.load_settlements().settlements[:200]
    cands = [(c, 120.0 + (i % 10) * 15, 140.0 + (i // 10) * 12) for i, c in enumerate(s)]
    placed = select_labels(cands, 1.0, 200.0, 200.0, 10.0, origin=(100.0, 120.0), max_labels=30)
    for p in placed:
        assert p.rect.left >= 101 and p.rect.top >= 121 and p.rect.right <= 299 and p.rect.bottom <= 319


# =============================================================================== initialisation, reopening, recovery

def _counting_builds(monkeypatch):
    calls = []
    original = MovementMap._build_map_and_arrow_shapes

    def counted(self):
        calls.append(self._fullscreen)
        return original(self)

    monkeypatch.setattr(MovementMap, "_build_map_and_arrow_shapes", counted)
    return calls


def test_opening_the_fullscreen_map_draws_it_exactly_once(monkeypatch):
    view = MovementView(on_open_fullscreen=lambda: None)
    view.set_movements([_movement()])
    calls = _counting_builds(monkeypatch)
    fm = view.build_fullscreen_map(lambda: None)
    view.prepare_fullscreen(*VIEW)
    assert calls.count(True) == 1                                             # no throw-away default-view draw
    assert fm._canvas.shapes and (fm._viewport.width, fm._viewport.height) == VIEW














