"""Settings: every setting exists in its tab, every control reaches its callback, and everything survives a restart.

Three layers, none of which looks only at the three tab buttons:

1. COMPLETENESS -- each persisted ``AppSettings`` field has a real control, inside the tab it belongs to (and only
   that one). A new field without a control, or a control moved/dropped, fails here.
2. CALLBACKS -- every control, when used, reports the value the user chose to the callback main.py wired in.
3. RESTART -- the REAL ``main.main(page)`` is run twice over one in-memory ``client_storage``. Launch 1: every
   setting is changed through the form's own handlers and main.py's persist tasks are executed. Launch 2 (a "new
   process", same storage): ``_initialize`` loads the settings and the form must show every value again.

Not covered (cannot be): the look on a phone, Android permission dialogs, real ``shared_preferences``.
"""
from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.notification_options import SOUND_ALARM, VIBRATION_LONG
from app.models.orange_prefs import OrangePrefs
from app.models.settings_models import AppSettings
from app.models.ui_prefs import UiPrefs
from app.services import district_geo as geo
from app.ui.views import settings_view as sv
from app.ui.views.settings_view import TAB_INTERFACE, TAB_NOTIFICATIONS, TAB_REGIONS, SettingsView


# ------------------------------------------------------------------------------------------------------ helpers

def _walk(control, found=None):
    found = [] if found is None else found
    if isinstance(control, ft.Control):
        found.append(control)
        for attr in ("controls", "content", "title", "subtitle"):
            child = getattr(control, attr, None)
            for c in child if isinstance(child, (list, tuple)) else ([child] if child is not None else []):
                _walk(c, found)
    return found


def _ids(control) -> set[int]:
    return {id(c) for c in _walk(control)}


def _form(**callbacks) -> SettingsView:
    return SettingsView(on_save=callbacks.pop("on_save", lambda s: None),
                        on_reset=callbacks.pop("on_reset", lambda: None), voice_available=True, **callbacks)


def _slider_event(value):
    return SimpleNamespace(control=SimpleNamespace(value=value))


# ------------------------------------------------------------------------------- 1. completeness (field -> tab)

def _field_controls(form: SettingsView) -> dict[str, tuple[str, list]]:
    """AppSettings field -> (tab it must live in, the controls that edit it)."""
    return {
        "watched_regions": (TAB_REGIONS, list(form._region_checkboxes.values())),
        "selected_region": (TAB_REGIONS, [form._primary_button]),
        "orange_prefs": (TAB_REGIONS, [form._orange_card]),
        "notifications_enabled": (TAB_NOTIFICATIONS, [form._notifications_switch]),
        "vibration_enabled": (TAB_NOTIFICATIONS, [form._vibration_switch]),
        "risk_change_alerts_enabled": (TAB_NOTIFICATIONS, [form._risk_change_switch]),
        "notification_sound": (TAB_NOTIFICATIONS, [form._sound_dropdown]),
        "vibration_pattern": (TAB_NOTIFICATIONS, [form._vibration_pattern_dropdown]),
        "voice_announcements_enabled": (TAB_NOTIFICATIONS, [form._voice_switch]),
        "critical_alerts_silent_mode": (TAB_NOTIFICATIONS, [form._critical_switch]),
        "ui_prefs": (TAB_INTERFACE, [form._movement_slider, form._general_slider, form._text_slider,
                                     form._element_slider]),
    }


#: Settings that are still persisted and used by the app but have NO control on the Settings screen any more (the
#: Поведінка / Сервер / Джерела даних sections were removed from the UI only). The view carries them along unchanged.
_HIDDEN_FIELDS = {"alerts_api_token": "_alerts_api_token", "update_interval_seconds": "_update_interval_seconds",
                  "auto_start_monitoring": "_auto_start_monitoring"}


def test_every_persisted_setting_has_a_control_and_the_table_is_complete():
    form = _form()
    table = _field_controls(form)
    assert set(table) | set(_HIDDEN_FIELDS) == {f.name for f in dataclasses.fields(AppSettings)}, (
        "AppSettings gained or lost a field: give it a control in Settings (and add it to this table)")
    assert not set(table) & set(_HIDDEN_FIELDS)
    assert all(controls for _, controls in table.values())


def test_each_setting_lives_in_its_own_tab_and_in_no_other():
    form = _form()
    tab_ids = {tab: _ids(body) for tab, body in form._tab_bodies.items()}
    for field_name, (tab, controls) in _field_controls(form).items():
        for control in controls:
            homes = [t for t, ids in tab_ids.items() if id(control) in ids]
            assert homes == [tab], f"{field_name}: found in {homes}, expected only {tab}"


def test_the_tabs_hold_their_real_controls_not_placeholders():
    form = _form()
    kinds = {tab: {} for tab in form._tab_bodies}
    for tab, body in form._tab_bodies.items():
        for c in _walk(body):
            kinds[tab][type(c).__name__] = kinds[tab].get(type(c).__name__, 0) + 1
    regions, notifications, interface = kinds[TAB_REGIONS], kinds[TAB_NOTIFICATIONS], kinds[TAB_INTERFACE]
    assert len(Region) == 27 and regions["Checkbox"] == 27 + 136           # one per oblast, one per raion
    assert regions["Switch"] == 7                                       # the seven Orange warning switches
    assert regions["ElevatedButton"] >= 2 and regions["OutlinedButton"] == 3   # primary, district; select/clear all, clear districts
    assert notifications["Switch"] == 5 and notifications["Dropdown"] == 2     # master, vibration, risk, voice, critical
    assert notifications["TextButton"] >= 5                                    # previews / permissions / battery
    assert interface["Slider"] == 4 and interface["IconButton"] == 10          # sizes; up/down for five Home sections
    assert "TextField" not in interface and "Switch" not in interface         # token / interval / autostart are gone
    assert "ElevatedButton" not in interface and interface.get("OutlinedButton", 0) == 0   # no Зберегти / Скинути


def test_removed_sections_have_no_ui_but_their_values_survive_a_save():
    form = _form()
    assert not hasattr(form, "_advanced_group") and not hasattr(form, "_alerts_token_field")
    texts = {getattr(c, "value", None) or getattr(c, "text", None) or getattr(c, "label", None)
             for body in form._tab_bodies.values() for c in _walk(body)}
    for gone in ("Сервер", "Джерела даних", "Поведінка", "Автозапуск моніторингу", "Зберегти", "Скинути",
                 "Токен alerts.in.ua (необов'язково)", "Інтервал оновлення (сек)"):
        assert gone not in texts, gone
    loaded = dataclasses.replace(AppSettings.default(), alerts_api_token="tok", update_interval_seconds=45,
                                 auto_start_monitoring=False, notifications_enabled=False)
    form.set_settings(loaded)
    built = form._build_settings_from_form()
    assert (built.alerts_api_token, built.update_interval_seconds, built.auto_start_monitoring) == ("tok", 45, False)
    assert built == loaded


def test_only_the_selected_tab_is_shown_and_the_others_keep_their_controls():
    form = _form()
    for tab in (TAB_NOTIFICATIONS, TAB_INTERFACE, TAB_REGIONS):
        form.select_tab(tab)
        assert [t for t, b in form._tab_bodies.items() if b.visible] == [tab]
        assert all(b.controls for b in form._tab_bodies.values())          # hidden, never emptied


# ------------------------------------------------------------------------------------- 2. every control's callback

def test_region_controls_report_selection_primary_and_orange():
    got = {"regions": [], "primary": [], "orange": []}
    form = _form(on_watched_regions_changed=lambda r: got["regions"].append(r),
                 on_selected_region_changed=lambda v: got["primary"].append(v),
                 on_orange_prefs_changed=lambda p: got["orange"].append(p))
    cb = form._region_checkboxes[Region.CHERKASY]
    cb.value = True
    form._make_checkbox_toggle_handler(Region.CHERKASY)(None)                  # a checkbox
    assert got["regions"][-1] == {Region.CHERKASY}
    form._handle_select_all(None)                                              # "Обрати всі"
    assert got["regions"][-1] == set(Region)
    form.choose_primary(Region.ODESA.value)                                    # primary button flow
    assert got["primary"] == [Region.ODESA.value]
    form._handle_clear_all(None)                                               # "Зняти всі" keeps the primary
    assert got["regions"][-1] == {Region.ODESA}
    orange = form._orange_card
    for name in ("_enabled", "_nearby", "_toward_district", "_toward_oblast", "_push", "_sound"):
        before = len(got["orange"])
        control = getattr(orange, name)
        control.value = not control.value
        orange._handle_switch(None)
        assert len(got["orange"]) == before + 1, f"Orange switch {name} did not report"
    orange.choose_district(geo.districts_of(Region.KYIV_OBLAST)[0].key)       # district chooser
    assert got["orange"][-1].district_key


def test_notification_controls_report_their_values_and_actions():
    prefs, options, actions, critical = [], [], [], []
    form = _form(on_notification_prefs_changed=lambda *a: prefs.append(a),
                 on_notification_options_changed=lambda *a: options.append(a),
                 on_notification_action=actions.append,
                 on_critical_alerts_changed=critical.append)
    for switch in (form._vibration_switch, form._risk_change_switch, form._notifications_switch):
        switch.value = not switch.value
        form._handle_notification_pref_change(None)
    assert len(prefs) == 3 and prefs[-1] == (form._notifications_switch.value, form._vibration_switch.value,
                                             form._risk_change_switch.value)
    form._sound_dropdown.value = SOUND_ALARM
    form._handle_notification_option_change(None)
    form._vibration_pattern_dropdown.value = VIBRATION_LONG
    form._handle_notification_option_change(None)
    form._voice_switch.value = True
    form._handle_notification_option_change(None)
    assert options[-1] == (SOUND_ALARM, VIBRATION_LONG, True) and len(options) == 3
    form._critical_switch.value = True
    form._handle_critical_change(None)
    assert critical == [True]
    for button in (form._sound_preview_button, form._vibration_preview_button, form._voice_preview_button,
                   form._voice_install_button):
        button.on_click(None)
    assert {"preview_sound", "preview_vibration", "preview_voice", "install_voice"} <= set(actions)


def test_interface_controls_report_sizes_order_reset_and_save():
    ui, saved, reset = [], [], []
    form = _form(on_ui_prefs_changed=ui.append, on_save=saved.append, on_reset=lambda: reset.append(1))
    form._handle_ui_slider_commit("movement_icon_percent", _slider_event(130))
    form._handle_ui_slider_commit("general_icon_percent", _slider_event(120))
    form._handle_ui_slider_commit("text_size_percent", _slider_event(110))
    form._handle_ui_slider_commit("element_size_percent", _slider_event(115))
    last = ui[-1]
    assert (last.movement_icon_percent, last.general_icon_percent, last.text_size_percent,
            last.element_size_percent) == (130, 120, 110, 115)
    form._move_section("map", -1)
    assert ui[-1].home_section_order != last.home_section_order
    form._handle_ui_prefs_reset(None)
    assert ui[-1] == UiPrefs()
    form._alerts_api_token, form._update_interval_seconds = "  token-123  ", 45
    form._auto_start_monitoring = not form._auto_start_monitoring
    form._handle_save(None)                       # the save callback is kept (the controls for it are not)
    assert saved[-1].alerts_api_token == "token-123" and saved[-1].update_interval_seconds == 45
    assert saved[-1].auto_start_monitoring is form._auto_start_monitoring
    form._on_reset()
    assert reset == [1]


# ------------------------------------------------------------------- 3. restart persistence through the real main()

class _Store:
    """In-memory stand-in for ``page.client_storage`` (what shared_preferences is on the phone)."""

    def __init__(self):
        self.data = {}

    async def contains_key_async(self, key):
        return key in self.data

    async def get_async(self, key):
        return self.data[key]

    async def set_async(self, key, value):
        self.data[key] = value
        return True


_RUN = {"_initialize", "_save_settings", "_reset_settings", "_toggle_notifications", "_persist_notification_prefs",
        "_persist_notification_options", "_persist_critical_alerts", "_persist_ui_prefs", "_persist_orange_prefs",
        "_persist_selected_region", "_persist_selected_regions"}


class _Launch:
    """One "start of the app": real ``main.main`` over the given storage; its persist/load tasks run on demand."""

    def __init__(self, store, monkeypatch):
        import main as app_main
        from app.services.alert_service import AlertService

        async def _no_network(self, *a, **k):          # the start-up self-diagnostic would call alerts.in.ua
            return []

        # No real Flet client here: controls are never mounted on a page, so ``update()`` (which asserts a page) is a no-op.
        monkeypatch.setattr(ft.Control, "update", lambda self: None)
        monkeypatch.setattr(AlertService, "run_self_diagnostic", _no_network)
        monkeypatch.setattr(AlertService, "refresh_from_api", _no_network)
        made = {}                                       # always wrap the REAL class (never a previous launch's wrapper)
        monkeypatch.setattr(app_main, "SettingsView", lambda *a, **k: made.setdefault("SettingsView", SettingsView(*a, **k)))
        page = MagicMock()
        page.width, page.height, page.media = 360.0, 740.0, None
        page.overlay, page.controls, page.views = [], [], [ft.View()]
        page.platform = ft.PagePlatform.ANDROID
        page.client_storage = store
        self.tasks: list = []
        page.run_task = lambda fn, *a, **k: self.tasks.append((fn, a, k))
        page.add = lambda *c: page.controls.extend(c)
        page.open = lambda *_: None
        asyncio.run(app_main.main(page))
        self.form: SettingsView = made["SettingsView"]
        self._done = 0

    def run_pending(self) -> list[str]:
        """Execute the persist/load tasks main.py scheduled since the last call (background loops are skipped)."""
        pending, self._done = self.tasks[self._done:], len(self.tasks)
        ran = []

        async def go():
            for fn, args, kwargs in pending:
                if fn.__name__ in _RUN:
                    await fn(*args, **kwargs)
                    ran.append(fn.__name__)

        asyncio.run(go())
        return ran


def test_every_setting_changed_in_the_ui_is_saved_and_shown_again_after_a_restart(monkeypatch):
    store = _Store()

    # ---- launch 1: defaults load, then the user changes EVERY setting through the form's own handlers
    first = _Launch(store, monkeypatch)
    assert "_initialize" in first.run_pending()
    f = first.form
    assert f._current_watched_regions == [] and f.primary_region == ""            # defaults before any change

    def stored() -> AppSettings:
        key = next(k for k, v in store.data.items() if isinstance(v, dict) and "notification_sound" in v)
        return AppSettings.from_dict(store.data[key])

    # Each change is followed by ITS persist task and an immediate look at storage. (Every persist task writes the whole
    # object, so checking only at the end would let a later save hide an earlier broken one.)
    three = sorted([Region.CHERKASY.value, Region.ODESA.value, Region.LVIV.value])
    f.request_selection(three)
    assert "_persist_selected_regions" in first.run_pending() and stored().watched_regions == three

    f.choose_primary(Region.ODESA.value)
    assert "_persist_selected_region" in first.run_pending() and stored().selected_region == Region.ODESA.value

    f._notifications_switch.value, f._vibration_switch.value, f._risk_change_switch.value = True, False, False
    f._handle_notification_pref_change(None)
    assert "_persist_notification_prefs" in first.run_pending()
    assert (stored().notifications_enabled, stored().vibration_enabled, stored().risk_change_alerts_enabled) == (
        True, False, False)

    f._sound_dropdown.value, f._vibration_pattern_dropdown.value, f._voice_switch.value = SOUND_ALARM, VIBRATION_LONG, True
    f._handle_notification_option_change(None)
    assert "_persist_notification_options" in first.run_pending()
    assert (stored().notification_sound, stored().vibration_pattern, stored().voice_announcements_enabled) == (
        SOUND_ALARM, VIBRATION_LONG, True)

    f._critical_switch.value = True
    f._handle_critical_change(None)
    assert "_persist_critical_alerts" in first.run_pending() and stored().critical_alerts_silent_mode is True

    for key, value in (("movement_icon_percent", 130), ("general_icon_percent", 120),
                       ("text_size_percent", 110), ("element_size_percent", 115)):
        f._handle_ui_slider_commit(key, _slider_event(value))
        assert "_persist_ui_prefs" in first.run_pending() and getattr(stored().ui_prefs, key) == value, key
    f._move_section("map", -2)                                                  # status, statistics, map -> map first
    assert "_persist_ui_prefs" in first.run_pending() and stored().ui_prefs.home_section_order[0] == "map"

    district = geo.districts_of(Region.KYIV_OBLAST)[0].key
    orange = f._orange_card
    orange._enabled.value, orange._nearby.value, orange._toward_district.value = True, False, False
    orange._toward_oblast.value, orange._push.value, orange._sound.value = False, False, False
    orange._handle_switch(None)
    assert "_persist_orange_prefs" in first.run_pending()
    assert (stored().orange_prefs.enabled, stored().orange_prefs.nearby, stored().orange_prefs.push) == (True, False, False)
    orange.choose_district(district)
    assert "_persist_orange_prefs" in first.run_pending() and stored().orange_prefs.district_key == district

    live = stored()
    assert live.orange_prefs == OrangePrefs(enabled=True, nearby=False, toward_district=False, toward_oblast=False,
                                            push=False, voice=False, sound=False, district_key=district)
    assert (live.alerts_api_token, live.update_interval_seconds) == ("", AppSettings.default().update_interval_seconds)

    # The three hidden fields (token, interval, autostart) have no controls now; the save callback still persists them.
    f._alerts_api_token, f._update_interval_seconds = "my-token", 45
    f._auto_start_monitoring = not f._auto_start_monitoring
    expected_autostart = f._auto_start_monitoring
    f._handle_save(None)
    assert "_save_settings" in first.run_pending()
    saved = stored()
    assert dataclasses.replace(saved, alerts_api_token="", update_interval_seconds=live.update_interval_seconds,
                               auto_start_monitoring=live.auto_start_monitoring) == live   # Save changed nothing else
    assert (saved.alerts_api_token, saved.update_interval_seconds, saved.auto_start_monitoring) == (
        "my-token", 45, expected_autostart)

    # ---- launch 2: a brand-new app over the SAME storage; _initialize loads and the form must show everything
    second = _Launch(store, monkeypatch)
    assert second.form is not f
    assert second.form._current_watched_regions == []                             # nothing loaded yet ...
    assert "_initialize" in second.run_pending()                                  # ... until start-up loads it
    g = second.form
    assert sorted(r.value for r, cb in g._region_checkboxes.items() if cb.value) == saved.watched_regions
    assert g.primary_region == Region.ODESA.value
    assert (g._notifications_switch.value, g._vibration_switch.value, g._risk_change_switch.value) == (True, False, False)
    assert (g._sound_dropdown.value, g._vibration_pattern_dropdown.value, g._voice_switch.value) == (
        SOUND_ALARM, VIBRATION_LONG, True)
    assert g._critical_switch.value is True
    assert g.ui_prefs == saved.ui_prefs
    assert (g._movement_slider.value, g._general_slider.value, g._text_slider.value, g._element_slider.value) == (
        130, 120, 110, 115)
    assert g.orange_prefs == saved.orange_prefs
    assert (g._alerts_api_token, g._update_interval_seconds, g._auto_start_monitoring) == (
        "my-token", 45, expected_autostart)
    # the dependents of the master switch are greyed correctly after load (vibration is off -> pattern disabled)
    assert g._vibration_pattern_dropdown.disabled is True and g._sound_dropdown.disabled is False


def test_reset_restores_every_default_and_that_is_what_the_next_launch_loads(monkeypatch):
    store = _Store()
    first = _Launch(store, monkeypatch)
    first.run_pending()
    f = first.form
    f.request_selection([Region.ODESA.value])
    f.choose_primary(Region.ODESA.value)
    f._sound_dropdown.value = SOUND_ALARM
    f._handle_notification_option_change(None)
    first.run_pending()
    f._on_reset()                                                              # "Скинути"
    first.run_pending()
    second = _Launch(store, monkeypatch)
    second.run_pending()
    g, defaults = second.form, AppSettings.default()
    assert g._current_watched_regions == [] and g.primary_region == ""
    assert g._sound_dropdown.value == defaults.notification_sound
    assert g.ui_prefs == defaults.ui_prefs and g.orange_prefs == defaults.orange_prefs
