"""Рух загроз: map card (+ mode selector), active messages, "Вибрати області" -- order, controls, heights."""

from __future__ import annotations

import flet as ft
import pytest

from app.ui.components import map_tab_layout as layout
from app.ui.components.movement_map import MapMode, MovementMap, MODE_LABELS
from app.ui.theme import colors as theme
from app.ui.views.movement_view import MovementView


def _walk(c):
    yield c
    for attr in ("content", "controls"):
        sub = getattr(c, attr, None)
        if sub is None:
            continue
        for child in (sub if isinstance(sub, (list, tuple)) else [sub]):
            yield from _walk(child)


def test_blocks_are_in_the_required_order():
    v = MovementView(on_open_fullscreen=lambda: None)
    assert v.controls == [v.movement_map, v._messages_card, v._regions_card]


def test_map_card_order_title_map_selector():
    m = MovementMap(on_open_fullscreen=lambda: None)
    rows = m.content.controls
    assert rows[1] is m._map_frame
    assert m._mode_selector in _walk(rows[2])                     # selector directly under the map
    assert [s.label.value for s in m._mode_selector.segments] == ["Стандартна", "Тактична", "Супутник"]
    assert MODE_LABELS[MapMode.MAP] == "Стандартна"


def test_card_buttons_are_a_row_fullscreen_plus_minus_in_the_map_corner():
    m = MovementMap(on_open_fullscreen=lambda: None)
    row = m._controls_overlay.content
    assert isinstance(row, ft.Row)
    assert row.controls == [m._open_fullscreen_button, m._zoom_in_button, m._zoom_out_button]
    assert m._controls_overlay.right is not None and m._controls_overlay.top is not None
    assert m._controls_overlay in m._viewport.controls            # on the map, not beside it
    assert m._overview_button not in _walk(m) and m._reset_button not in _walk(m)


def test_banner_does_not_run_under_the_three_buttons():
    m = MovementMap(on_open_fullscreen=lambda: None)
    m.resize(360)
    assert m._banner.left + m._banner.width + 3 * 38 + 8 + 6 <= m._render_width + 6


def test_zoom_out_alone_returns_to_the_default_view_so_page_scrolling_comes_back():
    locks = []
    v = MovementView(on_zoom_lock_changed=locks.append)
    mm = v.movement_map
    mm.zoom_in(); mm.zoom_in()
    assert locks[-1] is True
    mm.zoom_out(); mm.zoom_out(); mm.zoom_out()
    assert not mm.is_zoomed and locks[-1] is False


def test_area_block_is_one_button_that_asks_the_app_to_open_the_regions_settings():
    calls = []
    v = MovementView(on_choose_regions=lambda: calls.append(1))
    buttons = [c for c in _walk(v._regions_card) if isinstance(c, (ft.ElevatedButton, ft.Chip))]
    assert [b.text for b in buttons] == ["Вибрати області"]
    buttons[0].on_click(None)
    assert calls == [1]
    # Dark fill (the same SURFACE as the list rows) instead of the bright blue; height unchanged (48).
    assert (buttons[0].bgcolor, buttons[0].height) == (theme.SURFACE, 48)
    assert buttons[0].icon == ft.Icons.MAP_ROUNDED and buttons[0].color == ft.Colors.WHITE and buttons[0].expand
    assert v._regions_card.bgcolor == theme.SURFACE_ELEVATED and v._regions_card.border_radius == theme.RADIUS_LG


def test_selection_logic_is_unchanged():
    from app.models.alert_models import Region
    v = MovementView()
    v.set_selected_regions({Region.KYIV_OBLAST})
    assert v.movement_map.selected_regions == {Region.KYIV_OBLAST}


def test_messages_list_scrolls_inside_its_card():
    v = MovementView()
    assert v._list_column.scroll == ft.ScrollMode.AUTO and v._list_column.expand
    assert v._messages_card.height


@pytest.mark.parametrize("h", [560, 640, 760, 900, 1100, 1400])
def test_heights_add_up_and_the_map_is_the_largest(h):
    t = layout.tab_heights(h)
    total = t.map_frame + layout.MAP_CARD_CHROME + t.messages + layout.AREA_CARD_H + 2 * layout.BLOCK_SPACING
    assert t.map_frame >= layout.MIN_MAP_FRAME_H and t.messages >= layout.MIN_MESSAGES_H
    if not t.overflows:
        assert total <= h - layout.PAGE_OVERHEAD + 0.6
    if h >= 760:
        assert t.map_frame >= t.messages          # the map stays the largest block
        assert not t.overflows


def test_view_resize_sizes_the_map_frame_and_messages_card():
    v = MovementView(on_open_fullscreen=lambda: None)
    v.resize(360, 800)
    t = layout.tab_heights(800)
    assert v.movement_map.card_height == t.map_frame
    assert v.movement_map._map_frame.height == t.map_frame
    assert (v.movement_map._render_width, v.movement_map._render_height) == pytest.approx(
        (v.movement_map._available_width(), t.map_frame))
    assert v._messages_card.height == pytest.approx(t.messages, abs=1.0)
    v.resize(360, 1000)
    assert v.movement_map.card_height > t.map_frame            # more room -> bigger map


def test_without_a_page_height_the_map_sizes_itself_as_before():
    v = MovementView()
    v.resize(360, None)
    assert v.movement_map.card_height is None
