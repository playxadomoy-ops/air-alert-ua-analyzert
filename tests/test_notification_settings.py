"""Notifications + "Мова та інтерфейс" settings: model, persistence across a restart, and the settings form."""
from __future__ import annotations

import asyncio
import dataclasses

import flet as ft

from app.config import STORAGE
from app.models.settings_models import AppSettings
from app.storage.local_storage import LocalStorage


class _Store:
    def __init__(self):
        self.data = {}

    async def contains_key_async(self, key):
        return key in self.data

    async def get_async(self, key):
        return self.data[key]

    async def set_async(self, key, value):
        self.data[key] = value


class _Page:
    def __init__(self, store):
        self.client_storage = store


def _form(on_prefs=None):
    from app.ui.views.settings_view import SettingsView

    return SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_notification_prefs_changed=on_prefs)


def _texts(control, found=None):
    found = [] if found is None else found
    if isinstance(control, ft.Text):
        found.append(control.value)
    for attr in ("controls", "content"):
        child = getattr(control, attr, None)
        for c in child if isinstance(child, list) else ([child] if child is not None else []):
            _texts(c, found)
    return found


def _icons(control, found=None):
    found = [] if found is None else found
    if isinstance(control, ft.Icon):
        found.append(control.name)
    for attr in ("controls", "content"):
        child = getattr(control, attr, None)
        for c in child if isinstance(child, list) else ([child] if child is not None else []):
            _icons(c, found)
    return found


# ------------------------------------------------------------------ model

def test_defaults_keep_the_previous_behaviour():
    s = AppSettings.default()
    assert s.notifications_enabled and s.vibration_enabled and s.risk_change_alerts_enabled


def test_settings_saved_by_an_older_build_load_with_both_new_options_on():
    s = AppSettings.from_dict({"notifications_enabled": True, "update_interval_seconds": 30})
    assert s.vibration_enabled is True and s.risk_change_alerts_enabled is True


def test_new_options_round_trip_through_dict():
    s = AppSettings(vibration_enabled=False, risk_change_alerts_enabled=False)
    back = AppSettings.from_dict(s.to_dict())
    assert back.vibration_enabled is False and back.risk_change_alerts_enabled is False


def test_new_options_survive_an_app_restart_through_the_real_storage_layer():
    store = _Store()

    async def run():
        await LocalStorage(_Page(store)).save_settings(
            dataclasses.replace(AppSettings.default(), vibration_enabled=False, risk_change_alerts_enabled=False)
        )
        return await LocalStorage(_Page(store)).load_settings()  # "restart": new objects over the same storage

    loaded = asyncio.run(run())
    assert loaded.vibration_enabled is False and loaded.risk_change_alerts_enabled is False
    assert STORAGE.SETTINGS in store.data


def test_other_handlers_that_use_replace_keep_the_new_options():
    s = AppSettings(vibration_enabled=False, risk_change_alerts_enabled=False)
    changed = dataclasses.replace(s, watched_regions=["x"], selected_region="")
    assert changed.vibration_enabled is False and changed.risk_change_alerts_enabled is False


# ------------------------------------------------------------------ form

def test_form_shows_saved_values_and_saves_them_back():
    form = _form()
    form.set_settings(AppSettings(notifications_enabled=True, vibration_enabled=False, risk_change_alerts_enabled=True))
    assert form._vibration_switch.value is False and form._risk_change_switch.value is True
    built = form._build_settings_from_form()
    assert built.vibration_enabled is False and built.risk_change_alerts_enabled is True


def test_each_switch_reports_all_three_values_when_flipped():
    seen = []
    form = _form(lambda n, v, r: seen.append((n, v, r)))
    form.set_settings(AppSettings.default())
    form._vibration_switch.value = False
    form._handle_notification_pref_change(None)
    form._risk_change_switch.value = False
    form._handle_notification_pref_change(None)
    form._notifications_switch.value = False
    form._handle_notification_pref_change(None)
    assert seen == [(True, False, True), (True, False, False), (False, False, False)]


def test_sub_options_are_disabled_while_the_master_switch_is_off():
    form = _form()
    form.set_settings(AppSettings(notifications_enabled=False))
    assert form._vibration_switch.disabled and form._risk_change_switch.disabled
    form.set_settings(AppSettings(notifications_enabled=True))
    assert not form._vibration_switch.disabled and not form._risk_change_switch.disabled


def test_toggling_the_master_switch_updates_the_dependents():
    form = _form()
    form.set_settings(AppSettings.default())
    form._notifications_switch.value = False
    form._handle_notification_pref_change(None)
    assert form._vibration_switch.disabled and form._risk_change_switch.disabled


def test_notifications_and_language_are_separate_cards_with_vector_icons_and_no_fake_language_choice():
    form = _form()
    titles = [t for t in _texts(form)]
    assert "Області" in titles and "Сповіщення" in titles and "Мова та інтерфейс" in titles
    assert "Українська" in titles
    assert not any(t in titles for t in ("English", "Русский", "Polski"))      # nothing unsupported is offered
    icons = _icons(form)
    assert {"vibration_rounded", "language_rounded", "notifications_active_rounded"} <= set(icons)
    new_cards = [
        c for body in form._tab_bodies.values() for c in body.controls
        if isinstance(c, ft.Container) and _texts(c)[:1] in (["Області"], ["Сповіщення"], ["Мова та інтерфейс"])
    ]
    assert len(new_cards) == 3          # regions, notifications and language are three separate cards (one per topic)
    assert not any(ord(ch) >= 0x2190 and ch not in "«»’" for c in new_cards for t in _texts(c) for ch in t)  # no emoji


def test_existing_sections_are_still_present():
    titles = _texts(_form())
    for expected in ("Області", "Сповіщення", "Мова та інтерфейс"):
        assert expected in titles
    for removed in ("Сервер", "Джерела даних", "Поведінка"):         # removed from the screen (cleanup)
        assert removed not in titles
