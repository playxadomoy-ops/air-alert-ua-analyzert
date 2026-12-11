"""Settings > Сповіщення: sound, vibration pattern, voice, Android permission rows; status text honesty; main.py wiring."""
from __future__ import annotations

import ast
import asyncio
import time
from pathlib import Path

import flet as ft
import pytest

from app.models import notification_options as opts
from app.models.settings_models import AppSettings
from app.services import notification_status as ns
from app.services.android_notifier import VoiceState
from app.ui.views.settings_view import TAB_INTERFACE, TAB_NOTIFICATIONS, TAB_REGIONS, SettingsView

ROOT = Path(__file__).resolve().parent.parent


def _form(**kw):
    kw.setdefault("on_save", lambda s: None)
    kw.setdefault("on_reset", lambda: None)
    return SettingsView(**kw)


def _walk(c):
    yield c
    for attr in ("controls", "content"):
        child = getattr(c, attr, None)
        for x in (child if isinstance(child, list) else [child] if child is not None else []):
            if isinstance(x, ft.Control):
                yield from _walk(x)


def _ids(c): return {id(x) for x in _walk(c)}


NEW = ("_sound_dropdown", "_sound_preview_button", "_vibration_pattern_dropdown", "_vibration_preview_button",
       "_voice_switch", "_voice_status", "_voice_preview_button", "_voice_install_button", "_system_status",
       "_system_button", "_background_status", "_background_button")


def test_all_new_controls_live_in_the_notifications_section_only():
    form = _form()
    for name in NEW:
        owners = [k for k, b in form._tab_bodies.items() if id(getattr(form, name)) in _ids(b)]
        assert owners == [TAB_NOTIFICATIONS], name


def test_choices_offered_are_exactly_the_defined_sets_in_ukrainian():
    form = _form()
    assert [(o.key, o.text) for o in form._sound_dropdown.options] == list(opts.SOUNDS)
    assert [o.key for o in form._vibration_pattern_dropdown.options] == list(opts.VIBRATION_PATTERNS)
    assert all(o.text for o in form._vibration_pattern_dropdown.options)


def test_fresh_form_defaults_and_nothing_unexpected_is_on():
    form = _form()
    assert (form._sound_dropdown.value, form._vibration_pattern_dropdown.value, form._voice_switch.value,
            form._critical_switch.value) == ("default", "standard", False, False)
    assert form._voice_install_button.visible is False and form._system_button.visible is False


def test_stored_choices_are_shown_and_saved_back_unchanged():
    saved = []
    form = _form(on_save=saved.append)
    form.set_settings(AppSettings(notification_sound="alarm", vibration_pattern="long", voice_announcements_enabled=True))
    assert (form._sound_dropdown.value, form._vibration_pattern_dropdown.value, form._voice_switch.value) == ("alarm", "long", True)
    form._handle_save(None)
    assert (saved[-1].notification_sound, saved[-1].vibration_pattern, saved[-1].voice_announcements_enabled) == ("alarm", "long", True)


def test_a_damaged_stored_value_never_reaches_the_form():
    form = _form()
    s = AppSettings(); s.notification_sound = "garbage"; s.vibration_pattern = "garbage"
    form.set_settings(s)
    assert (form._sound_dropdown.value, form._vibration_pattern_dropdown.value) == ("default", "standard")


def test_changing_any_option_reports_all_three_valid_values_to_main():
    seen = []
    form = _form(on_notification_options_changed=lambda *a: seen.append(a))
    form._sound_dropdown.value = "ringtone"; form._sound_dropdown.on_change(None)
    form._vibration_pattern_dropdown.value = "short"; form._vibration_pattern_dropdown.on_change(None)
    form._voice_switch.value = True; form._voice_switch.on_change(None)
    assert seen == [("ringtone", "standard", False), ("ringtone", "short", False), ("ringtone", "short", True)]


def test_options_are_greyed_out_when_they_could_do_nothing():
    form = _form()
    form.set_settings(AppSettings(notifications_enabled=False))
    assert all(getattr(form, n).disabled for n in ("_sound_dropdown", "_voice_switch", "_vibration_pattern_dropdown",
                                                   "_vibration_preview_button"))
    form._notifications_switch.value = True
    form._vibration_switch.value = False
    form._apply_notification_dependency()
    assert not form._sound_dropdown.disabled and not form._voice_switch.disabled
    assert form._vibration_pattern_dropdown.disabled and form._vibration_preview_button.disabled
    form._vibration_switch.value = True
    form._apply_notification_dependency()
    assert not form._vibration_pattern_dropdown.disabled


def test_buttons_report_their_action_names():
    actions = []
    form = _form(on_notification_action=actions.append)
    for button in (form._sound_preview_button, form._vibration_preview_button, form._voice_preview_button,
                   form._voice_install_button, form._background_button):
        button.on_click(None)
    assert actions == ["preview_sound", "preview_vibration", "preview_voice", "install_voice", "battery"]


def test_system_status_row_shows_the_action_android_needs_and_hides_it_when_not_needed():
    actions = []
    form = _form(on_notification_action=actions.append)
    form.set_system_notification_status("заблоковано", False, "request_permission", "Дозволити сповіщення")
    assert form._system_button.visible and form._system_button.text == "Дозволити сповіщення"
    form._system_button.on_click(None)
    assert actions == ["request_permission"]
    form.set_system_notification_status("дозволено", True, None, "")
    assert not form._system_button.visible
    form._system_button.on_click(None)
    assert actions == ["request_permission"]                         # no stale action fires


def test_voice_install_button_only_when_the_voice_is_missing():
    form = _form()
    form.set_voice_status("нема голосу", False, True)
    assert form._voice_install_button.visible
    form.set_voice_status("є голос", True, False)
    assert not form._voice_install_button.visible and form._voice_status.value == "є голос"


def test_choices_survive_switching_sections():
    form = _form()
    form._sound_dropdown.value = "alarm"
    form._voice_switch.value = True
    for tab in (TAB_REGIONS, TAB_INTERFACE, TAB_NOTIFICATIONS):
        form.select_tab(tab)
    assert form._sound_dropdown.value == "alarm" and form._voice_switch.value is True


def test_the_critical_alerts_row_and_its_explanation_are_still_there_and_off_by_default():
    form = _form()
    texts = [c.value for c in _walk(form._tab_bodies[TAB_NOTIFICATIONS]) if isinstance(c, ft.Text)]
    assert "Критичні тривоги в беззвучному режимі" in texts
    assert any("Потребує вашого дозволу" in t for t in texts) and form._critical_switch.value is False


def test_the_sound_explanation_tells_the_truth_about_silent_mode():
    form = _form()
    texts = " ".join(c.value for c in _walk(form._tab_bodies[TAB_NOTIFICATIONS]) if isinstance(c, ft.Text))
    assert "беззвучний режим" in texts and "«Не турбувати»" in texts


def test_orange_voice_follows_whether_a_speech_engine_exists():
    assert _form()._orange_card._voice_available is False
    assert _form(voice_available=True)._orange_card._voice_available is True


# ------------------------------------------------------------------ status text honesty

def test_system_status_text():
    off = ns.describe_system(False, False)
    assert not off.ok and off.action is None and "лише на Android" in off.text
    blocked = ns.describe_system(True, False)
    assert not blocked.ok and blocked.action == "request_permission" and "лише ви" in blocked.text
    allowed = ns.describe_system(True, True)
    assert allowed.ok and allowed.action is None
    assert "не гарантує" in allowed.text and "працюватимуть" not in allowed.text           # reports permission, promises no delivery


@pytest.mark.parametrize("state,ok,install", [
    (None, False, False), (VoiceState.UNSUPPORTED, False, False), (VoiceState.STARTING, False, False),
    (VoiceState.READY, True, False), (VoiceState.NEEDS_VOICE_DATA, False, True), (VoiceState.ERROR, False, False)])
def test_voice_status_only_claims_ready_when_ready(state, ok, install):
    text, got_ok, got_install = ns.describe_voice(state)
    assert (got_ok, got_install) == (ok, install) and text
    assert ("доступний" in text) is (state is VoiceState.READY)


def test_background_status_always_states_the_missing_background_service():
    for value in (None, True, False):
        assert "не має фонової служби" in ns.describe_background(value)[0]
    assert ns.describe_background(False)[1:] == (False, True) and ns.describe_background(True)[1:] == (True, False)
    assert ns.describe_background(None)[1:] == (False, False)
    assert "Samsung" in ns.describe_background(True)[0]


# ------------------------------------------------------------------ server client wake

def test_wake_cuts_the_reconnect_wait_short_and_is_one_shot():
    from app.services.server_client import ServerClient
    client = ServerClient.__new__(ServerClient)
    client._running, client._force_repair, client._wake_requested = True, False, False
    start = time.monotonic()
    client.wake()
    asyncio.run(client._sleep_backoff(30))
    assert time.monotonic() - start < 1.0 and client._wake_requested is False
    start = time.monotonic()
    asyncio.run(client._sleep_backoff(0.6))                              # a later wait is NOT skipped
    assert time.monotonic() - start >= 0.5


# ------------------------------------------------------------------ main.py wiring (it cannot be executed in a test)

def _main_source() -> str:
    return (ROOT / "main.py").read_text(encoding="utf-8")


def test_main_routes_alert_and_threat_events_only_through_the_dispatcher():
    src = _main_source()
    ast.parse(src)
    assert "dispatcher.alert_started(regions)" in src and "dispatcher.threat_raised(raised)" in src
    handler = src[src.index("def on_region_alert_triggered"):src.index("# --- Small shared helpers")]
    assert "region_alert_haptic.vibrate" not in handler and "_show_snackbar" not in handler   # no second path
    assert "critical_bridge.post(" not in src                                                   # the dispatcher decides


def test_main_wires_recovery_lifecycle_voice_and_settings_actions():
    src = _main_source()
    for needle in ("dispatcher.note_connection(status_code == \"connected\")", "server_client.wake()",
                   "on_notification_options_changed=handle_notification_options_changed",
                   "on_notification_action=handle_notification_action", "voice_available=notifier.available",
                   "speak=dispatcher.speak if notifier.available else None", "refresh_notification_status()",
                   "notifier.request_notification_permission()"):
        assert needle in src, needle


def test_manifest_declares_vibrate_and_nothing_intrusive():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"android.permission.VIBRATE" = true' in text and "POST_NOTIFICATIONS" in text
    for intrusive in ("USE_FULL_SCREEN_INTENT", "SYSTEM_ALERT_WINDOW", "FOREGROUND_SERVICE", "RECEIVE_BOOT_COMPLETED",
                      "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS", "WAKE_LOCK", "WRITE_SETTINGS"):
        assert intrusive not in text
