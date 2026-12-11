"""Full-screen "Карта руху загроз": navigation, sizing, controls and state preservation.

Structural tests on the real Flet control trees with a minimal fake page (a ``views`` stack and a size). They prove
that the page is pushed/popped through ``page.views`` (what Android's back button drives), that the map is sized to
the usable screen and not to a card, that the controls are present, and that the map's state survives closing and
reopening. They do NOT prove how a phone renders the page or that the system back button reaches Python: that
needs a device, and was not tested.
"""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.ui.components.movement_map import MapMode, MovementMap
from app.ui.views import fullscreen_map_view as fs
from app.ui.views.movement_view import MovementView

from .test_regional_selection import KYIV, ODESA


class _Page:
    """The few ``ft.Page`` features the full-screen navigation touches."""

    def __init__(self, width=360.0, height=740.0, media=None):
        self.width, self.height, self.media = width, height, media
        self.views = [ft.View()]
        self.updates = 0

    def update(self):
        self.updates += 1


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


def _movement(i=0):
    return ThreatMovement(id=str(i), threat_type=ThreatType.SHAHED, channel_username="@c",
                          received_at=datetime(2026, 11, 25, 12, 0, i % 60), text="t", origin_name="А",
                          destination_name="Б", origin_point=(300.0, 200.0), destination_point=(340.0, 230.0))


def _view(opened=None):
    return MovementView(on_open_fullscreen=opened)


# ============================================================ sizing

def test_viewport_is_the_whole_usable_screen_minus_system_insets():
    assert fs.compute_viewport(360, 740) == (360.0, 740.0)
    assert fs.compute_viewport(360, 740, (0, 24, 0, 48)) == (360.0, 668.0)
    assert fs.compute_viewport(None, None) == (360.0, 640.0)           # unknown size -> a sane phone, never zero
    assert fs.compute_viewport(10, 10, (50, 50, 50, 50)) == (240.0, 240.0)


def test_insets_are_read_from_the_page_media_when_the_platform_reports_them():
    media = SimpleNamespace(padding=SimpleNamespace(left=0, top=30, right=0, bottom=20))
    assert fs.screen_insets(_Page(media=media)) == (0.0, 30.0, 0.0, 20.0)
    assert fs.screen_insets(_Page()) == (0.0, 0.0, 0.0, 0.0)
    junk = SimpleNamespace(padding=SimpleNamespace(left=None, top="x", right=-4, bottom=float("nan")))
    assert all(v >= 0 or v != v for v in fs.screen_insets(_Page(media=junk))[:3])


def test_fullscreen_map_fills_the_viewport_and_is_much_bigger_than_the_card():
    card = MovementMap()
    card.resize(360)
    full = MovementMap(fullscreen=True)
    full.set_viewport(360, 740)
    assert (full._render_width, full._render_height) == (360.0, 740.0)
    assert full._render_width * full._render_height > 2 * card._render_width * card._render_height
    assert full._map_frame.width == 360.0 and full._map_frame.height == 740.0
    assert full._projection is not None and full._scale > 0
    # The whole of Ukraine still fits ("contain"): nothing is cut off at the default view.
    from app.ukraine_geo import VIEWBOX_HEIGHT, VIEWBOX_WIDTH
    assert VIEWBOX_WIDTH * full._scale <= 360.0 + 1e-6 and VIEWBOX_HEIGHT * full._scale <= 740.0 + 1e-6


@pytest.mark.parametrize("size", [(360, 740), (412, 915), (800, 360), (240, 240)])
def test_fullscreen_map_follows_any_viewport_including_landscape(size):
    full = MovementMap(fullscreen=True)
    full.set_viewport(*size)
    assert (full._render_width, full._render_height) == (max(240.0, size[0]), max(240.0, size[1]))
    # the VISIBLE window follows the screen; the drawn surface is that plus the overscan margin on every side
    assert full._viewport.width == full._render_width and full._viewport.height == full._render_height
    assert full._canvas.width == full._render_width + 2 * full._margin
    assert full._canvas.height == full._render_height + 2 * full._margin


def test_selected_oblast_crop_is_contained_in_the_fullscreen_viewport():
    full = MovementMap(fullscreen=True)
    full.set_selected_regions({KYIV})
    full.set_viewport(360, 740)
    assert full._scale > MovementMap(fullscreen=True)._scale          # zoomed in compared with the whole country


# ============================================================ navigation

def test_open_pushes_a_view_with_a_safe_area_and_no_page_padding_and_close_pops_it():
    page, view = _Page(), _view()
    assert fs.open_fullscreen_map(page, view) is True
    assert fs.is_open(page) and len(page.views) == 2
    top = page.views[-1]
    assert top.route == fs.ROUTE and top.padding == 0 and top.spacing == 0
    safe = top.controls[0]
    assert isinstance(safe, ft.SafeArea) and safe.content is view.fullscreen_map and safe.expand
    assert fs.open_fullscreen_map(page, view) is False                # opening twice never stacks a second page
    assert len(page.views) == 2
    assert fs.close_fullscreen_map(page, view) is True
    assert not fs.is_open(page) and len(page.views) == 1
    assert fs.close_fullscreen_map(page, view) is False               # a stray back press does nothing


def test_back_arrow_on_the_page_closes_it():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    back = next(c for c in _walk(view.fullscreen_map) if isinstance(c, ft.IconButton) and c.tooltip == "Назад")
    back.on_click(None)
    assert not fs.is_open(page)


def test_the_root_view_is_never_popped():
    page, view = _Page(), _view()
    fs.close_fullscreen_map(page, view)
    assert len(page.views) == 1


def test_tapping_the_preview_opens_the_fullscreen_map_instead_of_a_dialog():
    opened, dialogs = [], []
    card = MovementMap(on_open_fullscreen=lambda: opened.append(1), on_region_tap=dialogs.append)
    card._handle_map_tap_up(SimpleNamespace(local_x=150.0, local_y=100.0))
    assert opened == [1] and dialogs == []
    assert card._open_fullscreen_button.visible and not card._preview_hint.visible   # the button replaced the hint
    card._open_fullscreen_button.on_click(None)
    assert opened == [1, 1]


def test_without_the_callback_the_card_keeps_its_original_tap_behaviour():
    taps = []
    card = MovementMap(on_region_tap=taps.append)
    card.set_overview(True)
    card.resize(360)
    x, y = card.surface_to_view(*card._to_pixels((400.0, 250.0)))
    card._handle_map_tap_up(SimpleNamespace(local_x=x, local_y=y))
    assert not card._open_fullscreen_button.visible
    assert len(taps) == 1                                              # existing behaviour: exactly one oblast dialog


def test_inside_the_fullscreen_map_taps_still_resolve_movements_and_oblasts():
    taps, regions = [], []
    view = MovementView(on_movement_tap=taps.append, on_region_tap=regions.append, on_open_fullscreen=lambda: None)
    view.set_movements([_movement()])
    full = view.build_fullscreen_map(lambda: None)
    view.prepare_fullscreen(360, 740)
    full.set_overview(True)
    hits = full._movement_hit_points
    assert hits, "the movement icon is drawn in the full-screen map"
    hx, hy, movement, _ = hits[0]
    full._handle_map_tap_up(SimpleNamespace(local_x=full.surface_to_view(hx, hy)[0], local_y=full.surface_to_view(hx, hy)[1]))
    assert taps == [movement]                                          # NOT swallowed by the open-fullscreen rule


# ============================================================ the controls

def test_every_map_control_is_present_on_the_fullscreen_page():
    view = _view()
    full = view.build_fullscreen_map(lambda: None)
    nodes = _walk(full)
    tooltips = {c.tooltip for c in nodes if isinstance(c, ft.IconButton)}
    assert {"Назад", "Збільшити", "Зменшити", "Скинути масштаб і положення"} <= tooltips
    assert any(isinstance(c, ft.IconButton) and c.tooltip in ("Показати всю Україну", "Повернутися до обраних областей")
               for c in nodes)
    modes = next(c for c in nodes if isinstance(c, ft.SegmentedButton))
    assert [seg.value for seg in modes.segments] == [m.value for m in MapMode]       # Карта / Тактична / Супутник
    assert full._map_frame in nodes and full._gesture_detector in nodes                # pan/zoom surface is in the page


def test_floating_controls_stay_clear_of_each_other_and_inside_the_screen():
    full = MovementMap(fullscreen=True)
    assert full._controls_overlay.top >= 56 and full._controls_overlay.right >= 6      # below the top bar
    assert full._attribution_overlay.bottom >= 56                                      # above the mode selector
    assert full._credits_panel.bottom > full._attribution_overlay.bottom                # panel opens above the (i)
    stack = full.content
    assert isinstance(stack, ft.Stack) and stack.expand
    assert full.border is None and full.border_radius is None and not full.padding     # edge to edge, no card


def test_zoom_pan_gestures_and_buttons_work_in_the_fullscreen_map():
    full = MovementMap(fullscreen=True)
    full.set_viewport(360, 740)
    assert not full.is_zoomed
    full.zoom_in()
    assert full.is_zoomed and not full._zoom_out_button.disabled and not full._reset_button.disabled
    centre = full._center
    full._set_view(full.zoom_steps, (centre[0] + 0.5, centre[1] + 0.5))                # a pan
    assert full._center != centre
    full.reset_view()
    assert not full.is_zoomed and full._center == full._default_center()


def test_map_mode_switching_works_and_labels_follow_the_mode():
    full = MovementMap(fullscreen=True)
    full.set_viewport(360, 740)
    for mode in (MapMode.TACTICAL, MapMode.MAP, MapMode.SATELLITE):
        full.set_map_mode(mode)
        assert full.map_mode is mode and full._canvas.shapes
    full.set_map_mode(MapMode.MAP)
    assert "OpenStreetMap" in full._attribution_text.value             # the settlement-label attribution is shown


def test_routes_and_threat_markers_are_drawn_in_the_fullscreen_map():
    view = _view()
    view.set_movements([_movement(1), _movement(2)])
    full = view.build_fullscreen_map(lambda: None)
    view.prepare_fullscreen(360, 740)
    assert len(full._movement_hit_points) == 2                          # both markers
    assert full._canvas.shapes                                          # borders, routes, arrows


# ============================================================ state is preserved

def test_zoom_position_and_mode_survive_closing_and_reopening():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    full = view.fullscreen_map
    full.set_map_mode(MapMode.TACTICAL)
    full.zoom_in()
    full.zoom_in()
    state = (full.zoom_steps, full._center, full.map_mode)
    fs.close_fullscreen_map(page, view)
    fs.open_fullscreen_map(page, view)
    assert view.fullscreen_map is full                                  # the same instance is reused
    assert (full.zoom_steps, full._center, full.map_mode) == state


def test_mode_and_overview_chosen_on_the_page_are_shown_on_the_card_afterwards():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    view.fullscreen_map.set_map_mode(MapMode.SATELLITE)
    view.fullscreen_map.set_overview(True)
    fs.close_fullscreen_map(page, view)
    assert view.movement_map.map_mode is MapMode.SATELLITE and view.movement_map.overview_active


def test_the_card_state_seeds_the_page_on_first_open():
    page, view = _Page(), _view()
    view.movement_map.set_map_mode(MapMode.TACTICAL)
    view.set_selected_regions({ODESA})
    fs.open_fullscreen_map(page, view)
    assert view.fullscreen_map.map_mode is MapMode.TACTICAL
    assert view.fullscreen_map.selected_regions == {ODESA}


def test_changes_made_while_the_page_is_closed_reach_it_on_the_next_open():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    fs.close_fullscreen_map(page, view)
    view.set_selected_regions({KYIV})
    view.set_movements([_movement(3)])
    fs.open_fullscreen_map(page, view)
    assert view.fullscreen_map.selected_regions == {KYIV}
    assert len(view.fullscreen_map._movements) == 1


def test_live_movement_updates_reach_the_open_page():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    view.set_movements([_movement(4), _movement(5)])
    assert len(view.fullscreen_map._movements) == 2


def test_the_selected_oblasts_are_not_changed_by_using_the_page():
    """Display state only: zoom/mode/overview on the page never touch what is persisted or notified."""
    page, view = _Page(), _view()
    changed = []
    view._on_selected_regions_changed = changed.append
    view.set_selected_regions({KYIV})
    fs.open_fullscreen_map(page, view)
    view.fullscreen_map.zoom_in()
    view.fullscreen_map.set_overview(True)
    fs.close_fullscreen_map(page, view)
    assert changed == [] and view._selected_regions == {KYIV}


def test_resizing_while_open_refits_the_map_to_the_new_screen():
    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    page.width, page.height = 740.0, 360.0                              # rotated
    fs.refit_open_map(page, view)
    assert (view.fullscreen_map._render_width, view.fullscreen_map._render_height) == (740.0, 360.0)
    fs.close_fullscreen_map(page, view)
    page.width, page.height = 360.0, 740.0
    fs.refit_open_map(page, view)                                       # closed: nothing happens, nothing raises


def test_ui_preferences_apply_to_the_fullscreen_map_too():
    from app.models.ui_prefs import UiPrefs

    page, view = _Page(), _view()
    fs.open_fullscreen_map(page, view)
    view.apply_ui_prefs(UiPrefs(movement_icon_percent=150, element_size_percent=120))
    assert view.fullscreen_map._movement_icon_percent == 150
    assert view.fullscreen_map._zoom_in_button.width == round(38 * 1.2)
