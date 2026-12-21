"""Settings: three bottom buttons (Області та райони / Сповіщення / Інтерфейс), only inside Settings.

What is checked: which settings live in which section (each in exactly one), that only the chosen section is shown,
that the selected button is visibly marked, that switching sections never changes a stored or unsaved value, that the
buttons are not part of Home or any global navigation, and the layout properties that keep them usable on small
screens. What is NOT checked (no device/screenshots here): the actual pixels on a phone.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.models.settings_models import AppSettings
from app.ui.views import settings_view as sv
from app.ui.views.settings_view import (
    SETTINGS_TABS, TAB_INTERFACE, TAB_NOTIFICATIONS, TAB_REGIONS, SettingsView,
)

APP_DIR = Path(__file__).resolve().parent.parent
LABELS = ["Області та райони", "Сповіщення", "Інтерфейс"]


def _form(saved: list | None = None) -> SettingsView:
    return SettingsView(on_save=(saved.append if saved is not None else (lambda s: None)), on_reset=lambda: None)


def _walk(control):
    yield control
    for attr in ("controls", "content"):
        child = getattr(control, attr, None)
        for c in (child if isinstance(child, list) else [child] if child is not None else []):
            if isinstance(c, ft.Control):
                yield from _walk(c)


def _ids(control) -> set[int]:
    return {id(c) for c in _walk(control)}


def _texts(control) -> list[str]:
    return [c.value for c in _walk(control) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _button_label(button: ft.Container) -> str:
    return button.content.controls[1].value


# ------------------------------------------------------------------------------------------------ the three buttons

def test_there_are_exactly_three_buttons_with_the_required_labels_and_icons():
    form = _form()
    assert [t[1] for t in SETTINGS_TABS] == LABELS
    assert [_button_label(b) for b in form._tab_buttons.values()] == LABELS
    for button in form._tab_buttons.values():
        icon = button.content.controls[0]
        assert isinstance(icon, ft.Icon) and icon.name and button.tooltip in LABELS
    assert len({t[2] for t in SETTINGS_TABS}) == 3                 # three different icons


def test_the_buttons_are_fixed_at_the_bottom_outside_the_scrolling_content():
    form = _form()
    assert form.controls[-1] is form._nav_bar and len(form.controls) == 2
    assert form._nav_row.controls == list(form._tab_buttons.values())
    assert not (_ids(form._nav_bar) & _ids(form._content_scroller))          # not inside what scrolls
    assert form._content_scroller.scroll is not None and form._nav_row.scroll is None
    assert form.controls[0].expand is True                                   # content takes the rest; bar keeps its height
    assert not form._nav_bar.expand


def test_regions_is_selected_first_and_only_its_content_is_visible():
    form = _form()
    assert form.active_tab == TAB_REGIONS
    assert [(k, b.visible) for k, b in form._tab_bodies.items()] == [
        (TAB_REGIONS, True), (TAB_NOTIFICATIONS, False), (TAB_INTERFACE, False)]


@pytest.mark.parametrize("tab", [TAB_REGIONS, TAB_NOTIFICATIONS, TAB_INTERFACE])
def test_selecting_a_button_shows_only_its_section_and_marks_it(tab):
    form = _form()
    form.select_tab(tab)
    assert form.active_tab == tab
    assert [k for k, b in form._tab_bodies.items() if b.visible] == [tab]
    selected = form._tab_buttons[tab]
    others = [b for k, b in form._tab_buttons.items() if k != tab]
    assert selected.bgcolor is not None and all(b.bgcolor is None for b in others)       # tinted background
    assert selected.content.controls[1].color == sv.theme.ACCENT_BLUE                    # label + icon highlighted
    assert selected.content.controls[0].color == sv.theme.ACCENT_BLUE
    assert all(b.content.controls[1].color == sv.theme.TEXT_SECONDARY for b in others)
    assert selected.content.controls[0].name == selected.data["selected_icon"]           # filled icon when active
    assert all(b.content.controls[0].name == b.data["icon"] for b in others)


def test_tapping_a_button_calls_select_tab_and_unknown_or_same_keys_do_nothing():
    form = _form()
    form._tab_buttons[TAB_INTERFACE].on_click(None)
    assert form.active_tab == TAB_INTERFACE
    form.select_tab("nonsense")
    form.select_tab(TAB_INTERFACE)
    assert form.active_tab == TAB_INTERFACE


def test_when_shown_only_the_content_and_the_bar_are_updated_and_scrolled_to_top():
    form = _form()
    form.page = MagicMock()
    form._content_scroller.update, form._nav_bar.update = MagicMock(), MagicMock()
    form._content_scroller.scroll_to = MagicMock()
    form.select_tab(TAB_NOTIFICATIONS)
    form._content_scroller.update.assert_called_once()
    form._nav_bar.update.assert_called_once()
    form._content_scroller.scroll_to.assert_called_once_with(offset=0, duration=0)


# ------------------------------------------------------------------------------------------------ what lives where

_REGIONS = ("_primary_button", "_primary_caption", "_primary_hint", "_orange_card")
_NOTIFICATIONS = ("_notifications_switch", "_vibration_switch", "_risk_change_switch", "_critical_switch",
                  "_critical_status", "_critical_button", "_sound_dropdown", "_vibration_pattern_dropdown",
                  "_voice_switch", "_system_status", "_background_status")
#: Controls of the Поведінка / Сервер / Джерела даних sections. They were REMOVED from the screen (UI cleanup).
_REMOVED = ("_advanced_group", "_server_status_text", "_server_subtitle_text", "_server_icon_text", "_source_status_text",
            "_alerts_token_field", "_interval_field", "_auto_start_switch", "_diag")
_REMOVED_TITLES = ("Сервер", "Джерела даних", "Поведінка", "Автозапуск моніторингу", "Токен", "Інтервал оновлення",
                   "Зберегти", "Скинути", "Додатково", "SETTINGS DEBUG")


def _owners(form, control) -> list[str]:
    return [k for k, body in form._tab_bodies.items() if id(control) in _ids(body)]


def test_region_settings_are_in_the_regions_section_only():
    form = _form()
    for name in _REGIONS:
        assert _owners(form, getattr(form, name)) == [TAB_REGIONS], name
    for checkbox in form._region_checkboxes.values():                      # every oblast checkbox
        assert _owners(form, checkbox) == [TAB_REGIONS]
    assert len(form._region_checkboxes) == 27


def test_notification_settings_are_in_the_notifications_section_only():
    form = _form()
    for name in _NOTIFICATIONS:
        assert _owners(form, getattr(form, name)) == [TAB_NOTIFICATIONS], name
    titles = set(_texts(form._tab_bodies[TAB_NOTIFICATIONS]))
    assert {"Сповіщення", "Вібрація", "Зміна рівня загрози", "Критичні тривоги в беззвучному режимі"} <= titles


def test_the_notifications_section_holds_no_server_data_source_autostart_or_save_controls():
    """Server administration, Data Sources and Autostart are not notification preferences, whatever needs a Save."""
    form = _form()
    body = form._tab_bodies[TAB_NOTIFICATIONS]
    texts = _texts(body)
    for forbidden in ("Сервер", "Джерела даних", "Поведінка", "Автозапуск моніторингу", "Токен", "Зберегти", "Скинути"):
        assert not any(forbidden in t for t in texts), forbidden
    assert not any(isinstance(c, (ft.ElevatedButton, ft.OutlinedButton)) and c.text in ("Зберегти", "Скинути")
                   for c in _walk(body))


def test_the_removed_sections_are_gone_from_every_section_and_the_bar_still_has_three_buttons():
    form = _form()
    for name in _REMOVED:
        assert not hasattr(form, name), name
    for key, body in form._tab_bodies.items():
        texts = _texts(body)
        for title in _REMOVED_TITLES:
            assert not any(title in t for t in texts), (key, title)
    assert not any(isinstance(c, ft.ExpansionTile) for body in form._tab_bodies.values() for c in _walk(body))
    fields = [c for body in form._tab_bodies.values() for c in _walk(body) if isinstance(c, ft.TextField)]
    assert fields == [form._areas.search_field]                                 # only the area search
    assert [t for t in _texts(form._nav_bar)] == LABELS                        # still exactly three bottom buttons


def test_values_of_the_removed_sections_are_kept_and_still_saved():
    saved = []
    form = _form(saved)
    form.set_settings(_non_default())
    for tab in (TAB_NOTIFICATIONS, TAB_REGIONS, TAB_INTERFACE):
        form.select_tab(tab)
    form._handle_save(None)
    assert saved[-1].alerts_api_token == "tok-keep-me" and saved[-1].update_interval_seconds == 45
    assert saved[-1].auto_start_monitoring is _non_default().auto_start_monitoring


def test_interface_settings_are_in_the_interface_section_only():
    form = _form()
    body = form._tab_bodies[TAB_INTERFACE]
    titles = set(_texts(body))
    assert {"Мова та інтерфейс", "Налаштування інтерфейсу", "Значки", "Текст", "Елементи інтерфейсу"} <= titles
    for slider in (form._icon_slider, form._text_slider, form._element_slider) if hasattr(form, "_icon_slider") else ():
        assert _owners(form, slider) == [TAB_INTERFACE]
    assert not any(t in set(_texts(form._tab_bodies[TAB_REGIONS])) for t in ("Значки", "Налаштування інтерфейсу"))


def test_no_control_and_no_setting_title_is_duplicated_across_sections():
    form = _form()
    seen: dict[int, str] = {}
    for key, body in form._tab_bodies.items():
        for c in _walk(body):
            assert seen.setdefault(id(c), key) == key, f"{type(c).__name__} appears in {seen[id(c)]} and {key}"
    for title in ("Вібрація", "Зміна рівня загрози", "Вибрати головну область", "Область для сповіщень",
                  "Налаштування інтерфейсу", "Мова та інтерфейс"):
        count = sum(t == title for body in form._tab_bodies.values() for t in _texts(body))
        assert count <= 1, title


def test_every_control_that_existed_before_is_still_reachable_in_some_section():
    form = _form()
    everything = set().union(*(_ids(b) for b in form._tab_bodies.values()))
    for name in _REGIONS + _NOTIFICATIONS:
        assert id(getattr(form, name)) in everything, name


# ------------------------------------------------------------------------------------------------ nothing is reset

def checked_regions(form) -> list[str]:
    return sorted(r.value for r, box in form._region_checkboxes.items() if box.value)


def _non_default() -> AppSettings:
    s = AppSettings()
    s.alerts_api_token = "tok-keep-me"
    s.update_interval_seconds = 45
    s.auto_start_monitoring = not s.auto_start_monitoring
    s.notifications_enabled = False
    s.vibration_enabled = not s.vibration_enabled
    s.risk_change_alerts_enabled = not s.risk_change_alerts_enabled
    s.watched_regions = ["Київська область", "Черкаська область"]
    s.selected_region = "Черкаська область"
    return s


def test_switching_sections_never_changes_saved_values():
    saved: list[AppSettings] = []
    form = _form(saved)
    form.set_settings(_non_default())
    form._handle_save(None)
    baseline = saved[-1].to_dict()
    for tab in (TAB_NOTIFICATIONS, TAB_INTERFACE, TAB_REGIONS, TAB_INTERFACE, TAB_NOTIFICATIONS, TAB_REGIONS):
        form.select_tab(tab)
        form._handle_save(None)
        assert saved[-1].to_dict() == baseline, tab
    assert baseline["watched_regions"] == ["Київська область", "Черкаська область"]
    assert baseline["alerts_api_token"] == "tok-keep-me" and baseline["update_interval_seconds"] == 45


def test_unsaved_edits_survive_a_round_trip_through_the_other_sections():
    form = _form()
    form.set_settings(_non_default())
    assert checked_regions(form) == ["Київська область", "Черкаська область"]   # the check is not vacuous
    form._vibration_switch.value = not form._vibration_switch.value        # an unsaved edit in one section...
    expected = (form._vibration_switch.value, checked_regions(form))
    for tab in (TAB_INTERFACE, TAB_REGIONS, TAB_NOTIFICATIONS):     # ...visit every other section...
        form.select_tab(tab)
    assert (form._vibration_switch.value, checked_regions(form)) == expected


def test_there_are_no_save_or_reset_buttons_but_the_callbacks_still_work():
    saved, reset = [], []
    form = SettingsView(on_save=saved.append, on_reset=lambda: reset.append(1))
    buttons = [c for body in form._tab_bodies.values() for c in _walk(body)
               if isinstance(c, (ft.ElevatedButton, ft.OutlinedButton)) and c.text in ("Зберегти", "Скинути")]
    assert buttons == []
    form._handle_save(None)
    form._on_reset()
    assert len(saved) == 1 and reset == [1]


# ------------------------------------------------------------------------------------------------ only in Settings

def test_the_navigation_exists_only_in_the_settings_view_code():
    users = []
    for path in list(APP_DIR.joinpath("app").rglob("*.py")) + [APP_DIR / "main.py"]:
        source = path.read_text(encoding="utf-8")
        if any(n in source for n in ("SETTINGS_TABS", "_build_nav_bar", "select_tab(", "_tab_buttons")):
            users.append(path.name)
    assert users == ["settings_view.py"]


def test_home_screen_has_none_of_the_settings_buttons():
    from app.ui.views.overview_view import OverviewView
    home = OverviewView()
    controls = list(_walk(home))
    assert not any(isinstance(c, ft.Container) and isinstance(c.data, dict) and "selected_icon" in c.data
                   for c in controls)
    assert not any(t in ("Області та райони", "Інтерфейс") for t in _texts(home))


def test_the_settings_view_is_the_only_owner_of_its_bar():
    form = _form()
    assert sum(1 for c in _walk(form) if c is form._nav_bar) == 1


# ------------------------------------------------------------------------------------------------ layout safety

def test_buttons_share_the_width_equally_and_labels_cannot_overflow():
    form = _form()
    buttons = list(form._tab_buttons.values())
    assert all(b.expand == 1 for b in buttons)                                  # equal thirds on any width
    for b in buttons:
        label = b.content.controls[1]
        assert label.max_lines == 2 and label.overflow == ft.TextOverflow.ELLIPSIS
        assert label.size <= 12 and b.content.tight is True
    bar = form._nav_bar
    assert bar.padding.top + bar.padding.bottom <= 16                            # no excessive spacing
    assert form._nav_row.spacing <= 8


def test_the_content_area_is_one_scrollable_column_so_nothing_is_clipped():
    form = _form()
    assert form._content_scroller.scroll == ft.ScrollMode.AUTO and form._content_scroller.expand is True
    # the section bodies, then the version footer as the very last thing (it is not a section)
    assert list(form._content_scroller.controls) == [*form._tab_bodies.values(), form._version_footer]


# ------------------------------------------------------------------------------------------------ screen sizes
# Flutter cannot be rendered here, so these assert the layout RULES that prevent clipping/overlap at any width, plus a
# conservative text-fit estimate. They are not a substitute for looking at the screen on a phone.

PHONE_WIDTHS_DP = (320, 360, 392, 412, 600, 840)             # small phone ... large phone ... tablet portrait/landscape
PAGE_AND_CARD_PADDING_DP = 2 * 16 + 2 * 16                  # card padding 16 + page edges, both sides (conservative)


def test_no_control_in_any_section_has_a_fixed_width_that_could_clip_on_a_320dp_phone():
    form = _form()
    narrowest = min(PHONE_WIDTHS_DP) - PAGE_AND_CARD_PADDING_DP
    for key, body in form._tab_bodies.items():
        for c in _walk(body):
            width = getattr(c, "width", None)
            if isinstance(width, (int, float)):
                assert width <= narrowest / 2, f"{key}: {type(c).__name__} width={width} (room: {narrowest})"


def test_the_sound_and_vibration_pickers_fill_the_available_width_instead_of_a_fixed_size():
    form = _form()
    for dd in (form._sound_dropdown, form._vibration_pattern_dropdown):
        assert dd.expand is True and not dd.width


def _lines(text: str, size: float, width: float) -> int:
    """Greedy word wrap with a deliberately pessimistic glyph width (0.62 em: bold Cyrillic)."""
    per_char = size * 0.62
    lines, current = 1, 0.0
    for word in text.split():
        need = len(word) * per_char + (per_char if current else 0)
        if current + need > width and current:
            lines, current = lines + 1, len(word) * per_char
        else:
            current += need
    return lines


@pytest.mark.parametrize("width", PHONE_WIDTHS_DP)
def test_the_three_labels_fit_in_at_most_two_lines_at_every_screen_width(width):
    form = _form()
    bar = form._nav_bar
    outer = bar.padding.left + bar.padding.right
    spacing = form._nav_row.spacing * 2                                          # two gaps between three buttons
    per_button = (width - outer - spacing) / 3
    first = next(iter(form._tab_buttons.values()))
    inner = per_button - first.padding.left - first.padding.right
    for button in form._tab_buttons.values():
        label = button.content.controls[1]
        assert _lines(label.value, label.size, inner) <= label.max_lines, (width, label.value, inner)


def test_the_bar_is_content_sized_so_the_content_never_overlaps_or_leaves_a_gap():
    form = _form()
    content_slot, bar = form.controls
    assert content_slot.expand is True and not bar.expand and not bar.height     # bar takes only its own height
    assert form.spacing == 0                                                      # nothing extra between content and bar
    assert form.expand is True


def test_wrapping_rows_are_used_where_several_buttons_share_a_line():
    form = _form()
    for key, body in form._tab_bodies.items():
        for c in _walk(body):
            if isinstance(c, ft.Row) and sum(isinstance(x, (ft.TextButton, ft.OutlinedButton, ft.ElevatedButton))
                                             for x in c.controls) >= 2:
                assert c.wrap is True, f"{key}: a row of {len(c.controls)} buttons must wrap on narrow screens"


# ------------------------------------------------------------------------------------------------ nothing was lost
# Every user-visible label of the ORIGINAL Settings screen that is still meant to exist (labels of the removed
# Поведінка / Сервер / Джерела даних sections were dropped from this list; extracted from the project before any change),
# so "all existing settings remain accessible" is checked against the original, not against memory.
ORIGINAL_SETTINGS_TEXTS = (
    '1. Статус тривоги та ризик',
    '2. Статистика',
    '3. Карта областей',
    '4. Лічильники',
    '5. Останні повідомлення',
    'Інші значки',
    'Ваш район',
    'Вибрати головну область',
    'Вимкнено за замовчуванням. Увімкніть, щоб отримувати ранні попередження.',
    'Висота кольорових індикаторів, відступи плиток і кнопки карти (+ та −). Ширина підлаштовується під екран сама.',
    'Вібрація',
    "Вібрувати, коли в обраній області починається тривога або з'являється загроза. Працює лише на пристроях із вібромотором.",
    'Головна область: Київська область (типово)',
    'Головний перемикач: вимкнення вимикає все нижче.',
    'Голос',
    'Голосові оголошення потребують модуля мовлення, якого немає в цій збірці. Перемикач стане доступним, коли його буде додано.',
    'Елементи інтерфейсу',
    'Загроза поблизу',
    'Загроза рухається в бік області',
    'Загроза рухається в бік району',
    'Звук',
    'Звуковий сигнал або вібрація.',
    'Зміна рівня загрози',
    'Значки',
    'Значки руху',
    'Значок статусу тривоги у вікні області.',
    'Зняти всі',
    'Зразок',
    'Короткий напис і рядок на головному екрані.',
    'Критичні тривоги в беззвучному режимі',
    'Лише коли повідомлення вказує маршрут або ціль у вашому районі.',
    'Лише коли повідомлення вказує маршрут або ціль у вашій області.',
    'Мова застосунку',
    'Мова та інтерфейс',
    'Налаштування інтерфейсу',
    'Не вибирати район',
    'Оберіть область і район. Для Києва й Севастополя район — це місто. Без району діють лише попередження щодо області.',
    'Області для сповіщень',
    'Обрати всі',
    'Обрати район',
    'Опустити нижче',
    'Повернути за замовчуванням',
    'Повітряну загрозу виявлено поблизу вашого району або вашої області.',
    'Показувати повідомлення, коли рівень ризику головної області змінюється.',
    'Помаранчевий рівень — загроза наближається',
    'Помаранчеві попередження',
    'Помаранчеві попередження вимкнено.',
    'Порядок блоків на головному екрані',
    'Приклад тексту повідомлення',
    'Підняти вище',
    'Район не обрано: попередження щодо району вимкнено, щодо області діють.',
    'Регіони та сповіщення',
    'Розмір букв і цифр.',
    'Розмір елементів',
    'Розмір кнопок і кольорових плиток (не тексту й не значків).',
    'Розмір маленьких картинок-позначок.',
    'Розмір тексту',
    'Сповіщення',
    'Сповіщення на екрані',
    'Сповіщення надходять окремо для кожної обраної області, незалежно від головної. Той самий вибір звужує карту на вкладці «Рух загроз».',
    'Текст',
    'Тексти та цифри на головному екрані й на екрані «Рух загроз».',
    'Українська',
    'Шахед → Київ',
    'Шахеди, ракети й літаки на карті руху та в списку активних повідомлень.',
    'Як повідомляти',
    'більше (120%)',
    'більше (140%)',
    'більше (150%)',
    'менше (70%)',
    'менше (80%)',
    'менше (85%)',
    'менше (90%)',
    'стандарт — 100%',
    '—',
)

#: Texts that were deliberately replaced, with what replaced them.
REPLACED = {
    "Регіони та сповіщення": ("Області", "Сповіщення"),         # one card became two
}


def _all_strings(form) -> str:
    out = []
    for body in form._tab_bodies.values():
        for c in _walk(body):
            for attr in ("value", "text", "label", "hint_text", "tooltip", "helper_text"):
                v = getattr(c, attr, None)
                if isinstance(v, str):
                    out.append(v)
    return "\n".join(out)


def test_every_label_of_the_original_settings_screen_is_still_reachable():
    form = _form()
    everything = _all_strings(form)
    missing = [t for t in ORIGINAL_SETTINGS_TEXTS if t not in everything and t not in REPLACED]
    assert missing == []
    for old, new in REPLACED.items():
        assert all(n in everything for n in new)


def test_no_control_kind_was_dropped_from_settings():
    form = _form()
    counts = {}
    for body in form._tab_bodies.values():
        for c in _walk(body):
            counts[type(c).__name__] = counts.get(type(c).__name__, 0) + 1
    # Without the removed Поведінка / Сервер / Джерела даних sections (2 text fields, 1 switch, Зберегти / Скинути).
    original = {"Switch": 11, "ElevatedButton": 2, "OutlinedButton": 2, "Checkbox": 27, "TextButton": 3, "Slider": 4}
    for kind, n in original.items():
        assert counts.get(kind, 0) >= n, (kind, counts.get(kind), n)       # the new ones only ADD controls


@pytest.mark.parametrize("tab,label", [(TAB_REGIONS, "Області та райони"), (TAB_NOTIFICATIONS, "Сповіщення"),
                                       (TAB_INTERFACE, "Інтерфейс")])
def test_each_button_opens_exactly_its_own_section(tab, label):
    form = _form()
    other = next(t for t in (TAB_REGIONS, TAB_NOTIFICATIONS, TAB_INTERFACE) if t != tab)
    form.select_tab(other)                                           # start somewhere else
    button = next(b for b in form._tab_buttons.values() if b.content.controls[1].value == label)
    button.on_click(None)                                            # a real tap on the labelled button
    assert form.active_tab == tab
    assert [k for k, b in form._tab_bodies.items() if b.visible] == [tab]
    shown = _texts(form._tab_bodies[tab])
    expected = {TAB_REGIONS: "Області", TAB_NOTIFICATIONS: "Вібрація", TAB_INTERFACE: "Налаштування інтерфейсу"}[tab]
    assert expected in shown


# ------------------------------------------------------------------------------------------------ Telegram-style bar

def test_the_bar_is_light_translucent_compact_and_respects_system_insets():
    form = _form()
    bar = form._nav_bar
    safe = bar.content
    assert isinstance(safe, ft.SafeArea) and safe.content is form._nav_row
    assert safe.bottom is True and safe.top is False               # only the bottom/side system areas are respected
    assert bar.bgcolor.endswith(f",{sv.NAV_BAR_OPACITY}") and 0.7 <= sv.NAV_BAR_OPACITY < 1.0   # slightly see-through
    assert bar.border.top is not None and bar.border.bottom is None  # hairline top edge only
    assert not bar.shadow and not getattr(bar, "blur", None)         # lightweight: no shadow, no GPU blur
    for b in form._tab_buttons.values():
        assert b.content.controls[0].size <= 20 and b.content.controls[1].size <= 11


def test_the_active_item_has_a_soft_tinted_pill_and_only_one_is_active():
    form = _form()
    form.select_tab(TAB_NOTIFICATIONS)
    tinted = [k for k, b in form._tab_buttons.items() if b.bgcolor]
    assert tinted == [TAB_NOTIFICATIONS]
    assert form._tab_buttons[TAB_NOTIFICATIONS].border_radius >= 12


def test_live_callbacks_still_fire_from_every_section_after_switching():
    got = []
    form = SettingsView(on_save=lambda s: None, on_reset=lambda: None,
                        on_notification_prefs_changed=lambda *a: got.append(a))
    form.select_tab(TAB_NOTIFICATIONS)
    form._vibration_switch.value = not form._vibration_switch.value
    form._handle_notification_pref_change(None)
    form.select_tab(TAB_INTERFACE)
    form.select_tab(TAB_NOTIFICATIONS)
    assert len(got) == 1 and got[0][1] == form._vibration_switch.value
