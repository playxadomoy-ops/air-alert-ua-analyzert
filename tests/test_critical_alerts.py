"""Critical alerts in silent mode: gating, honest UI states, defaults, and the bridge's failure handling.

The bridge is exercised against a FAKE jnius: this checks our call flow and that every failure degrades to
"unavailable". It does NOT prove real Android / Samsung behaviour (not tested on a device).
"""
from __future__ import annotations

import ast
from unittest.mock import MagicMock

import pytest

from app.models.settings_models import AppSettings
from app.services import critical_alerts as ca
from app.services.critical_alerts import Availability, DeviceState, describe, evaluate, may_post


def test_default_is_off_and_old_settings_blobs_stay_off():
    assert AppSettings().critical_alerts_silent_mode is False
    assert AppSettings.from_dict({"notifications_enabled": True}).critical_alerts_silent_mode is False
    assert AppSettings.from_dict({"critical_alerts_silent_mode": "yes"}).critical_alerts_silent_mode is False
    on = AppSettings(critical_alerts_silent_mode=True)
    assert AppSettings.from_dict(on.to_dict()).critical_alerts_silent_mode is True


@pytest.mark.parametrize("device,expected", [
    (DeviceState(False, False, False), Availability.UNSUPPORTED),
    (DeviceState(False, True, True), Availability.UNSUPPORTED),
    (DeviceState(True, False, True), Availability.NOTIFICATIONS_BLOCKED),
    (DeviceState(True, True, False), Availability.NEEDS_DND_ACCESS),
    (DeviceState(True, True, True), Availability.READY),
])
def test_availability(device, expected):
    assert evaluate(device) is expected


def test_posting_requires_user_opt_in_and_granted_access():
    for availability in Availability:
        assert may_post(False, availability) is False
        assert may_post(True, availability) is (availability is Availability.READY)


def test_ui_never_claims_more_than_android_granted():
    ready = describe(True, Availability.READY)
    assert ready.ok and ready.action is None
    partial = describe(True, Availability.NEEDS_DND_ACCESS)
    assert not partial.ok and partial.action == "dnd" and "Частково" in partial.status_text
    assert "звучати" not in describe(True, Availability.UNSUPPORTED).status_text
    assert describe(True, Availability.NOTIFICATIONS_BLOCKED).action == "notifications"
    assert not describe(False, Availability.READY).status_text.startswith("Готово")   # off by the user -> no 'ready'


# ---- bridge against a fake jnius ---------------------------------------------------------------------------------

class _Manager:
    def __init__(self, allowed=True, granted=True):
        self.allowed, self.granted, self.notified, self.channels = allowed, granted, [], []

    def areNotificationsEnabled(self): return self.allowed
    def isNotificationPolicyAccessGranted(self): return self.granted
    def createNotificationChannel(self, ch): self.channels.append(ch)
    def notify(self, i, n): self.notified.append(i)


def _jnius(manager, sdk=34):
    class Ctx:
        def getSystemService(self, _name): return manager
        def getApplicationInfo(self): return MagicMock(icon=1)
        def getPackageName(self): return "com.airalertanalyzer"
        started = []
        def startActivity(self, intent): self.started.append(intent)

    ctx = Ctx()
    classes = {
        "com.flet.serious_python_android.PythonActivity": MagicMock(mActivity=ctx),
        "android.content.Context": MagicMock(NOTIFICATION_SERVICE="notification"),
        "android.os.Build$VERSION": MagicMock(SDK_INT=sdk),
    }
    module = MagicMock()
    module.autoclass = lambda name: classes.get(name, MagicMock())
    module.ctx = ctx
    return module


def test_bridge_probe_reports_real_state():
    assert ca.AndroidCriticalAlerts(_jnius(_Manager(True, False))).probe() == DeviceState(True, True, False)
    assert ca.AndroidCriticalAlerts(_jnius(_Manager(False, True))).probe() == DeviceState(True, False, True)


def test_bridge_without_jnius_is_unsupported_not_ready():
    bridge = ca.AndroidCriticalAlerts()          # no jnius on a desktop/test machine
    assert bridge.probe() == DeviceState(False, False, False)
    assert bridge.post("t", "x") is False and bridge.open_dnd_access_settings() is False


def test_post_refuses_without_dnd_access_and_creates_channel_only_after_it():
    manager = _Manager(True, False)
    bridge = ca.AndroidCriticalAlerts(_jnius(manager))
    assert bridge.post("Тривога", "Київська область") is False
    assert manager.channels == [] and manager.notified == []             # nothing created before access exists
    manager.granted = True
    assert bridge.post("Тривога", "Київська область") is True
    assert len(manager.channels) == 1 and manager.notified == [7001]


def test_post_rechecks_access_each_time_it_can_be_revoked():
    manager = _Manager(True, True)
    bridge = ca.AndroidCriticalAlerts(_jnius(manager))
    assert bridge.post("a", "b") is True
    manager.granted = False
    assert bridge.post("a", "b") is False and manager.notified == [7001]


def test_bridge_errors_never_raise():
    class Boom:
        def getSystemService(self, _): raise RuntimeError("jni")
    module = MagicMock()
    module.autoclass = lambda name: MagicMock(mActivity=Boom()) if "PythonActivity" in name else MagicMock()
    bridge = ca.AndroidCriticalAlerts(module)
    assert bridge.probe() == DeviceState(False, False, False)
    assert bridge.post("a", "b") is False


def test_settings_actions_open_the_system_screens():
    module = _jnius(_Manager())
    bridge = ca.AndroidCriticalAlerts(module)
    assert bridge.open_dnd_access_settings() is True and bridge.open_notification_settings() is True
    assert len(module.ctx.started) == 2


def test_manifest_declares_only_what_is_needed():
    """ACCESS_NOTIFICATION_POLICY merely lists the app on Android's DND-access screen (user still grants it)."""
    text = open("pyproject.toml", encoding="utf-8").read()
    assert "ACCESS_NOTIFICATION_POLICY" in text and "POST_NOTIFICATIONS" in text
    for intrusive in ("USE_FULL_SCREEN_INTENT", "SYSTEM_ALERT_WINDOW", "WRITE_SETTINGS", "FOREGROUND_SERVICE",
                      "RECEIVE_BOOT_COMPLETED", "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"):
        assert intrusive not in text


# ---- Settings row ------------------------------------------------------------------------------------------------

def test_settings_row_default_off_status_and_callbacks():
    from app.ui.views.settings_view import SettingsView

    changed, actions = [], []
    view = SettingsView(on_save=lambda s: None, on_reset=lambda: None,
                        on_critical_alerts_changed=changed.append, on_critical_alerts_action=actions.append)
    assert view._critical_switch.value is False
    view.set_settings(AppSettings(critical_alerts_silent_mode=True))
    assert view._critical_switch.value is True
    assert view._build_settings_from_form().critical_alerts_silent_mode is True
    view.set_critical_alerts_status("x", False, "dnd", "Надати доступ")
    assert view._critical_button.visible and view._critical_button.text == "Надати доступ"
    view._critical_switch.value = False
    view._handle_critical_change(None)
    view._handle_critical_action(None)
    assert changed == [False] and actions == ["dnd"]
    view.set_critical_alerts_status("ok", True, None, "")
    assert view._critical_button.visible is False


def test_main_module_still_parses():
    ast.parse(open("main.py", encoding="utf-8").read())
