"""Tests for the defects found by the Settings audit (see SETTINGS_AUDIT.md).

1. A damaged saved-settings blob must never stop the app from starting its monitoring.
2. "Автозапуск моніторингу" (``auto_start_monitoring``) must really control whether monitoring starts.
3. The Сповіщення section must show which oblasts its notifications cover, from the SAME selection the
   Області та райони section edits, and must warn when that selection is empty.

Tests 1 and 2 run the real ``main.main`` over an in-memory ``client_storage`` (the harness the persistence tests use),
so they cover loading at start-up, the callbacks and saving together, not just the model.
"""
from __future__ import annotations

import dataclasses

import pytest

from app.config import DEFAULTS, STORAGE
from app.models.alert_models import Region
from app.models.settings_models import AppSettings
from app.ui.views.settings_view import TAB_NOTIFICATIONS, TAB_REGIONS, SettingsView
from tests.test_settings_complete_and_persistence import _Launch, _Store


def _view() -> SettingsView:
    return SettingsView(on_save=lambda s: None, on_reset=lambda: None)


def _task_names(launch: _Launch) -> list[str]:
    return [fn.__name__ for fn, _a, _k in launch.tasks]


# --------------------------------------------------------------------------------------------- 1. damaged blobs

@pytest.mark.parametrize("blob", [None, "garbage", 42, [], [1, 2], True])
def test_a_stored_value_that_is_not_a_dict_gives_the_defaults(blob):
    assert AppSettings.from_dict(blob) == AppSettings.default()


@pytest.mark.parametrize("bad", ["abc", None, [], {}, float("nan"), float("inf"), True, ""])
def test_an_unreadable_refresh_interval_falls_back_to_the_default(bad):
    assert AppSettings.from_dict({"update_interval_seconds": bad}).update_interval_seconds == DEFAULTS.UPDATE_INTERVAL_SECONDS


@pytest.mark.parametrize("stored, expected", [
    (1, DEFAULTS.MIN_UPDATE_INTERVAL_SECONDS),
    (-50, DEFAULTS.MIN_UPDATE_INTERVAL_SECONDS),
    (10 ** 6, DEFAULTS.MAX_UPDATE_INTERVAL_SECONDS),
    ("45", 45),
    (45.9, 45),
])
def test_the_refresh_interval_is_clamped_to_the_allowed_range(stored, expected):
    assert AppSettings.from_dict({"update_interval_seconds": stored}).update_interval_seconds == expected


def test_a_stored_none_token_is_empty_not_the_text_None():
    assert AppSettings.from_dict({"alerts_api_token": None}).alerts_api_token == ""
    assert AppSettings.from_dict({"alerts_api_token": 12345}).alerts_api_token == ""
    assert AppSettings.from_dict({"alerts_api_token": "abc"}).alerts_api_token == "abc"


def test_watched_regions_keep_only_known_oblasts_once_each():
    kyiv, lviv = Region.KYIV_OBLAST.value, Region.LVIV.value
    got = AppSettings.from_dict({"watched_regions": [kyiv, "Атлантида", 7, None, lviv, kyiv]}).watched_regions
    assert got == [kyiv, lviv]
    # A bare string used to be split into single characters.
    assert AppSettings.from_dict({"watched_regions": kyiv}).watched_regions == []
    assert AppSettings.from_dict({"watched_regions": None}).watched_regions == []


@pytest.mark.parametrize("field", ["auto_start_monitoring", "notifications_enabled", "vibration_enabled",
                                   "risk_change_alerts_enabled"])
@pytest.mark.parametrize("bad", ["false", "no", 0, 1, None, []])
def test_a_non_bool_switch_value_means_the_default_not_a_guess(field, bad):
    default = getattr(AppSettings.default(), field)
    assert getattr(AppSettings.from_dict({field: bad}), field) is default


def test_one_damaged_field_does_not_cost_the_other_saved_settings():
    saved = dataclasses.replace(AppSettings.default(), notifications_enabled=False, vibration_enabled=False,
                                watched_regions=[Region.ODESA.value], notification_sound="alarm")
    blob = saved.to_dict()
    blob["update_interval_seconds"] = "abc"
    blob["ui_prefs"] = "broken"
    blob["orange_prefs"] = 5
    got = AppSettings.from_dict(blob)
    assert got.notifications_enabled is False and got.vibration_enabled is False
    assert got.watched_regions == [Region.ODESA.value] and got.notification_sound == "alarm"
    assert got.update_interval_seconds == DEFAULTS.UPDATE_INTERVAL_SECONDS


def test_a_valid_round_trip_is_unchanged():
    saved = dataclasses.replace(AppSettings.default(), update_interval_seconds=60, auto_start_monitoring=False,
                                notifications_enabled=False, watched_regions=sorted([Region.KYIV_OBLAST.value, Region.LVIV.value]),
                                selected_region=Region.LVIV.value, alerts_api_token="tok")
    assert AppSettings.from_dict(saved.to_dict()) == saved


def test_the_app_still_starts_monitoring_when_the_saved_blob_is_damaged(monkeypatch):
    """Root cause of the audit's main finding: an unreadable interval raised in load_settings, _initialize aborted, and
    the polling loop and server connection were never started."""
    store = _Store()
    store.data[STORAGE.SETTINGS] = {"update_interval_seconds": "abc", "alerts_api_token": None,
                                    "watched_regions": [Region.ODESA.value, "Атлантида"], "notification_sound": "alarm"}
    launch = _Launch(store, monkeypatch)
    assert "_initialize" in launch.run_pending()
    names = _task_names(launch)
    assert "_tick_loop" in names and "_start_server_connection" in names
    form = launch.form
    assert form._update_interval_seconds == DEFAULTS.UPDATE_INTERVAL_SECONDS         # damaged field -> default
    assert form._current_watched_regions == [Region.ODESA.value]                      # the valid part survived
    assert form._sound_dropdown.value == "alarm"                                      # ...and so did the others


# ------------------------------------------------------------------------------ 2. Автозапуск моніторингу is real

def test_monitoring_starts_at_launch_by_default(monkeypatch):
    launch = _Launch(_Store(), monkeypatch)
    launch.run_pending()
    names = _task_names(launch)
    assert names.count("_tick_loop") == 1 and names.count("_start_server_connection") == 1


def test_with_autostart_off_nothing_is_started(monkeypatch):
    store = _Store()
    store.data[STORAGE.SETTINGS] = dataclasses.replace(AppSettings.default(), auto_start_monitoring=False).to_dict()
    launch = _Launch(store, monkeypatch)
    assert "_initialize" in launch.run_pending()
    names = _task_names(launch)
    assert "_tick_loop" not in names and "_start_server_connection" not in names
    assert launch.form._auto_start_monitoring is False                                # the saved choice is kept


def test_switching_autostart_on_and_saving_starts_monitoring_exactly_once(monkeypatch):
    store = _Store()
    store.data[STORAGE.SETTINGS] = dataclasses.replace(AppSettings.default(), auto_start_monitoring=False).to_dict()
    launch = _Launch(store, monkeypatch)
    launch.run_pending()
    assert "_tick_loop" not in _task_names(launch)

    form = launch.form
    form._auto_start_monitoring = True            # no control any more: the saved value is changed through the save callback
    form._handle_save(None)
    assert "_save_settings" in launch.run_pending()
    names = _task_names(launch)
    assert names.count("_tick_loop") == 1 and names.count("_start_server_connection") == 1
    assert AppSettings.from_dict(store.data[STORAGE.SETTINGS]).auto_start_monitoring is True

    form._handle_save(None)                                                            # saving again never double-starts
    launch.run_pending()
    names = _task_names(launch)
    assert names.count("_tick_loop") == 1 and names.count("_start_server_connection") == 1


def test_saving_with_autostart_off_never_starts_monitoring_and_persists_the_choice(monkeypatch):
    store = _Store()
    launch = _Launch(store, monkeypatch)
    launch.run_pending()
    form = launch.form
    form._auto_start_monitoring = False
    form._handle_save(None)
    launch.run_pending()
    assert AppSettings.from_dict(store.data[STORAGE.SETTINGS]).auto_start_monitoring is False
    assert _task_names(launch).count("_tick_loop") == 1          # the one from launch (it was on); not started again

    second = _Launch(store, monkeypatch)                                              # restart
    second.run_pending()
    assert "_tick_loop" not in _task_names(second)
    assert second.form._auto_start_monitoring is False


# ------------------------------------------------------- 3. Сповіщення shows which oblasts it covers

def test_the_notifications_section_warns_when_no_oblast_is_selected():
    v = _view()
    assert "Області не обрано" in v._notify_scope_text.value
    assert v._notify_scope_button.text == "Обрати області"
    # The button belongs to the Сповіщення section only.
    assert v._notify_scope_text in _descendants(v._tab_bodies[TAB_NOTIFICATIONS])
    assert v._notify_scope_text not in _descendants(v._tab_bodies[TAB_REGIONS])


def test_the_summary_follows_the_one_selection_the_regions_section_edits():
    v = _view()
    v.request_selection([Region.KYIV_OBLAST.value, Region.LVIV.value])
    assert "Обрано областей: 2" in v._notify_scope_text.value
    assert Region.KYIV_OBLAST.value in v._notify_scope_text.value and Region.LVIV.value in v._notify_scope_text.value
    assert v._notify_scope_button.text == "Змінити області"

    v.set_watched_regions([Region.ODESA.value])           # changed on the "Рух загроз" chips instead
    assert "Обрано областей: 1" in v._notify_scope_text.value and Region.ODESA.value in v._notify_scope_text.value

    v.request_selection([r.value for r in list(Region)[:6]])
    assert "Обрано областей: 6" in v._notify_scope_text.value and "та ще 3" in v._notify_scope_text.value


def test_the_summary_button_opens_the_regions_section():
    v = _view()
    v.select_tab(TAB_NOTIFICATIONS)
    v._notify_scope_button.on_click(None)
    assert v.active_tab == TAB_REGIONS


def test_an_unknown_saved_oblast_can_no_longer_break_a_later_checkbox_toggle():
    """The real path: a stale name pushed in, then the user ticks a checkbox. The handler rebuilds the selection from
    the current list, so ``Region(value)`` used to raise ValueError on the stale name and the change was lost."""
    seen = []
    v = SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_watched_regions_changed=seen.append)
    v.set_watched_regions([Region.KYIV_OBLAST.value, "Атлантида"])          # e.g. a name from an older build
    checkbox = v._region_checkboxes[Region.LVIV]
    checkbox.value = True
    checkbox.on_change(None)
    assert seen and seen[-1] == {Region.KYIV_OBLAST, Region.LVIV}
    assert "Атлантида" not in v._current_watched_regions


def test_the_summary_is_restored_after_a_restart(monkeypatch):
    store = _Store()
    first = _Launch(store, monkeypatch)
    first.run_pending()
    first.form.request_selection(sorted([Region.CHERKASY.value, Region.ODESA.value]))
    first.run_pending()

    second = _Launch(store, monkeypatch)
    second.run_pending()
    text = second.form._notify_scope_text.value
    assert "Обрано областей: 2" in text and Region.CHERKASY.value in text and Region.ODESA.value in text


# --------------------------------------------------------------------------------------------------- helpers

def _descendants(control) -> list:
    """Every control below ``control`` (including itself), through content/controls/actions."""
    found, stack = [], [control]
    while stack:
        c = stack.pop()
        if c is None:
            continue
        found.append(c)
        for attr in ("content", "controls", "actions"):
            child = getattr(c, attr, None)
            if child is None:
                continue
            stack.extend(child if isinstance(child, (list, tuple)) else [child])
    return found


# ------------------------------------------------- 4. the bottom bar must be drawable (blank-Settings root cause)

def test_the_bottom_bar_row_does_not_stretch_vertically():
    """Root cause of the blank Settings screen in a real Flutter client.

    The tab row lives in the Column's NON-expanded bottom slot, where Flutter passes UNBOUNDED height. A Row with
    ``vertical_alignment=STRETCH`` then forces an infinite height and the whole Settings screen (content and bar) is not
    drawn. Found by rendering the real app and bisecting with controlled experiments: changing only this one alignment made
    everything appear. A unit test cannot render, so it pins the property that the experiments proved decisive.
    """
    import flet as ft

    v = _view()
    assert v._nav_row.vertical_alignment != ft.CrossAxisAlignment.STRETCH
    # ...and the bar must still be the content-sized, non-expanding bottom slot (that is why STRETCH was fatal).
    assert not v._nav_bar.expand and v.controls[-1] is v._nav_bar
