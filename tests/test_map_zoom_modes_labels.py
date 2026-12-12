"""Movement map: zoom/pan, the three display modes, Ukrainian settlement labels, bundled map data, satellite fallback.

Structural and numeric tests on the real control trees. They do not prove how a phone renders or feels; see the notes
in the delivery report.
"""
from __future__ import annotations

import asyncio
import math
from datetime import datetime
from types import SimpleNamespace

import flet as ft
import flet.canvas as canvas
import pytest

from app.data import map_data
from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.ui.components import settlement_labels as sl
from app.ui.components.map_projection import (
    MAX_ZOOM_STEPS,
    MIN_METERS_PER_PIXEL,
    AffineProjection,
    MercatorProjection,
    clamp_center,
    max_zoom_steps,
)
from app.ui.components.movement_map import MapMode, MovementMap
from app.ui.components.tile_layer import (
    EOX_S2_CLOUDLESS_2016,
    MAX_TILES,
    tile_url,
    tile_zoom_for,
    visible_tiles,
)
from app.ui.views.movement_view import MovementView
from app.ukraine_geo import project_lat_lon

# The map reads this data on a background thread in the app; the tests load it up front so drawing is deterministic.
map_data.load_settlements()
map_data.load_roads()

KYIV = (50.4501, 30.5234)
KHARKIV = (49.9935, 36.2304)


def _mv(i=1, origin=KYIV, dest=KHARKIV, on="", dn="", kind=ThreatType.SHAHED):
    return ThreatMovement(
        id=str(i), threat_type=kind, channel_username="@c", received_at=datetime(2026, 11, 24, 12, 0, i % 60),
        text="t", origin_name=on, destination_name=dn,
        origin_point=project_lat_lon(*origin), destination_point=project_lat_lon(*dest),
    )


def _map(movements=(), regions=(), mode=MapMode.MAP, width=360.0, fullscreen=False):
    m = MovementMap(tile_probe=_never_called, fullscreen=fullscreen)
    m.resize(width)
    if fullscreen:                                  # pan / pinch exist on the full-screen map only
        m.set_viewport(width, 740.0)
    m.set_selected_regions(set(regions))
    if mode is not MapMode.MAP:
        m.set_map_mode(mode)
    m.update_movements(list(movements))
    return m


async def _never_called(url):  # pragma: no cover - only used where a probe must not run
    raise AssertionError("probe should not run")


def _canvas_texts(m):
    return [s.text for s in m._canvas.shapes if isinstance(s, canvas.Text)]


def _tile_images(m):
    return [c.content for c in m._overlay_stack.controls
            if isinstance(c, ft.Container) and isinstance(c.content, ft.Image) and c.rotate is None]


def _ev(pointer_count=2, scale=1.0, x=0.0, y=0.0):
    return SimpleNamespace(pointer_count=pointer_count, scale=scale, local_focal_point_x=x, local_focal_point_y=y)


# ============================================================ bundled map data

def test_settlement_dataset_is_large_real_and_prioritised():
    index = map_data.load_settlements()
    assert len(index) > 29_000
    cats = {s.category for s in index.settlements}
    assert cats == {"M", "X", "C"}
    kyiv = next(s for s in index.settlements if s.name == "Київ")
    assert kyiv.rank == 0 and kyiv.category == "M"
    assert (kyiv.lat, kyiv.lon) == pytest.approx(KYIV, abs=0.01)         # curated pin wins over the register centre
    cities = [s for s in index.settlements if s.category == "M"]
    assert 400 < len(cities) < 600


def test_no_two_non_curated_settlements_share_identical_coordinates():
    seen = {}
    for s in map_data.load_settlements().settlements:
        if s.rank < 999:
            continue
        seen.setdefault((s.lat, s.lon), []).append(s.name)
    assert not [v for v in seen.values() if len(v) > 1]


def test_index_window_query_matches_a_brute_force_scan():
    index = map_data.load_settlements()
    lo_lat, hi_lat, lo_lon, hi_lon = 49.5, 50.5, 29.0, 31.0
    fast = {(s.name, s.lat, s.lon) for s in index.in_bounds(lo_lat, hi_lat, lo_lon, hi_lon)}
    slow = {(s.name, s.lat, s.lon) for s in index.settlements if lo_lat <= s.lat <= hi_lat and lo_lon <= s.lon <= hi_lon}
    assert fast == slow and len(fast) > 100


def test_main_roads_load_inside_ukraine_and_classes_exist():
    roads = map_data.load_roads()
    assert set(roads) == {"M", "S", "R"} and all(roads[k] for k in roads)
    for lines in roads.values():
        for line in lines:
            assert len(line) >= 2
            assert all(43.0 <= la <= 53.0 and 21.0 <= lo <= 41.0 for la, lo in line)


def test_missing_or_damaged_data_files_give_empty_datasets_not_errors(tmp_path):
    assert map_data._read_settlements(tmp_path / "missing.gz") == []
    bad = tmp_path / "bad.gz"
    bad.write_bytes(b"not gzip")
    assert map_data._read_settlements(bad) == []


# ============================================================ projections and zoom limits

def test_affine_and_mercator_round_trip():
    a = AffineProjection.centered(49.0, 31.0, 0.9, 340, 230)
    m = MercatorProjection.centered(49.0, 31.0, 256 * 2 ** 6, 340, 230)
    for proj in (a, m):
        assert proj.pixel_to_lat_lon((170, 115)) == pytest.approx((49.0, 31.0), abs=1e-9)
        px = proj.to_pixel(project_lat_lon(50.0, 32.0))
        assert proj.to_viewbox(px) == pytest.approx(project_lat_lon(50.0, 32.0), abs=1e-6)


def test_mercator_reprojects_through_lat_lon_not_a_stretch():
    """Equirectangular and Mercator disagree north-south, so a satellite view must re-project every point."""
    a = AffineProjection.centered(48.5, 31.0, 0.9, 340, 230)
    m = MercatorProjection.centered(48.5, 31.0, 256 * 2 ** 6, 340, 230)
    pa = [a.lat_lon_to_pixel(lat, 31.0)[1] for lat in (44.5, 48.5, 52.5)]
    pm = [m.lat_lon_to_pixel(lat, 31.0)[1] for lat in (44.5, 48.5, 52.5)]
    ratio_a = (pa[0] - pa[1]) / (pa[1] - pa[2])
    ratio_m = (pm[0] - pm[1]) / (pm[1] - pm[2])
    assert abs(ratio_a - 1.0) < 1e-6 and abs(ratio_m - 1.0) > 0.05


def test_zoom_limits_are_moderate():
    for km in (4.6, 2.6, 1.0, 0.7, 0.3, 0.1, 0.01):
        steps = max_zoom_steps(km)
        assert 1.0 <= steps <= MAX_ZOOM_STEPS
        if steps > 1.0:  # never finer than the ground-resolution floor
            assert km * 1000 / 2 ** steps >= MIN_METERS_PER_PIXEL - 1e-6
    assert max_zoom_steps(0.0) == 1.0
    assert MAX_ZOOM_STEPS <= 5


def test_view_centre_cannot_leave_the_area_around_ukraine():
    assert clamp_center(80.0, -50.0) == (53.0, 21.0)
    assert clamp_center(49.0, 31.0) == (49.0, 31.0)


# ============================================================ settlement label engine

def test_corridor_lists_settlements_near_the_route_with_endpoints_first_and_last():
    index = map_data.load_settlements()
    found = sl.corridor_settlements(index, KYIV, KHARKIV)
    names = [s.name for s in found]
    assert names[0] == "Київ" and names[-1] == "Харків"
    assert 3 <= len(found) <= sl.CORRIDOR_LIMIT
    cos = math.cos(math.radians(50.2))
    bx, by = (KHARKIV[1] - KYIV[1]) * 111.32 * cos, (KHARKIV[0] - KYIV[0]) * 110.574
    for s in found:
        px, py = (s.lon - KYIV[1]) * 111.32 * cos, (s.lat - KYIV[0]) * 110.574
        t = max(0.0, min(1.0, (px * bx + py * by) / (bx * bx + by * by)))
        assert math.hypot(px - t * bx, py - t * by) <= sl.CORRIDOR_KM + 0.5     # really near the route line


def test_corridor_is_spread_out_and_bounded():
    index = map_data.load_settlements()
    found = sl.corridor_settlements(index, (50.0, 25.0), (50.0, 36.0), limit=4)
    assert len(found) <= 4
    lons = [s.lon for s in found]
    gaps = [b - a for a, b in zip(lons, lons[1:])]
    assert all(g * 71 >= sl.CORRIDOR_MIN_GAP_KM - 1 for g in gaps)


def _cand(name, cat, x, y, rank=999):
    return (map_data.Settlement(name, cat, 0.0, 0.0, rank), x, y)


def _overlaps(placed):
    rects = [p.rect for p in placed]
    return any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])


def test_labels_never_overlap_each_other_or_obstacles_and_respect_the_cap():
    cands = [_cand(f"Місто{i}", "M", 20 + (i * 17) % 300, 20 + (i * 29) % 200) for i in range(120)]
    obstacle = sl.Rect(100, 80, 40, 40)
    placed = sl.select_labels(cands, 3.0, 340, 230, 10.0, obstacles=[obstacle], max_labels=25)
    assert 0 < len(placed) <= 25
    assert not _overlaps(placed)
    assert not any(p.rect.intersects(obstacle) for p in placed)
    assert all(p.rect.left >= 0 and p.rect.right <= 340 and p.rect.top >= 0 and p.rect.bottom <= 230 for p in placed)


def test_label_density_follows_zoom_categories():
    cands = [_cand("Місто", "M", 50, 50), _cand("Селище", "X", 150, 50), _cand("Село", "C", 250, 50),
             _cand("ВажливеСело", "C", 50, 150, rank=40)]
    kinds = lambda km: {p.text for p in sl.select_labels(cands, km, 340, 230, 10.0)}
    assert kinds(4.0) == {"Місто"}                                          # country scale: cities only
    assert kinds(1.0) == {"Місто", "Селище", "ВажливеСело"}                 # mid zoom: + towns, + curated villages
    assert kinds(0.3) == {"Місто", "Селище", "ВажливеСело", "Село"}         # zoomed in: every village is eligible


def test_priority_order_curated_then_city_then_town_then_village():
    cands = [_cand("Село", "C", 100, 100), _cand("Селище", "X", 100, 100), _cand("Місто", "M", 100, 100),
             _cand("Куратор", "C", 100, 100, rank=3)]
    # the same spot: only one fits per place around the dot; the first placed is the highest priority
    placed = sl.select_labels(cands, 0.3, 340, 230, 10.0)
    assert placed[0].text == "Куратор"


def test_endpoints_are_always_drawn_route_labels_only_where_there_is_room():
    crowd = [sl.ForcedLabel(f"Маршрут{i}", 150 + i, 100, "route") for i in range(8)]
    ends = [sl.ForcedLabel("Початок", 150, 100, "endpoint"), sl.ForcedLabel("Кінець", 151, 100, "endpoint")]
    placed = sl.select_labels([], 1.0, 340, 230, 10.0, forced=ends + crowd)
    texts = [p.text for p in placed]
    assert "Початок" in texts and "Кінець" in texts                         # endpoints always
    assert sum(t.startswith("Маршрут") for t in texts) < 8                 # crowded route labels are left out
    only_routes = [p for p in placed if p.kind == "route"]
    others = [p for p in placed if p.kind != "route"]
    assert not any(a.rect.intersects(b.rect) for a in only_routes for b in others)


def test_a_forced_label_is_not_duplicated_by_a_background_label():
    placed = sl.select_labels([_cand("Київ", "M", 150, 100)], 3.0, 340, 230, 10.0,
                              forced=[sl.ForcedLabel("Київ", 150, 100, "endpoint")])
    assert [p.text for p in placed].count("Київ") == 1


def test_label_next_to_an_icon_gets_a_leader_line_only_when_displaced():
    icon = sl.Rect(130, 80, 40, 40)
    placed = sl.select_labels([], 1.0, 340, 230, 10.0, forced=[sl.ForcedLabel("Під іконкою", 150, 100, "endpoint")],
                              obstacles=[icon])
    p = placed[0]
    assert not p.rect.intersects(icon) and sl.leader_end(p) is not None
    near = sl.select_labels([], 1.0, 340, 230, 10.0, forced=[sl.ForcedLabel("Вільне", 50, 100, "endpoint")])[0]
    assert sl.leader_end(near) is None


# ============================================================ map modes

def test_default_mode_is_the_readable_map_with_three_modes_available():
    m = MovementMap()
    assert m.map_mode is MapMode.MAP
    assert [s.value for s in m._mode_selector.segments] == ["map", "tactical", "satellite"]
    assert m._mode_selector.selected == {"map"}


def test_map_mode_draws_roads_borders_and_ukrainian_settlement_names():
    m = _map([_mv(on="Київ", dn="Харків")], {Region.KYIV_OBLAST, Region.POLTAVA, Region.SUMY, Region.CHERNIHIV, Region.KHARKIV})
    texts = _canvas_texts(m)
    assert "Київ" in texts and "Харків" in texts                           # route endpoints
    assert len(texts) > 6
    assert sum(isinstance(s, canvas.Path) for s in m._canvas.shapes) > 6    # regions + roads
    assert all(ord(ch) < 0x0500 for t in texts for ch in t)                  # Cyrillic/Latin names, no mojibake


def test_the_route_names_the_settlements_it_passes_without_extreme_zoom():
    """The primary success criterion: a short route, default zoom of its oblast, names what it passes near."""
    m = _map([_mv(origin=(50.9, 29.5), dest=(50.35, 30.95), on="Іванків", dn="Бориспіль")], {Region.KYIV_OBLAST})
    texts = set(_canvas_texts(m))
    near_route = {s.name for s in sl.corridor_settlements(map_data.load_settlements(), (50.9, 29.5), (50.35, 30.95))}
    assert {"Іванків", "Бориспіль"} <= texts                                # both endpoints, always
    assert len(texts & near_route) >= 4                                     # and several settlements on the way
    assert m.zoom_steps == 0.0                                              # at the default zoom, nothing zoomed


def test_route_labels_do_not_overlap_each_other_or_the_icon():
    m = _map([_mv(origin=(50.9, 29.5), dest=(50.35, 30.95))], {Region.KYIV_OBLAST})
    rects = [s for s in m._canvas.shapes if isinstance(s, canvas.Rect)]
    boxes = [sl.Rect(r.x, r.y, r.width, r.height) for r in rects]
    assert boxes and not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
    for _, ax, ay, _, px in m._icon_render_entries:
        icon = sl.Rect(ax - px / 2, ay - px / 2, px, px)
        assert not any(icon.intersects(b) for b in boxes)


def test_background_label_count_is_capped_for_a_small_map():
    m = _map([], set())
    assert len([s for s in m._canvas.shapes if isinstance(s, canvas.Text)]) <= 40


def test_tactical_mode_is_the_original_map_no_roads_no_settlement_labels():
    m = _map([_mv(on="Київ", dn="Харків")], {Region.KYIV_OBLAST}, mode=MapMode.TACTICAL)
    assert not [s for s in m._canvas.shapes if isinstance(s, canvas.Text)]  # no settlement labels on the canvas
    pins = [c for c in m._overlay_stack.controls if isinstance(c, ft.Container) and c.rotate is None and c.left is not None]
    assert pins                                                             # the original 📍 pin labels are kept
    assert m._projection.kind == "affine"


def test_switching_modes_never_changes_selection_or_notification_data():
    changed = []
    view = MovementView(on_selected_regions_changed=changed.append)
    view.set_selected_regions({Region.KYIV_OBLAST, Region.ODESA})
    for mode in (MapMode.SATELLITE, MapMode.TACTICAL, MapMode.MAP):
        view.movement_map.set_map_mode(mode)
        view.movement_map.zoom_in()
        view.movement_map.reset_view()
    view.movement_map.toggle_overview()
    assert view.movement_map.selected_regions == {Region.KYIV_OBLAST, Region.ODESA}
    assert changed == []


def test_mode_switch_keeps_the_view_and_clamps_zoom():
    m = _map([_mv()], {Region.KYIV_OBLAST})
    m.zoom_in()
    centre, steps = m._center, m.zoom_steps
    m.set_map_mode(MapMode.TACTICAL)
    assert m._center == centre and m.zoom_steps <= steps


def test_segmented_button_event_switches_mode():
    m = MovementMap(tile_probe=_never_called)
    m.resize(360)
    m._handle_mode_change(SimpleNamespace(control=SimpleNamespace(selected={"tactical"})))
    assert m.map_mode is MapMode.TACTICAL


# ============================================================ zoom and pan

def test_zoom_buttons_reset_and_limits():
    m = _map([_mv()], {Region.KYIV_OBLAST})
    assert m._zoom_out_button.disabled and m._reset_button.disabled and not m._zoom_in_button.disabled
    key0 = m._projection.cache_key
    m.zoom_in()
    assert m.zoom_steps == 1.0 and m.is_zoomed and m._projection.scale == pytest.approx(m._fit_scale_affine * 2)
    assert not m._reset_button.disabled
    for _ in range(20):
        m.zoom_in()
    assert m.zoom_steps == pytest.approx(m._max_steps()) and m._zoom_in_button.disabled        # reasonable maximum
    assert m._projection.km_per_pixel * 1000 >= MIN_METERS_PER_PIXEL - 1e-6
    m.zoom_out()
    assert m.zoom_steps == pytest.approx(m._max_steps() - 1.0) or m.zoom_steps == 0.0
    m.reset_view()
    assert m.zoom_steps == 0.0 and m._projection.cache_key == key0
    m.zoom_out()
    assert m.zoom_steps == 0.0                                              # minimum zoom is the default view


def test_zoom_in_towards_the_country_keeps_a_moderate_ceiling():
    m = _map([], set())
    for _ in range(20):
        m.zoom_in()
    assert m.zoom_steps <= MAX_ZOOM_STEPS
    assert m._projection.km_per_pixel * 1000 >= MIN_METERS_PER_PIXEL - 1e-6


def test_markers_and_routes_stay_correctly_positioned_when_zoomed():
    m = _map([_mv(origin=(50.9, 29.5), dest=(50.35, 30.95))], {Region.KYIV_OBLAST})
    mv = m._movements[0]
    for steps in (0, 1, 2):
        m.reset_view()
        for _ in range(steps):
            m.zoom_in()
        x1, y1 = m._projection.lat_lon_to_pixel(50.9, 29.5)
        x2, y2 = m._projection.lat_lon_to_pixel(50.35, 30.95)
        (ax, ay) = m._icon_render_entries[0][1:3]
        assert (ax, ay) == pytest.approx(((x1 + x2) / 2, (y1 + y2) / 2), abs=1.0)    # icon at the route midpoint
        assert m._to_pixels(mv.origin_point) == pytest.approx((x1, y1), abs=0.05)


def test_pinch_zoom_keeps_the_point_under_the_fingers_fixed():
    m = _map([_mv()], {Region.KYIV_OBLAST}, fullscreen=True)
    fx, fy = 100.0, 80.0                                    # window pixels, as the platform reports them
    sx, sy = m.view_to_surface(fx, fy)
    lat, lon = m._projection.pixel_to_lat_lon((sx, sy))
    m._handle_scale_start(_ev(2, 1.0, fx, fy))
    m._handle_scale_update(_ev(2, 2.0, fx, fy))
    assert m._native[0] == pytest.approx(2.0)
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    assert m.zoom_steps == pytest.approx(1.0)
    assert m._projection.lat_lon_to_pixel(lat, lon) == pytest.approx((sx, sy), abs=1.0)
    assert m._native == (1.0, 0.0, 0.0)


def test_one_finger_drag_pans_only_when_zoomed_and_is_left_to_the_page_otherwise():
    m = _map([_mv()], {Region.KYIV_OBLAST}, fullscreen=True)
    m._handle_scale_start(_ev(1, 1.0, 100, 100))
    assert m._gesture is None                                               # default zoom: one finger does not move the map
    m.zoom_in()
    centre = m._center
    lat, lon = m._projection.pixel_to_lat_lon((100, 100))
    m._handle_scale_start(_ev(1, 1.0, 100, 100))
    assert m._gesture is not None
    m._handle_scale_update(_ev(1, 1.0, 140, 100))                           # finger moved 40 px right
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    assert m._center != centre and m.zoom_steps == 1.0                      # same zoom, moved
    assert m._projection.lat_lon_to_pixel(lat, lon) == pytest.approx((140, 100), abs=1.0)   # dragged with the finger


def test_pinch_cannot_exceed_the_limits_and_a_plain_tap_changes_nothing():
    m = _map([_mv()], {Region.KYIV_OBLAST}, fullscreen=True)
    m._handle_scale_start(_ev(2, 1.0, 100, 100))
    m._handle_scale_update(_ev(2, 0.2, 100, 100))
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    assert m.zoom_steps == 0.0                                              # cannot zoom out past the default
    key = m._projection.cache_key
    m._handle_scale_start(_ev(2, 1.0, 100, 100))
    m._handle_scale_update(_ev(2, 40.0, 100, 100))
    assert m._native[0] <= m._viewer.max_scale + 1e-9
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    m.reset_view()
    m._handle_scale_start(_ev(2, 1.0, 100, 100))
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    assert m._projection.cache_key == key


def test_view_centre_stays_within_bounds_after_a_big_drag():
    m = _map([_mv()], {Region.KYIV_OBLAST}, fullscreen=True)
    m.zoom_in()
    m._handle_scale_start(_ev(1, 1.0, 10, 10))
    m._handle_scale_update(_ev(1, 1.0, 10_000, 10_000))
    m._handle_scale_end(SimpleNamespace(pointer_count=0))
    lat, lon = m._center
    assert 43.5 <= lat <= 53.0 and 21.0 <= lon <= 41.0


def test_zoom_lock_callback_and_page_scroll_follow_the_zoom():
    locks = []
    view = MovementView(on_zoom_lock_changed=locks.append)
    assert view.scroll == ft.ScrollMode.ADAPTIVE
    view.movement_map.zoom_in()
    assert locks == [True] and view.scroll is None                          # one finger now pans the map
    view.movement_map.zoom_in()
    assert locks == [True]                                                  # no repeated notifications
    view.movement_map.reset_view()
    assert locks == [True, False] and view.scroll == ft.ScrollMode.ADAPTIVE


def test_taps_resolve_through_the_zoomed_projection():
    got, regions = [], []
    m = MovementMap(on_movement_tap=got.append, on_region_tap=regions.append)
    m.resize(360)
    m.set_selected_regions({Region.KYIV_OBLAST})
    mv = _mv(origin=(50.9, 29.5), dest=(50.35, 30.95))
    m.update_movements([mv])
    m.zoom_in()
    x, y, _, _ = m._movement_hit_points[0]
    x, y = m.surface_to_view(x, y)                       # taps are reported in window pixels
    m._handle_map_tap_up(SimpleNamespace(local_x=x, local_y=y))
    assert got == [mv]
    cx, cy = m.surface_to_view(*m._projection.lat_lon_to_pixel(50.0, 30.0))  # a point in Kyiv oblast, away from the icon
    m._handle_map_tap_up(SimpleNamespace(local_x=cx, local_y=cy))
    assert regions == [Region.KYIV_OBLAST]


def test_icons_stay_within_size_limits_in_every_mode_and_zoom():
    from app.ui.components.icon_sizing import MAP_ICON_MAX_PX, MAP_ICON_MIN_PX

    for mode in MapMode:
        for overview in (False, True):
            m = _map([_mv(i=i, kind=k) for i, k in enumerate(ThreatType)], {Region.KYIV_OBLAST}, mode=mode)
            m.set_overview(overview)
            for _ in range(6):
                m.zoom_in()
                for _, _, _, _, px in m._icon_render_entries:
                    assert MAP_ICON_MIN_PX <= px <= MAP_ICON_MAX_PX


def test_overview_is_zoomable_like_any_other_default_view():
    m = _map([_mv()], {Region.KYIV_OBLAST})
    m.set_overview(True)
    m.zoom_in()
    assert m.overview_active and m.is_zoomed
    m.set_overview(False)
    assert not m.is_zoomed and m.selected_regions == {Region.KYIV_OBLAST}   # a new default view resets the zoom


# ============================================================ satellite mode and its fallback

def test_satellite_uses_mercator_tiles_only_for_the_visible_area():
    m = _map([_mv()], {Region.KYIV_OBLAST}, mode=MapMode.SATELLITE)
    assert isinstance(m._projection, MercatorProjection)
    tiles = _tile_images(m)
    assert 1 <= len(tiles) <= MAX_TILES
    assert all(t.src.startswith("https://tiles.maps.eox.at/") and t.src.endswith(".jpg") for t in tiles)
    assert all(t.gapless_playback and t.error_content is not None for t in tiles)
    m.zoom_in()
    assert len(_tile_images(m)) <= MAX_TILES


def test_tile_math_is_seamless_bounded_and_capped_at_the_source_maximum():
    proj = MercatorProjection.centered(50.0, 31.0, 256 * 2 ** 6.2, 340, 300)
    tiles = visible_tiles(proj, 340, 300, EOX_S2_CLOUDLESS_2016)
    rows = {}
    for t in tiles:
        rows.setdefault(t.top, []).append((t.left, t.width))
    assert all(a[0] + a[1] == b[0] for r in rows.values() for a, b in zip(sorted(r), sorted(r)[1:]))
    assert min(t.left for t in tiles) <= 0 and min(t.top for t in tiles) <= 0       # covers the top-left corner
    assert max(t.left + t.width for t in tiles) >= 340 and max(t.top + t.height for t in tiles) >= 300
    assert tile_zoom_for(20.0, EOX_S2_CLOUDLESS_2016.max_zoom) == EOX_S2_CLOUDLESS_2016.max_zoom
    assert tile_url(EOX_S2_CLOUDLESS_2016, 5, 18, 10).endswith("/5/10/18.jpg")        # {z}/{y}/{x}


def test_satellite_is_clearly_historical_attributed_and_keeps_borders_labels_and_routes():
    m = _map([_mv(on="Київ", dn="Харків")], {Region.KYIV_OBLAST}, mode=MapMode.SATELLITE)
    text = m._attribution_text.value
    # EOX requires its credit to stay visible whenever the imagery is shown: it is NOT hidden behind the (i) button
    assert "2016" in text and "Sentinel-2" in text and "EOX IT Services GmbH" in text and "OpenStreetMap" in text
    assert m._attribution_overlay.visible and m._attribution_text.visible
    assert "Київ" in _canvas_texts(m)                                       # settlement labels over imagery
    paths = [s for s in m._canvas.shapes if isinstance(s, canvas.Path)]
    assert any(s.paint.style == ft.PaintingStyle.STROKE for s in paths)               # oblast borders are drawn
    assert not any(s.paint.style == ft.PaintingStyle.FILL and s.paint.color == "#1C2333" for s in paths)   # no opaque oblast fill
    assert any(isinstance(s, canvas.Line) for s in m._canvas.shapes)        # the route arrow


def test_unreachable_tile_server_shows_a_clear_fallback_not_a_blank_map():
    m = _map([_mv(on="Київ", dn="Харків")], {Region.KYIV_OBLAST}, mode=MapMode.SATELLITE)
    m.set_tile_status("unavailable")
    assert m._banner.visible and "недоступні" in m._banner_text.value
    assert not _tile_images(m)                                              # no broken image tiles
    paths = [s for s in m._canvas.shapes if isinstance(s, canvas.Path)]
    assert any(s.paint.style == ft.PaintingStyle.FILL for s in paths)       # the dark map is drawn instead
    assert "Київ" in _canvas_texts(m)                                       # labels still readable
    m.set_tile_status("ok")
    assert not m._banner.visible and _tile_images(m)


def test_probe_sets_status_from_the_reachability_check_and_never_raises():
    async def ok(url):
        assert url.startswith("https://tiles.maps.eox.at/")
        return True

    async def down(url):
        return False

    async def boom(url):
        raise RuntimeError("network down")

    for probe, expected in ((ok, "ok"), (down, "unavailable"), (boom, "unavailable")):
        m = MovementMap(tile_probe=probe)
        m.resize(360)
        m.set_map_mode(MapMode.SATELLITE)
        asyncio.run(m._run_probe())
        assert m.tile_status == expected and not m._probe_running


def test_no_probe_or_tile_requests_outside_the_satellite_mode():
    m = _map([_mv()], {Region.KYIV_OBLAST})                                 # default Map mode, _never_called probe
    m._maybe_probe(force=True)
    assert not _tile_images(m)


def test_satellite_zoom_never_requests_tiles_finer_than_the_source_has():
    m = _map([_mv()], {Region.KYIV_OBLAST}, mode=MapMode.SATELLITE)
    for _ in range(10):
        m.zoom_in()
    assert all(int(t.src.rsplit("/", 3)[-3]) <= EOX_S2_CLOUDLESS_2016.max_zoom for t in _tile_images(m))


# ============================================================ data loading never blocks the first draw

def test_map_draws_without_data_then_gains_roads_and_labels_when_it_arrives(monkeypatch):
    monkeypatch.setattr(map_data, "_settlement_index", None)
    monkeypatch.setattr(map_data, "_roads", None)
    started = []
    monkeypatch.setattr(map_data, "start_preload", lambda cb=None: started.append(cb))   # no real thread here
    m = MovementMap(tile_probe=_never_called)
    m.resize(360)
    m.update_movements([_mv(on="Київ", dn="Харків")])
    assert not _canvas_texts(m) and len(started) == 1                       # drew at once, with no labels, asked for data
    assert any(isinstance(s, canvas.Path) for s in m._canvas.shapes)        # the map itself is there
    m.update_movements([_mv(on="Київ", dn="Харків")])
    assert len(started) == 1                                                # asked only once
    map_data.load_settlements()
    map_data.load_roads()
    started[0]()                                                            # the loader thread reports completion
    m.refresh_data_if_ready()
    assert "Київ" in _canvas_texts(m)                                       # labels appear without any other action


def test_preload_thread_loads_both_datasets_and_reports():
    import threading

    done = threading.Event()
    map_data.start_preload(done.set)
    assert done.wait(10) and map_data.is_loaded()
