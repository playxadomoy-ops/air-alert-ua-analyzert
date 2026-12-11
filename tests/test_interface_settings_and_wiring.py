"""The reorganised «Налаштування інтерфейсу» screen, and ``main()``'s wiring of the new pieces.

The wiring tests run the real ``main(page)`` against a permissive fake page: they prove that the closures connect
(tapping the map preview pushes the full-screen page, the back handler pops it, Orange changes are scheduled for
saving) and that nothing in the construction path raises. They do not start the background services and say
nothing about a real device.
"""
from __future__ import annotations

import asyncio
import dataclasses
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.models.movement_models import ThreatMovement, ThreatType
from app.models.settings_models import AppSettings
from app.models.ui_prefs import ELEMENT_SIZE_RANGE, HOME_SECTIONS, UiPrefs
from app.storage.local_storage import LocalStorage
from app.ui.views.overview_view import OverviewView
from app.ui.views.settings_view import SettingsView

from .test_regional_selection import _FakeClientStorage, _FakePage


def _walk(control):
    """Every control under ``control`` in top-to-bottom (document) order."""
    seen = [control]
    for attr in ("content", "controls"):
        sub = getattr(control, attr, None)
        if sub is not None:
            for child in (sub if isinstance(sub, list) else [sub]):
                seen.extend(_walk(child))
    return seen


def _texts(control):
    return [c.value for c in _walk(control) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _form(**kw):
    return SettingsView(on_save=lambda s: None, on_reset=lambda: None, **kw)


def _subtree(control):
    yield control
    for attr in ("controls", "content"):
        child = getattr(control, attr, None)
        for c in (child if isinstance(child, list) else [child] if child is not None else []):
            if isinstance(c, ft.Control):
                yield from _subtree(c)


def _interface_card(form):
    """The "Налаштування інтерфейсу" card = the INNERMOST container whose subtree holds its title.

    Deliberately independent of how Settings is laid out around it (one long column before, three sections with a bottom
    bar now): an earlier version took the FIRST container containing the title, which silently became the scrolling
    wrapper once the screen got sections (313 controls instead of the card's 109, same card content).
    """
    holders = [c for c in _subtree(form)
               if isinstance(c, ft.Container) and "Налаштування інтерфейсу" in _texts(c)]
    return min(holders, key=lambda c: sum(1 for _ in _subtree(c)))


# ============================================================ the screen explains itself

def test_icon_text_and_element_sizes_are_three_separate_labelled_groups():
    texts = _texts(_interface_card(_form()))
    for heading in ("Значки", "Текст", "Елементи інтерфейсу", "Порядок блоків на головному екрані"):
        assert heading in texts
    # the four sliders, each named for what it changes
    for title in ("Значки руху", "Інші значки", "Розмір тексту", "Розмір елементів"):
        assert title in texts
    order = [texts.index(h) for h in ("Значки", "Текст", "Елементи інтерфейсу", "Порядок блоків на головному екрані")]
    assert order == sorted(order)                                                  # groups appear top to bottom in this order


def test_every_setting_says_what_it_changes_and_shows_its_range_and_default():
    texts = " ".join(_texts(_interface_card(_form())))
    assert "карті руху" in texts and "Тексти та цифри" in texts and "кнопки карти" in texts and "вікні області" in texts
    assert "стандарт — 100%" in texts and "менше (" in texts and "більше (" in texts


def test_the_order_section_explains_how_to_rearrange():
    form = _form()
    texts = " ".join(_texts(_interface_card(form)))
    assert "стрілки ▲ ▼" in texts and "Номер 1 — найвищий блок" in texts
    buttons = [c for c in _walk(form._order_column) if isinstance(c, ft.IconButton)]
    assert {b.tooltip for b in buttons} == {"Підняти вище", "Опустити нижче"}
    assert buttons[0].disabled and buttons[-1].disabled                            # nothing above the first / below the last


def test_the_reset_button_is_near_the_top_of_the_card_before_any_slider():
    form = _form()
    card = _interface_card(form)
    column = card.content
    reset_index = column.controls.index(form._reset_ui_button)
    assert reset_index <= 2                                                        # title, explanation, then the reset button
    assert form._reset_ui_button.text == "Повернути за замовчуванням"
    assert all(not isinstance(c, ft.Slider) for c in column.controls[:reset_index])


def test_current_values_are_shown_and_default_is_marked():
    form = _form()
    assert form._movement_value.value == "100% (стандарт)" == form._element_value.value
    form.set_ui_prefs(UiPrefs(movement_icon_percent=130, element_size_percent=110))
    assert form._movement_value.value == "130%" and form._element_value.value == "110%"
    assert form._element_slider.value == 110 and form._element_slider.min == ELEMENT_SIZE_RANGE[0]


# ============================================================ preview, live drag, commit, reset

def test_the_preview_follows_the_sliders_live_without_saving_anything():
    saved = []
    form = _form(on_ui_prefs_changed=saved.append)
    before = (form._preview_text.size, form._preview_tile.height, form._preview_icon_slot.width)
    form._text_slider.value = 120
    form._handle_ui_slider_live("text_size_percent", SimpleNamespace(control=form._text_slider))
    form._element_slider.value = 120
    form._handle_ui_slider_live("element_size_percent", SimpleNamespace(control=form._element_slider))
    form._movement_slider.value = 150
    form._handle_ui_slider_live("movement_icon_percent", SimpleNamespace(control=form._movement_slider))
    assert form._preview_text.size > before[0] and form._preview_tile.height > before[1] and form._preview_icon_slot.width > before[2]
    assert form._text_value.value == "120%" and saved == []                          # dragging only previews
    assert form.ui_prefs == UiPrefs()                                              # the stored prefs are untouched until release


def test_releasing_a_slider_commits_validates_and_notifies_once():
    saved = []
    form = _form(on_ui_prefs_changed=saved.append)
    form._element_slider.value = 115
    form._handle_ui_slider_commit("element_size_percent", SimpleNamespace(control=form._element_slider))
    assert [p.element_size_percent for p in saved] == [115]
    form._element_slider.value = 5000
    form._handle_ui_slider_commit("element_size_percent", SimpleNamespace(control=form._element_slider))
    assert saved[-1].element_size_percent == ELEMENT_SIZE_RANGE[3]                 # out of range -> the default, never garbage


def test_reset_restores_every_size_and_the_original_order_and_nothing_else():
    saved = []
    form = _form(on_ui_prefs_changed=saved.append)
    form.set_ui_prefs(UiPrefs(140, 80, 110, ("map", "status", "statistics", "tiles", "messages"), 115))
    form._reset_ui_button.on_click(None)
    assert form.ui_prefs == UiPrefs() and saved[-1] == UiPrefs()
    assert form._movement_value.value == "100% (стандарт)" and form._preview_tile.height == round(64 * 0.7, 1)


def test_reordering_moves_a_section_and_keeps_the_sizes():
    saved = []
    form = _form(on_ui_prefs_changed=saved.append)
    form.set_ui_prefs(UiPrefs(element_size_percent=110))
    form._move_section(HOME_SECTIONS[1], -1)
    assert saved[-1].home_section_order[0] == HOME_SECTIONS[1] and saved[-1].element_size_percent == 110


def test_the_settings_screen_itself_is_never_scaled():
    form = _form()
    form.set_ui_prefs(UiPrefs(text_size_percent=120, element_size_percent=120))
    texts = [c for c in _walk(form) if isinstance(c, ft.Text) and c is not form._preview_text and c is not form._preview_sub
             and c is not form._preview_tile_text]
    assert all(c.size is None or c.size < 30 for c in texts)
    assert form._text_value.size == 13                                             # the value label stays readable


def test_preferences_survive_an_app_restart_including_the_new_element_size():
    store = _FakeClientStorage()
    prefs = UiPrefs(130, 90, 110, ("map", "status", "statistics", "tiles", "messages"), 115)

    async def run():
        await LocalStorage(_FakePage(store)).save_settings(dataclasses.replace(AppSettings.default(), ui_prefs=prefs))
        return await LocalStorage(_FakePage(store)).load_settings()

    assert asyncio.run(run()).ui_prefs == prefs


def test_applying_prefs_updates_home_numbers_and_order_together():
    overview = OverviewView()
    overview.resize(360)
    overview.apply_ui_prefs(UiPrefs(text_size_percent=110, element_size_percent=115,
                                    home_section_order=("map", "status", "statistics", "tiles", "messages")))
    assert overview.section_order[0] == "map"
    assert overview.threat_card._square.height == pytest.approx(64 * 1.15, abs=0.11)


# ============================================================ main() wiring

def _run_main():
    import main as app_main

    made = {}
    for name in ("MovementView", "SettingsView", "OverviewView"):
        cls = getattr(app_main, name)
        setattr(app_main, name, lambda *a, _c=cls, _n=name, **k: made.setdefault(_n, _c(*a, **k)))
    page = MagicMock()
    page.width, page.height, page.media = 360.0, 740.0, None
    page.overlay, page.controls, page.views = [], [], [ft.View()]
    page.platform = ft.PagePlatform.ANDROID
    tasks, opened = [], []
    page.run_task = lambda fn, *a, **k: tasks.append((fn, a, k))
    page.add = lambda *c: page.controls.extend(c)
    page.open = opened.append
    try:
        asyncio.run(app_main.main(page))
    finally:
        for name in ("MovementView", "SettingsView", "OverviewView"):
            import app.ui.views.movement_view as mvm, app.ui.views.settings_view as sev, app.ui.views.overview_view as ovv
            setattr(app_main, name, {"MovementView": mvm.MovementView, "SettingsView": sev.SettingsView,
                                     "OverviewView": ovv.OverviewView}[name])
    return app_main, page, made, tasks, opened


def test_main_builds_and_the_preview_tap_opens_the_fullscreen_page_and_back_closes_it():
    _, page, made, _, _ = _run_main()
    movement_view = made["MovementView"]
    assert callable(page.on_view_pop)
    movement_view.movement_map._handle_map_tap_up(SimpleNamespace(local_x=100.0, local_y=80.0))
    assert [v.route for v in page.views] == [None, "/movement-map"]
    assert movement_view.fullscreen_map._render_height == 740.0
    page.on_view_pop(None)
    assert [v.route for v in page.views] == [None]


def test_main_feeds_the_real_page_width_to_the_home_cards():
    _, page, made, _, _ = _run_main()
    assert made["OverviewView"].threat_card.metrics.required_width <= \
        360 - 2 * 16 - 2 * 20 - 2 + 0.5                                              # fits a 360 dp phone's card


def test_main_schedules_saving_when_an_orange_setting_changes():
    _, _, made, tasks, _ = _run_main()
    card = made["SettingsView"]._orange_card
    card._enabled.value = True
    card._handle_switch(None)
    fn, args, _ = tasks[-1]
    assert fn.__name__ == "_persist_orange_prefs" and args[0].enabled is True


def test_movement_dialog_shows_the_geo_assessment_only_when_given():
    import main as app_main

    page = MagicMock()
    shown = []
    page.open = shown.append
    movement = ThreatMovement(id="1", threat_type=ThreatType.SHAHED, channel_username="@c", received_at=datetime(2026, 11, 25),
                              text="t", origin_name="а", destination_name="б")
    app_main._show_movement_dialog(page, movement)
    assert not any("Геопривʼязка" in str(t) for t in _texts(shown[-1].content))
    app_main._show_movement_dialog(page, movement, geo_note="Не підтверджено: тест")
    joined = " ".join(_texts(shown[-1].content))
    assert "Геопривʼязка" in joined and "Не підтверджено: тест" in joined


# ============================================================ regression: the card contract survives the Settings sections

def test_the_locator_returns_the_card_itself_not_a_wrapper_around_it():
    form = _form()
    card = _interface_card(form)
    assert card.content.controls[0].value == "Налаштування інтерфейсу"      # the title is the card's own first child
    assert sum(1 for _ in _subtree(card)) < 200                              # a wrapper would hold the whole screen (300+)
    assert card in form._tab_bodies["interface"].controls                    # a direct child of the Interface section


def test_the_card_lives_only_in_the_interface_section_and_nowhere_else():
    form = _form()
    card = _interface_card(form)
    owners = [k for k, body in form._tab_bodies.items() if any(c is card for c in _subtree(body))]
    assert owners == ["interface"]


def test_the_card_still_has_every_control_it_had_before_the_sections_existed():
    """Snapshot of the card's contract: the three groups, four sliders, order list and the reset button, in this order."""
    card = _interface_card(_form())
    texts = _texts(card)
    for heading in ("Налаштування інтерфейсу", "Значки", "Текст", "Елементи інтерфейсу",
                    "Порядок блоків на головному екрані"):
        assert heading in texts, heading
    controls = list(_subtree(card))
    sliders = [c for c in controls if isinstance(c, ft.Slider)]
    reset = next(c for c in controls if isinstance(c, ft.TextButton) and c.text == "Повернути за замовчуванням")
    assert len(sliders) == 4
    assert controls.index(reset) < controls.index(sliders[0])               # reset is above every slider


def test_interface_values_are_not_lost_when_the_user_visits_other_sections():
    form = _form()
    card = _interface_card(form)
    slider = next(c for c in _subtree(card) if isinstance(c, ft.Slider))
    slider.value = ELEMENT_SIZE_RANGE[1]
    for tab in ("notifications", "regions", "interface"):
        form.select_tab(tab)
    assert _interface_card(form) is card and slider.value == ELEMENT_SIZE_RANGE[1]
