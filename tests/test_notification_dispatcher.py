"""Dispatcher: effects chosen from a decision, fallbacks, failure isolation, connection-gap flagging."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models.alert_models import Region, RiskLevel
from app.models.settings_models import AppSettings
from app.services import notification_dispatcher as nd
from app.services.notification_center import NotificationPolicy
from app.services.notification_dispatcher import Effects, NotificationDispatcher
from app.services.danger_levels import RED_TEXT

KYIV, LVIV = Region.KYIV_OBLAST, Region.LVIV
T0 = datetime(2026, 11, 28, 12, 0, 0)


class Clock:
    def __init__(self): self.now = T0
    def __call__(self): return self.now
    def advance(self, s): self.now += timedelta(seconds=s)


class Rig:
    def __init__(self, settings=None, *, system=True, speak=True, system_result=True, critical=False):
        self.settings = settings or AppSettings()
        self.clock = Clock()
        self.toasts, self.haptics, self.posts, self.spoken, self.logs = [], [], [], [], []
        self.system_result = system_result

        def system_notify(title, text, **kw):
            self.posts.append((title, text, kw))
            if isinstance(self.system_result, Exception):
                raise self.system_result
            return self.system_result

        def speak_fn(text, critical):
            self.spoken.append((text, critical))
            return True

        self.fx = Effects(toast=self.toasts.append, haptic=lambda: self.haptics.append(1),
                          system_notify=system_notify if system else None, speak=speak_fn if speak else None,
                          preview_sound=lambda k: True, preview_vibration=lambda k: True)
        self.d = NotificationDispatcher(NotificationPolicy(clock=self.clock), lambda: self.settings, self.fx,
                                        critical_ready=lambda: critical, clock=self.clock, log=self.logs.append)


def test_alert_goes_to_the_system_notification_with_the_chosen_sound_and_vibration_only():
    rig = Rig(AppSettings(notification_sound="alarm", vibration_pattern="long"))
    rig.d.alert_started([KYIV])
    title, text, kw = rig.posts[0]
    assert (title, text) == ("Повітряна тривога", "Київська область")
    assert kw == {"sound": "alarm", "vibration": "long", "critical": False, "notification_id": 7101}
    assert rig.toasts == [] and rig.haptics == []                 # shown once, by the path that worked


def test_fallback_to_snackbar_and_haptic_when_the_system_notification_cannot_be_posted():
    rig = Rig(system_result=False)                                # e.g. notifications blocked in Android settings
    rig.d.alert_started([KYIV])
    assert rig.toasts == ["Повітряна тривога: Київська область"] and rig.haptics == [1]


def test_fallback_when_there_is_no_android_bridge_at_all():
    rig = Rig(system=False)
    rig.d.alert_started([KYIV])
    assert len(rig.toasts) == 1 and rig.haptics == [1] and rig.posts == []


def test_fallback_respects_the_vibration_switch():
    rig = Rig(AppSettings(vibration_enabled=False), system=False)
    rig.d.alert_started([KYIV])
    assert len(rig.toasts) == 1 and rig.haptics == []


def test_an_exception_in_the_system_path_falls_back_and_never_escapes():
    rig = Rig(system_result=RuntimeError("jni"))
    rig.d.alert_started([KYIV])
    assert len(rig.toasts) == 1 and any("jni" in line for line in rig.logs)


def test_voice_only_when_enabled_and_exactly_once_per_event():
    rig = Rig(AppSettings(voice_announcements_enabled=False))
    rig.d.alert_started([KYIV])
    assert rig.spoken == []
    rig = Rig(AppSettings(voice_announcements_enabled=True))
    rig.d.alert_started([KYIV])
    rig.d.alert_started([KYIV])                                   # re-announced by a poll: no second voice, no second post
    assert rig.spoken == [(RED_TEXT, False)] and len(rig.posts) == 1


def test_a_failing_speech_engine_never_breaks_the_notification():
    rig = Rig(AppSettings(voice_announcements_enabled=True))
    rig.fx.speak = lambda text, critical: (_ for _ in ()).throw(RuntimeError("tts"))
    rig.d.alert_started([KYIV])
    assert len(rig.posts) == 1 and any("tts" in line for line in rig.logs)


def test_voice_enabled_without_a_speech_engine_is_logged_not_raised():
    rig = Rig(AppSettings(voice_announcements_enabled=True), speak=False)
    rig.d.alert_started([KYIV])
    assert any("недоступне" in line for line in rig.logs)


def test_master_switch_off_does_nothing_at_all():
    rig = Rig(AppSettings(notifications_enabled=False, voice_announcements_enabled=True))
    rig.d.alert_started([KYIV])
    rig.d.threat_raised([(KYIV, RiskLevel.HIGH)])
    assert rig.posts == rig.toasts == rig.haptics == rig.spoken == []


def test_critical_alert_uses_the_critical_route_only_when_user_enabled_and_android_ready():
    rig = Rig(AppSettings(critical_alerts_silent_mode=True), critical=True)
    rig.d.alert_started([KYIV])
    assert rig.posts[0][2]["critical"] is True and rig.posts[0][2]["notification_id"] == 7001
    off = Rig(AppSettings(critical_alerts_silent_mode=False), critical=True)         # Android ready, user did not ask
    off.d.alert_started([KYIV])
    assert off.posts[0][2]["critical"] is False
    not_granted = Rig(AppSettings(critical_alerts_silent_mode=True), critical=False)  # user asked, Android did not grant
    not_granted.d.alert_started([KYIV])
    assert not_granted.posts[0][2]["critical"] is False


def test_critical_speech_uses_the_critical_flag():
    rig = Rig(AppSettings(critical_alerts_silent_mode=True, voice_announcements_enabled=True), critical=True)
    rig.d.alert_started([KYIV])
    assert rig.spoken[0][1] is True


def test_a_probe_failure_never_makes_an_alert_critical():
    rig = Rig(AppSettings(critical_alerts_silent_mode=True))
    rig.d._critical_ready = lambda: (_ for _ in ()).throw(RuntimeError("probe"))
    rig.d.alert_started([KYIV])
    assert rig.posts[0][2]["critical"] is False


def test_threat_rise_posts_on_its_own_slot_and_is_never_critical():
    rig = Rig(AppSettings(critical_alerts_silent_mode=True), critical=True)
    rig.d.threat_raised([(KYIV, RiskLevel.HIGH)])
    title, text, kw = rig.posts[0]
    assert title == "Загроза" and "Високий рівень" in text and kw["notification_id"] == 7102 and kw["critical"] is False


# ------------------------------------------------------------------ connection gaps

def test_events_right_after_a_long_outage_are_flagged_as_found_after_the_gap():
    rig = Rig()
    rig.d.note_connection(True)
    rig.clock.advance(5)
    rig.d.note_connection(False)
    rig.clock.advance(120)
    rig.d.note_connection(True)
    rig.d.alert_started([KYIV])
    assert rig.posts[0][1].endswith("(виявлено після перерви в зв'язку)")


def test_a_short_blip_is_not_a_gap():
    rig = Rig()
    rig.d.note_connection(True)
    rig.d.note_connection(False)
    rig.clock.advance(nd.MIN_GAP.total_seconds() - 1)
    rig.d.note_connection(True)
    rig.d.alert_started([KYIV])
    assert "перерви" not in rig.posts[0][1]


def test_the_catch_up_flag_expires():
    rig = Rig()
    rig.d.note_connection(False)
    rig.clock.advance(100)
    rig.d.note_connection(True)
    rig.clock.advance(nd.RECOVERY_WINDOW.total_seconds() + 1)
    rig.d.alert_started([KYIV])
    assert "перерви" not in rig.posts[0][1]


def test_repeated_identical_connection_states_change_nothing():
    rig = Rig()
    rig.d.note_connection(False)
    rig.clock.advance(100)
    rig.d.note_connection(False)                                  # still offline: the offline timestamp must not reset
    rig.clock.advance(5)
    rig.d.note_connection(True)
    rig.d.alert_started([KYIV])
    assert "перерви" in rig.posts[0][1]


# ------------------------------------------------------------------ previews / orange

def test_previews_use_the_bridge_and_vibration_falls_back_to_the_haptic():
    rig = Rig()
    assert rig.d.preview_sound("alarm") is True and rig.d.preview_vibration("long") is True and rig.haptics == []
    rig.fx.preview_vibration = lambda k: False                    # no vibrator API
    assert rig.d.preview_vibration("long") is True and rig.haptics == [1]
    rig.fx.preview_sound = None
    assert rig.d.preview_sound("alarm") is False


def test_preview_voice_speaks_a_test_sentence_regardless_of_the_voice_switch():
    rig = Rig(AppSettings(voice_announcements_enabled=False))
    assert rig.d.preview_voice() is True and "перевірка" in rig.spoken[0][0]


def test_orange_speech_goes_through_the_same_engine_only_when_voice_is_enabled():
    off = Rig(AppSettings(voice_announcements_enabled=False))
    assert off.d.speak("Помаранчевий рівень") is False and off.spoken == []
    on = Rig(AppSettings(voice_announcements_enabled=True))
    assert on.d.speak("Помаранчевий рівень") is True and on.spoken[0][0] == "Помаранчевий рівень"
    muted = Rig(AppSettings(voice_announcements_enabled=True, notifications_enabled=False))
    assert muted.d.speak("x") is False
