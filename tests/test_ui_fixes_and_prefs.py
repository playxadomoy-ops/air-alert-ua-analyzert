"""Mobile UI fixes: Home layout, removed official card, icon sizing, Ukraine overview toggle, interface settings.

These are structural/unit tests on the real Flet control trees (no device, no renderer): they check the data and
layout properties the fixes rely on. They do NOT prove how a phone draws the result.
"""
from __future__ import annotations

import asyncio
import dataclasses
from datetime import datetime

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.settings_models import AppSettings
from app.models.ui_prefs import HOME_SECTIONS, UiPrefs
from app.storage.local_storage import LocalStorage
from app.ui.components import icon_sizing as sz
from app.ui.components.icon_glyph import icon_glyph
from app.ui.components.movement_map import MovementMap
from app.ui.components.threat_card import ThreatCard
from app.ui.text_scale import apply_text_scale, base_size
from app.ui.views.movement_view import MovementView
from app.ui.views.overview_view import OverviewView
from app.ui.views.settings_view import SettingsView
from app.ukraine_geo import VIEWBOX_HEIGHT, VIEWBOX_WIDTH

from .test_regional_selection import KYIV, ODESA, _FakeClientStorage, _FakePage

PHONE_PAGE_WIDTH = 360.0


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


def _texts(control):
    return [c.value for c in _walk(control) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _movement(kind=ThreatType.SHAHED, i=0, origin=(300.0, 200.0), dest=(340.0, 230.0), **kw):
    return ThreatMovement(
        id=str(i), threat_type=kind, channel_username="@c", received_at=datetime(2026, 11, 22, 12, 0, i % 60),
        text="t", origin_name="А", destination_name="Б", origin_point=origin, destination_point=dest, **kw,
    )


# ============================================================ Task 1: Home layout

def test_threat_card_restored_layout_clock_left_indicators_right_each_in_a_fixed_width_column():
    """The ORIGINAL arrangement (reference screenshot): title line, then the clock box beside the two indicators.

    The overflow root cause was columns as wide as their widest text; every column now has a fixed width."""
    card = ThreatCard()
    rows = [c for c in _walk(card) if isinstance(c, ft.Row) and card._time_box in c.controls]
    assert len(rows) == 1                                              # the clock shares ONE row with the indicators
    assert card._indicators_row in rows[0].controls
    assert rows[0].alignment == ft.MainAxisAlignment.SPACE_BETWEEN
    title_column = card.content
    assert isinstance(title_column.controls[0], ft.Text) and title_column.controls[0].value == "тривога"
    for column, tile in ((card._indicator_column_risk, card._square), (card._indicator_column_threat, card._threat_square)):
        assert tile in column.controls
        assert isinstance(column.width, (int, float)) and column.width >= tile.width   # fixed, never "as wide as the text"
    assert card.padding == 20                                          # the original card padding


def test_threat_card_has_no_fixed_width_wider_than_a_narrow_phone_could_hold():
    card = ThreatCard()
    widths = [c.width for c in _walk(card) if isinstance(getattr(c, "width", None), (int, float))]
    assert all(w <= 120 for w in widths)                               # nothing fixed that could force an overflow
    texts = [c for c in _walk(card) if isinstance(c, ft.Text)]
    for t in (card._status_text, card._threat_status_text, card._risk_label, card._threat_label):
        assert t.max_lines == 2 and t.overflow == ft.TextOverflow.ELLIPSIS   # long labels wrap/ellipsise in place
    assert card._risk_percent_text._get_attr("nowrap") is True       # never split (Flet 0.28.3's no_wrap getter reads the wrong key)


def test_threat_card_text_still_updates_after_layout_change():
    from app.models.alert_models import RiskLevel
    from .test_home_statistics_and_risk import _service, _state

    svc = _service()
    svc.apply_server_threat_state(_state(score=100.0))
    card = ThreatCard()
    card.update_snapshot(svc.snapshot())
    assert card._risk_percent_text.value == "100%"


# ============================================================ Task 2: official card removed from Home

def test_home_has_no_official_alert_card_but_keeps_the_status_card_and_data():
    from .test_home_statistics_and_risk import _service, _state
    from .test_regional_selection import _regions

    overview = OverviewView()
    assert "Офіційна тривога" not in _texts(overview)
    assert overview.threat_card in overview.controls
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    overview.update_snapshot(svc.snapshot())                           # still accepts the snapshot without the card
    assert svc.snapshot().region_alert_state == "alert"                # official data/processing untouched


# ============================================================ Task 3: icon sizing

@pytest.mark.parametrize("percent", [70, 100, 150, 500, 1])
@pytest.mark.parametrize("scale", [0.05, 0.4, 0.9, 3.0, 50.0])
@pytest.mark.parametrize("overview", [False, True])
@pytest.mark.parametrize("mult", [0.9, 1.0, 1.18])
def test_map_icon_size_is_always_within_hard_limits(percent, scale, overview, mult):
    px = sz.map_icon_px(percent, scale, overview=overview, type_multiplier=mult)
    assert sz.MAP_ICON_MIN_PX <= px <= sz.MAP_ICON_MAX_PX


def test_map_icons_respond_to_zoom_and_overview_is_smaller():
    wide, tight = sz.map_icon_px(100, 0.3), sz.map_icon_px(100, 3.0)
    assert tight > wide                                                # more magnified crop -> larger icon
    assert sz.map_icon_px(100, 3.0, overview=True) < sz.map_icon_px(100, 3.0)
    assert sz.map_icon_px(70, 1.0) < sz.map_icon_px(100, 1.0) < sz.map_icon_px(150, 1.0)


def test_default_icons_are_smaller_than_the_old_unbounded_maximum():
    old_max = 2 * 17.0 * 1.3 * 1.02 * 1.18                             # old formula at its largest zoom factor (~53 px)
    assert sz.map_icon_px(100, 50.0, type_multiplier=sz.SHAHED_MULTIPLIER) < old_max * 0.8


def test_tap_radius_never_below_finger_size():
    assert sz.tap_radius_px(16) >= sz.MIN_TAP_RADIUS_PX


def test_list_and_general_icon_sizes_are_clamped_and_glyph_guard_holds():
    assert sz.LIST_ICON_MIN_PX <= sz.list_icon_px(1) <= sz.list_icon_px(10_000) <= sz.LIST_ICON_MAX_PX
    assert sz.GENERAL_ICON_MIN_PX <= sz.general_icon_px(1) <= sz.general_icon_px(10_000) <= sz.GENERAL_ICON_MAX_PX
    huge = icon_glyph("icons/shahed_uav.svg", "#fff", size=500)
    assert huge.width == huge.height == sz.GLYPH_MAX_PX
    assert huge.clip_behavior == ft.ClipBehavior.HARD_EDGE
    assert huge.content.width == sz.GLYPH_MAX_PX


def _map_with(movements, regions=frozenset(), percent=100, width=PHONE_PAGE_WIDTH):
    m = MovementMap()
    m.resize(width)
    m.set_selected_regions(set(regions))
    m.set_ui_prefs(UiPrefs(movement_icon_percent=percent))
    m.update_movements(movements)
    return m


def _icon_boxes(m):
    return [c for c in m._overlay_stack.controls if isinstance(c, ft.Container) and c.rotate is not None]


@pytest.mark.parametrize("regions", [set(), {Region.KYIV_OBLAST}, {Region.LVIV, Region.ODESA}])
@pytest.mark.parametrize("percent", [70, 100, 150])
def test_rendered_map_icons_stay_within_limits_in_every_view(regions, percent):
    movements = [_movement(k, i) for i, k in enumerate([ThreatType.SHAHED, ThreatType.MISSILE, ThreatType.AIRCRAFT, ThreatType.UAV])]
    for overview in (False, True):
        m = _map_with(movements, regions, percent)
        m.set_overview(overview)
        boxes = _icon_boxes(m)
        assert len(boxes) == len(movements)
        for b in boxes:
            assert sz.MAP_ICON_MIN_PX <= b.width == b.height <= sz.MAP_ICON_MAX_PX
            assert b.content.width == b.width and b.clip_behavior == ft.ClipBehavior.HARD_EDGE


def test_movement_direction_is_still_drawn_and_icon_is_rotated_to_it():
    m = _map_with([_movement(origin=(300.0, 200.0), dest=(400.0, 200.0))])
    box, = _icon_boxes(m)
    assert box.rotate.angle == pytest.approx(0.0)                     # heading +x
    assert any(type(s).__name__ == "Line" for s in m._canvas.shapes)  # dashed arrow


def test_pin_labels_stay_inside_the_map_in_the_tactical_mode():
    from app.ui.components.movement_map import MapMode

    movements = [_movement(i=i, origin=(300.0 + 6 * i, 200.0), dest=(310.0 + 6 * i, 205.0)) for i in range(6)]
    m = MovementMap()
    m.resize(PHONE_PAGE_WIDTH)
    m.set_map_mode(MapMode.TACTICAL)
    m.update_movements(movements)
    labels = [c for c in m._overlay_stack.controls if isinstance(c, ft.Container) and c.rotate is None and c.left is not None]
    assert labels
    for lab in labels:
        assert 0 <= lab.left <= m._render_width and 0 <= lab.top <= m._render_height


def test_list_icons_follow_the_movement_icon_preference():
    view = MovementView()
    view.set_movements([_movement()])
    glyph = lambda: next(c for c in _walk(view._list_column) if isinstance(c, ft.Container) and c.clip_behavior is not None and c.width)
    default_px = glyph().width
    view.apply_ui_prefs(UiPrefs(movement_icon_percent=150))
    assert glyph().width > default_px
    view.apply_ui_prefs(UiPrefs())
    assert glyph().width == default_px


# ============================================================ Task 4: Ukraine overview toggle

def test_toggle_button_keeps_its_opposite_arrows_icon_but_is_not_on_the_card():
    """The swap-arrows (overview) and reset-view arrows are gone from the card; the full-screen page keeps them."""
    m = MovementMap()
    assert m._overview_button not in _walk(m) and m._reset_button not in _walk(m)
    assert m._overview_button.icon == ft.Icons.SWAP_HORIZ_ROUNDED
    full = MovementMap(fullscreen=True)
    assert full._overview_button in _walk(full) and full._reset_button in _walk(full)


def test_overview_shows_whole_country_and_all_movements_then_returns_unchanged():
    movements = [_movement(i=1, origin=(100.0, 100.0), dest=(140.0, 120.0)),
                 _movement(i=2, origin=(600.0, 300.0), dest=(640.0, 330.0))]
    selected = {Region.KYIV_OBLAST}
    m = _map_with(movements, selected)
    before = (m._projection.cache_key, m._render_width, m._render_height, len(m._canvas.shapes))

    m.set_overview(True)
    assert m.overview_active
    assert m._render_height == pytest.approx(m._render_width / (VIEWBOX_WIDTH / VIEWBOX_HEIGHT))   # whole country
    assert len(_icon_boxes(m)) == 2                                    # movements far outside the selection are shown
    assert m._projection.cache_key != before[0]

    m.set_overview(False)
    after = (m._projection.cache_key, m._render_width, m._render_height, len(m._canvas.shapes))
    assert after == before                                            # previous view restored exactly


def test_selection_changed_during_overview_applies_when_returning():
    m = _map_with([_movement()], {Region.KYIV_OBLAST})
    m.set_overview(True)
    whole_height = m._render_height
    m.set_selected_regions({Region.ODESA})
    assert m.overview_active and m._render_height == pytest.approx(whole_height)   # still the whole country
    m.set_overview(False)
    assert m._selected_regions == {Region.ODESA} and m._render_height != pytest.approx(whole_height)


def test_overview_callback_reports_state():
    states = []
    m = MovementMap(on_overview_changed=states.append)
    m.resize(PHONE_PAGE_WIDTH)
    m.set_overview(True); m.set_overview(True); m.set_overview(False)
    assert states == [True, False]


def test_overview_allows_tapping_any_oblast_but_selected_view_still_gates_it():
    from app.ukraine_geo import REGION_RINGS

    def center(region):
        pts = [p for ring in REGION_RINGS[region] for p in ring]
        return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)

    tapped = []
    m = MovementMap(on_region_tap=tapped.append)
    m.resize(PHONE_PAGE_WIDTH)
    m.set_selected_regions({Region.KYIV_OBLAST})
    far = Region.LVIV
    fx, fy = center(far)

    def tap(x, y):                                      # (x, y) are surface pixels; taps arrive in window pixels
        vx, vy = m.surface_to_view(x, y)
        m._handle_map_tap_up(type("E", (), {"local_x": vx, "local_y": vy})())

    px, py = m._to_pixels((fx, fy))
    tap(px, py)
    assert tapped == []                                                # outside the selection: ignored (unchanged rule)
    m.set_overview(True)
    px, py = m._to_pixels((fx, fy))
    tap(px, py)
    assert tapped and tapped[-1] is not None                           # overview: every oblast is tappable


def test_tapping_an_icon_in_overview_opens_that_movement():
    got = []
    m = MovementMap(on_movement_tap=got.append)
    m.resize(PHONE_PAGE_WIDTH)
    mv = _movement(origin=(300.0, 200.0), dest=(340.0, 230.0))
    m.update_movements([mv])
    m.set_overview(True)
    x, y, _, _ = m._movement_hit_points[0]
    x, y = m.surface_to_view(x, y)
    m._handle_map_tap_up(type("E", (), {"local_x": x, "local_y": y})())
    assert got == [mv]


# ============================================================ Task 5: interface settings

def test_defaults_and_roundtrip():
    d = UiPrefs()
    assert d.is_default and d.home_section_order == HOME_SECTIONS
    custom = UiPrefs(120, 110, 90, ("map", "status", "statistics", "tiles", "messages"))
    assert UiPrefs.from_dict(custom.to_dict()) == custom


@pytest.mark.parametrize("bad", [None, "x", 5, [], {"movement_icon_percent": "big"}, {"movement_icon_percent": True},
                                 {"movement_icon_percent": float("nan")}, {"movement_icon_percent": 10_000},
                                 {"movement_icon_percent": -3}, {"text_size_percent": 999}])
def test_invalid_stored_values_fall_back_to_defaults(bad):
    assert UiPrefs.from_dict(bad) == UiPrefs()


@pytest.mark.parametrize("order", [["status"], list(HOME_SECTIONS) + ["map"], ["a", "b", "c", "d", "e"],
                                   ["status", "status", "map", "tiles", "messages"], "status", None, 7])
def test_invalid_section_orders_never_drop_or_duplicate_a_section(order):
    assert UiPrefs.from_dict({"home_section_order": order}).home_section_order == HOME_SECTIONS


def test_one_bad_field_does_not_reset_the_others():
    p = UiPrefs.from_dict({"movement_icon_percent": 130, "general_icon_percent": "bad", "text_size_percent": 110})
    assert (p.movement_icon_percent, p.general_icon_percent, p.text_size_percent) == (130, 100, 110)


def test_values_snap_to_their_step_and_stay_in_range():
    assert UiPrefs.from_dict({"movement_icon_percent": 104}).movement_icon_percent == 100
    assert UiPrefs.from_dict({"movement_icon_percent": 106}).movement_icon_percent == 110
    assert UiPrefs.from_dict({"text_size_percent": 120.0}).text_size_percent == 120


def test_moved_is_clamped_and_keeps_every_section():
    p = UiPrefs().moved("status", -1)
    assert p.home_section_order == HOME_SECTIONS
    p = UiPrefs().moved("status", 99)
    assert p.home_section_order[-1] == "status" and sorted(p.home_section_order) == sorted(HOME_SECTIONS)
    assert UiPrefs().moved("nope", 1) == UiPrefs()


def test_old_settings_without_ui_prefs_load_with_defaults_and_damaged_blob_is_ignored():
    legacy = AppSettings.default().to_dict()
    legacy.pop("ui_prefs")
    assert AppSettings.from_dict(legacy).ui_prefs == UiPrefs()
    legacy["ui_prefs"] = "garbage"
    assert AppSettings.from_dict(legacy).ui_prefs == UiPrefs()


def test_ui_prefs_persist_across_a_restart_and_a_bad_stored_value_is_replaced():
    store = _FakeClientStorage()
    prefs = UiPrefs(130, 90 + 0 * 1 if False else 90, 110, ("messages", "map", "status", "statistics", "tiles"))

    async def run():
        await LocalStorage(_FakePage(store)).save_settings(dataclasses.replace(AppSettings.default(), ui_prefs=prefs))
        first = await LocalStorage(_FakePage(store)).load_settings()    # "restart"
        stored = store.data["air_alert.settings"]
        stored["ui_prefs"]["movement_icon_percent"] = 99999              # corrupt one value on disk
        second = await LocalStorage(_FakePage(store)).load_settings()
        return first, second

    first, second = asyncio.run(run())
    assert first.ui_prefs == prefs
    assert second.ui_prefs.movement_icon_percent == 100 and second.ui_prefs.text_size_percent == 110


def test_home_order_is_applied_and_reset_restores_the_original_layout():
    overview = OverviewView()
    original = list(overview.controls)
    assert overview.section_order == HOME_SECTIONS
    overview.apply_ui_prefs(UiPrefs().moved("messages", -4))
    assert overview.section_order[0] == "messages" and len(overview.controls) == 5
    assert set(overview.controls) == set(original)                    # nothing lost, nothing duplicated
    overview.apply_ui_prefs(UiPrefs())
    assert overview.controls == original


def test_invalid_order_passed_to_the_view_is_ignored():
    overview = OverviewView()
    bad = object.__new__(UiPrefs)                                     # bypass validation to simulate a bad value
    object.__setattr__(bad, "movement_icon_percent", 100)
    object.__setattr__(bad, "general_icon_percent", 100)
    object.__setattr__(bad, "text_size_percent", 100)
    object.__setattr__(bad, "home_section_order", ("status",))
    overview.apply_ui_prefs(bad)
    assert overview.section_order == HOME_SECTIONS


def test_text_scale_is_relative_to_original_and_100_restores_it():
    overview = OverviewView()
    texts = [c for c in _walk(overview.threat_card) if isinstance(c, ft.Text)]
    originals = [t.size for t in texts]
    for pct in (120, 85, 110, 100):
        overview.apply_ui_prefs(UiPrefs(text_size_percent=pct))
    assert [t.size for t in texts] == originals                       # no drift after several changes
    overview.apply_ui_prefs(UiPrefs(text_size_percent=120))
    assert all(t.size >= o for t, o in zip(texts, originals)) and any(t.size > o for t, o in zip(texts, originals))
    assert all(base_size(t) is not None for t in texts)


def test_new_feed_rows_get_the_current_text_scale():
    from app.models.channel_models import ChannelMessage
    import inspect

    overview = OverviewView()
    overview.apply_ui_prefs(UiPrefs(text_size_percent=120))
    params = inspect.signature(ChannelMessage).parameters
    msg = ChannelMessage(**{k: v for k, v in dict(channel_username="@c", text="hello", received_at=datetime.now(),
                                                  risk_contribution=0.0).items() if k in params})
    assert overview.add_message(msg, key="k1")
    row = overview._messages_list.controls[-1]
    body = [t for t in _walk(row) if isinstance(t, ft.Text) and t.value == "hello"][0]
    assert body.size == 12 * 1.2 or body.size == pytest.approx(14.5, abs=0.5)


def test_settings_view_has_the_interface_section_and_reset_button():
    texts = _texts(SettingsView(on_save=lambda s: None, on_reset=lambda: None))
    assert "Налаштування інтерфейсу" in texts and "Повернути за замовчуванням" in " ".join(
        getattr(c, "text", "") or "" for c in _walk(SettingsView(on_save=lambda s: None, on_reset=lambda: None)))


def _form(cb=None):
    return SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_ui_prefs_changed=cb)


def _reset_button(form):
    return next(c for c in _walk(form) if getattr(c, "text", None) == "Повернути за замовчуванням")


def test_slider_commit_reorder_and_reset_flow_through_the_callback():
    got = []
    form = _form(got.append)
    form.set_settings(AppSettings.default())
    form._handle_ui_slider_commit("movement_icon_percent", type("E", (), {"control": type("C", (), {"value": 130})()})())
    assert got[-1].movement_icon_percent == 130 and form.ui_prefs.movement_icon_percent == 130
    form._move_section("map", -1)
    assert got[-1].home_section_order[1] == "map"
    form._handle_ui_slider_commit("text_size_percent", type("E", (), {"control": type("C", (), {"value": 5000})()})())
    assert got[-1].text_size_percent == 100                           # out-of-range value rejected -> default
    _reset_button(form).on_click(None)
    assert got[-1] == UiPrefs() and form._text_slider.value == 100 and form._movement_slider.value == 100
    assert form._order_column.controls[0].content.controls[0].value.startswith("1. Статус")


def test_reorder_buttons_are_disabled_at_the_ends():
    form = _form()
    buttons = [c for c in _walk(form._order_column) if isinstance(c, ft.IconButton)]
    assert buttons[0].disabled and buttons[-1].disabled and not buttons[1].disabled


def test_saving_the_form_keeps_ui_prefs():
    saved = []
    form = SettingsView(on_save=saved.append, on_reset=lambda: None)
    prefs = UiPrefs(120, 100, 105)
    form.set_settings(dataclasses.replace(AppSettings.default(), ui_prefs=prefs))
    form._handle_save(None)
    assert saved[-1].ui_prefs == prefs


def test_slider_ranges_are_bounded_and_have_defaults_inside():
    form = _form()
    for s in (form._movement_slider, form._general_slider, form._text_slider):
        assert s.min < s.value < s.max and s.divisions >= 3
