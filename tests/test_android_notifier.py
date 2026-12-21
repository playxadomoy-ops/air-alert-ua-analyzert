"""AndroidNotifier against a RECORDING fake jnius.

This verifies OUR call flow: which channel is created for which choice, with which arguments, that permissions are
re-checked, that a missing Ukrainian voice is reported as missing, and that every failure degrades to False rather than
raising. It does NOT prove behaviour on a real Android / Samsung Galaxy A07: that was not tested (no device).
"""
from __future__ import annotations

import pytest

from app.models import notification_options as opts
from app.services import android_notifier as an
from app.services.android_notifier import AndroidNotifier, VoiceState, channel_id


class Rec:
    """Records every method call as (name, args)."""
    def __init__(self): self.calls = []
    def _rec(self, name, *args): self.calls.append((name, args))


class Channel(Rec):
    def __init__(self, cid, name, importance):
        super().__init__(); self.id, self.importance = cid, importance
    def setDescription(self, d): self._rec("setDescription", d)
    def setBypassDnd(self, v): self._rec("setBypassDnd", v)
    def enableVibration(self, v): self._rec("enableVibration", v)
    def setVibrationPattern(self, p): self._rec("setVibrationPattern", list(p))
    def setSound(self, uri, attrs): self._rec("setSound", uri, attrs)
    def get(self, name):
        return [a for n, a in self.calls if n == name]


class Attrs:
    def __init__(self): self.usage = self.content = None
    def setUsage(self, u): self.usage = u; return self
    def setContentType(self, c): self.content = c; return self
    def build(self): return ("attrs", self.usage, self.content)


class Builder(Rec):
    def __init__(self, *args): super().__init__(); self.args = args
    def __getattr__(self, name):
        if name.startswith("set"):
            return lambda *a: self._rec(name, *a)
        raise AttributeError(name)
    def build(self): return self


class Manager:
    def __init__(self, allowed=True, granted=True):
        self.allowed, self.granted, self.channels, self.notified = allowed, granted, {}, []
    def areNotificationsEnabled(self): return self.allowed
    def isNotificationPolicyAccessGranted(self): return self.granted
    def createNotificationChannel(self, ch): self.channels[ch.id] = ch
    def notify(self, i, n): self.notified.append((i, n))


class Vibrator(Rec):
    def __init__(self, has=True): super().__init__(); self.has = has
    def hasVibrator(self): return self.has
    def vibrate(self, *a): self._rec("vibrate", *a)


class Ringtone(Rec):
    def setAudioAttributes(self, a): self._rec("setAudioAttributes", a)
    def play(self): self._rec("play")
    def stop(self): self._rec("stop")


class TTS(Rec):
    last = None
    language_result = 0
    speak_result = 0
    def __init__(self, ctx, listener):
        super().__init__(); self.listener = listener; TTS.last = self
        self.bound = 0                      # what playSilentUtterance returns: 0 = bound, -1 = not (yet)
    def playSilentUtterance(self, ms, mode, uid): return self.bound
    def setLanguage(self, locale): self._rec("setLanguage", locale); return TTS.language_result
    def setAudioAttributes(self, a): self._rec("setAudioAttributes", a)
    def speak(self, text, mode, params, uid): self._rec("speak", text, mode, params, uid); return TTS.speak_result
    def shutdown(self): self._rec("shutdown")


class Context:
    def __init__(self, world):
        self.w = world
        self.started, self.permission_requests = [], []
    def getSystemService(self, name):
        if name == "notification": return self.w.manager
        if name == "power": return self.w.power
        if name == "vibrator_manager": return self.w.vibrator_manager
        if name == "vibrator": return self.w.vibrator
    def getApplicationInfo(self): return type("I", (), {"icon": 17})()
    def getPackageName(self): return "com.airalertanalyzer"
    def getPackageManager(self): return type("PM", (), {"getLaunchIntentForPackage": lambda s, p: "launch-intent"})()
    def startActivity(self, intent): self.started.append(intent.action)
    def requestPermissions(self, perms, code): self.permission_requests.append((list(perms), code))


class World:
    def __init__(self, sdk=36, allowed=True, granted=True, has_vibrator=True):
        self.sdk = sdk
        self.manager = Manager(allowed, granted)
        self.vibrator = Vibrator(has_vibrator)
        self.vibrator_manager = type("VM", (), {"getDefaultVibrator": lambda s, v=self.vibrator: v})()
        self.power = type("P", (), {"ignoring": False,
                                    "isIgnoringBatteryOptimizations": lambda s, pkg: s.ignoring})()
        self.ctx = Context(self)
        self.builders, self.ringtones = [], []
        w = self

        class Intent:
            FLAG_ACTIVITY_NEW_TASK = 1
            def __init__(self, action): self.action = action
            def putExtra(self, *a): return self
            def addFlags(self, f): return self

        class RingtoneManager:
            TYPE_RINGTONE, TYPE_NOTIFICATION, TYPE_ALARM = 1, 2, 4
            @staticmethod
            def getDefaultUri(kind): return f"uri:{kind}"
            @staticmethod
            def getRingtone(ctx, uri):
                r = Ringtone(); r.uri = uri; w.ringtones.append(r); return r

        class NBuilder(Builder):
            def __init__(self, *a): super().__init__(*a); w.builders.append(self)

        class Locale:
            def __init__(self, lang, country): self.lang, self.country = lang, country

        class PendingIntent:
            FLAG_UPDATE_CURRENT, FLAG_IMMUTABLE = 134217728, 67108864
            @staticmethod
            def getActivity(ctx, code, intent, flags): return ("pending", intent, flags)

        class VibrationEffect:
            @staticmethod
            def createWaveform(p, r): return ("wave", list(p), r)

        classes = {
            "com.flet.serious_python_android.PythonActivity": type("PA", (), {"mActivity": self.ctx}),
            "android.content.Context": type("C", (), {"NOTIFICATION_SERVICE": "notification", "POWER_SERVICE": "power"}),
            "android.os.Build$VERSION": type("V", (), {"SDK_INT": sdk}),
            "android.app.NotificationChannel": Channel, "android.media.AudioAttributes$Builder": Attrs,
            "android.media.RingtoneManager": RingtoneManager, "android.app.Notification$Builder": NBuilder,
            "android.content.Intent": Intent, "android.app.PendingIntent": PendingIntent,
            "android.os.VibrationEffect": VibrationEffect, "java.util.Locale": Locale,
            "android.speech.tts.TextToSpeech": TTS,
            "java.lang.String": str,
        }

        class PythonJavaClass:
            pass

        self.module = type("jnius", (), {
            "autoclass": staticmethod(lambda name: classes[name]),
            "PythonJavaClass": PythonJavaClass,
            "java_method": staticmethod(lambda sig: (lambda f: f)),
        })


def _notifier(world=None, **kw):
    world = world or World()
    logs = []
    PENDING.clear()
    kw.setdefault("spawn", PENDING.append)        # the engine-wait thread is run by hand, via _init()
    kw.setdefault("sleep", lambda _s: None)
    return AndroidNotifier(world.module, log=logs.append, **kw), world, logs


PENDING: list = []


# ------------------------------------------------------------------ system notifications

def test_each_sound_and_vibration_pair_gets_its_own_versioned_channel_with_the_right_settings():
    n, w, _ = _notifier()
    assert n.post_notification("T", "x", sound="alarm", vibration="long") is True
    ch = w.manager.channels[channel_id("alarm", "long")]
    assert ch.importance == 4 and ch.get("enableVibration") == [(True,)]
    assert ch.get("setVibrationPattern") == [(list(opts.VIBRATION_PATTERNS["long"][1]),)]
    assert ch.get("setSound")[0][0] == "uri:4"                              # the ALARM tone
    assert ch.get("setBypassDnd") == []                                     # an ordinary channel never asks to bypass DND
    n.post_notification("T", "x", sound="default", vibration="short")
    assert set(w.manager.channels) == {channel_id("alarm", "long"), channel_id("default", "short")}
    assert w.manager.channels[channel_id("default", "short")].get("setSound")[0][0] == "uri:2"   # notification tone


def test_channel_ids_are_literal_versioned_and_distinct_per_choice():
    """Pinned literally (not via channel_id()) so a change to the scheme is a conscious decision: ids are persisted by
    Android, and a channel's sound/vibration cannot be edited after creation."""
    assert channel_id("alarm", "long") == "air_alerts_v1_alarm_long"
    assert channel_id("default", "off") == "air_alerts_v1_default_off"
    assert channel_id("bogus", "bogus") == "air_alerts_v1_default_off"
    ids = {channel_id(s, v) for s, _ in opts.SOUNDS for v in (*opts.VIBRATION_PATTERNS, "off")}
    assert len(ids) == len(opts.SOUNDS) * (len(opts.VIBRATION_PATTERNS) + 1)
    n, w, _ = _notifier()
    n.post_notification("T", "x", sound="alarm", vibration="standard")
    n.post_notification("T", "x", sound="ringtone", vibration="standard")
    assert set(w.manager.channels) == {"air_alerts_v1_alarm_standard", "air_alerts_v1_ringtone_standard"}


def test_a_channel_is_created_once_not_on_every_post():
    n, w, _ = _notifier()
    for _ in range(3):
        n.post_notification("T", "x", sound="default", vibration="standard")
    assert len(w.manager.channels) == 1 and len(w.manager.notified) == 3


def test_no_sound_and_no_vibration_choices_are_honoured_by_the_channel():
    n, w, _ = _notifier()
    n.post_notification("T", "x", sound="none", vibration="off")
    ch = w.manager.channels[channel_id("none", "off")]
    assert ch.get("setSound") == [(None, None)] and ch.get("enableVibration") == [(False,)]
    assert ch.get("setVibrationPattern") == []


def test_the_notification_carries_text_priority_category_and_opens_the_app_on_tap():
    n, w, _ = _notifier()
    n.post_notification("Повітряна тривога", "Київська область", sound="default", vibration="standard", notification_id=7101)
    b = w.builders[0]
    names = {c[0]: c[1] for c in b.calls}
    assert b.args[1] == channel_id("default", "standard")
    assert names["setContentTitle"] == ("Повітряна тривога",) and names["setContentText"] == ("Київська область",)
    assert names["setCategory"] == ("alarm",) and "setContentIntent" in names and names["setSmallIcon"] == (17,)
    assert w.manager.notified[0][0] == 7101                                  # one slot per kind: replaces, never stacks


def test_blocked_notifications_return_false_without_creating_anything():
    n, w, _ = _notifier(World(allowed=False))
    assert n.post_notification("T", "x", sound="default", vibration="standard") is False
    assert w.manager.channels == {} and w.manager.notified == []


def test_permission_is_rechecked_every_time_it_can_be_revoked():
    n, w, _ = _notifier()
    assert n.post_notification("T", "x", sound="default", vibration="standard") is True
    w.manager.allowed = False
    assert n.post_notification("T", "x", sound="default", vibration="standard") is False


def test_before_oreo_there_are_no_channels_and_the_notification_carries_sound_and_vibration():
    n, w, _ = _notifier(World(sdk=24))
    assert n.post_notification("T", "x", sound="ringtone", vibration="short") is True
    assert w.manager.channels == {}
    b = {c[0]: c[1] for c in w.builders[0].calls}
    assert b["setSound"] == ("uri:1",) and b["setVibrate"] == (list(opts.VIBRATION_PATTERNS["short"][1]),)
    assert len(w.builders[0].args) == 1                                     # Builder(context): no channel id


def test_critical_goes_through_the_dnd_channel_with_the_users_vibration_and_only_with_access():
    n, w, _ = _notifier()
    assert n.post_notification("T", "x", sound="default", vibration="long", critical=True, notification_id=7001) is True
    cid = "critical_air_alerts_v2_long"
    ch = w.manager.channels[cid]
    assert ch.get("setBypassDnd") == [(True,)] and ch.get("setSound")[0][0] == "uri:4"
    assert ch.get("setVibrationPattern") == [(list(opts.VIBRATION_PATTERNS["long"][1]),)]
    assert w.manager.notified[0][0] == 7001
    assert not any(k.startswith("air_alerts") for k in w.manager.channels)  # not ALSO posted as an ordinary alert


def test_critical_without_dnd_access_is_refused_not_downgraded_silently():
    n, w, _ = _notifier(World(granted=False))
    assert n.post_notification("T", "x", sound="default", vibration="long", critical=True) is False
    assert w.manager.channels == {} and w.manager.notified == []            # the caller then falls back to an ordinary alert


def test_critical_vibration_off_creates_a_channel_without_vibration():
    n, w, _ = _notifier()
    n.post_notification("T", "x", sound="default", vibration="off", critical=True)
    assert w.manager.channels["critical_air_alerts_v2_off"].get("enableVibration") == [(False,)]


def test_without_jnius_everything_is_false_or_unknown_and_nothing_raises():
    n = AndroidNotifier()
    assert not n.available and n.voice_state is VoiceState.UNSUPPORTED
    assert (n.post_notification("t", "x", sound="default", vibration="standard"), n.preview_sound("alarm"),
            n.preview_vibration("long"), n.speak("x"), n.request_notification_permission(),
            n.open_battery_settings(), n.open_voice_install(), n.notifications_allowed()) == (False,) * 8
    assert n.is_ignoring_battery_optimizations() is None and n.start_voice() is VoiceState.UNSUPPORTED


def test_a_jni_failure_degrades_to_false():
    n, w, logs = _notifier()
    w.manager.createNotificationChannel = lambda ch: (_ for _ in ()).throw(RuntimeError("jni"))
    assert n.post_notification("T", "x", sound="default", vibration="standard") is False and logs


# ------------------------------------------------------------------ permissions and system screens

def test_runtime_permission_is_requested_only_on_android_13_plus_and_only_if_not_allowed():
    n, w, _ = _notifier(World(sdk=36, allowed=False))
    assert n.request_notification_permission() is True
    assert w.ctx.permission_requests == [(["android.permission.POST_NOTIFICATIONS"], 7002)]
    n2, w2, _ = _notifier(World(sdk=36, allowed=True))
    assert n2.request_notification_permission() is False and w2.ctx.permission_requests == []
    n3, w3, _ = _notifier(World(sdk=31, allowed=False))
    assert n3.request_notification_permission() is False and w3.ctx.permission_requests == []


def test_battery_status_and_settings_screen():
    n, w, _ = _notifier()
    assert n.is_ignoring_battery_optimizations() is False
    w.power.ignoring = True
    assert n.is_ignoring_battery_optimizations() is True
    assert n.open_battery_settings() is True and w.ctx.started[-1] == "android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS"


def test_voice_install_opens_the_tts_data_screen_and_falls_back_to_tts_settings():
    n, w, _ = _notifier()
    assert n.open_voice_install() is True and w.ctx.started == ["android.speech.tts.engine.INSTALL_TTS_DATA"]
    real = w.ctx.startActivity
    w.ctx.startActivity = lambda i: (_ for _ in ()).throw(RuntimeError("no activity")) if i.action.endswith("INSTALL_TTS_DATA") else real(i)
    n2, _w2, _ = _notifier(w)
    assert n2.open_voice_install() is True and w.ctx.started[-1] == "com.android.settings.TTS_SETTINGS"


# ------------------------------------------------------------------ previews

def test_sound_preview_plays_the_chosen_tone_with_matching_usage_and_stops(monkeypatch):
    n, w, _ = _notifier()
    monkeypatch.setattr(an, "_PREVIEW_SECONDS", 60)
    assert n.preview_sound("alarm") is True
    r = w.ringtones[0]
    assert r.uri == "uri:4" and ("play", ()) in r.calls
    assert r.calls[0][1][0][1] == 4                                         # AudioAttributes usage = ALARM
    n.preview_sound("default")                                              # a second preview stops the first
    assert ("stop", ()) in r.calls and w.ringtones[1].uri == "uri:2"
    n.stop_preview()
    assert ("stop", ()) in w.ringtones[1].calls


def test_no_sound_has_nothing_to_preview():
    n, w, _ = _notifier()
    assert n.preview_sound("none") is False and w.ringtones == []


def test_vibration_preview_uses_the_chosen_pattern():
    n, w, _ = _notifier()
    assert n.preview_vibration("standard") is True
    assert w.vibrator.calls == [("vibrate", (("wave", list(opts.VIBRATION_PATTERNS["standard"][1]), -1),))]
    n2, w2, _ = _notifier(World(sdk=24))
    n2.preview_vibration("short")
    assert w2.vibrator.calls == [("vibrate", (list(opts.VIBRATION_PATTERNS["short"][1]), -1))]


def test_vibration_preview_reports_a_phone_without_a_vibrator_and_unknown_keys():
    n, w, _ = _notifier(World(has_vibrator=False))
    assert n.preview_vibration("standard") is False and w.vibrator.calls == []
    assert _notifier()[0].preview_vibration("nonsense") is False


# ------------------------------------------------------------------ Ukrainian voice

@pytest.fixture(autouse=True)
def _reset_tts():
    TTS.last, TTS.language_result, TTS.speak_result = None, 0, 0


def _init(status=0):
    TTS.last.bound = status
    PENDING.pop(0)()


def test_voice_checks_that_ukrainian_is_available_and_reports_ready():
    states = []
    n, w, _ = _notifier(on_voice_state=states.append)
    assert n.start_voice() is VoiceState.STARTING and states == [VoiceState.STARTING]
    _init()
    locale = TTS.last.calls[0][1][0]
    assert (locale.lang, locale.country) == ("uk", "UA")
    assert n.voice_state is VoiceState.READY and states[-1] is VoiceState.READY


@pytest.mark.parametrize("result", [-1, -2])
def test_missing_ukrainian_voice_is_reported_as_missing_never_as_ready(result):
    TTS.language_result = result
    n, w, _ = _notifier()
    n.start_voice(); _init()
    assert n.voice_state is VoiceState.NEEDS_VOICE_DATA
    assert n.speak("Увага!") is False and not [c for c in TTS.last.calls if c[0] == "speak"]


def test_speech_requested_before_the_engine_is_ready_is_spoken_once_when_it_is():
    n, w, _ = _notifier()
    assert n.speak("перше") is True and n.speak("останнє") is True          # engine still initialising: queued
    _init()
    spoken = [c[1][0] for c in TTS.last.calls if c[0] == "speak"]
    assert spoken == ["перше", "останнє"]                                   # nothing dropped (a cancellation!), once each


def test_red_announcement_interrupts_everything_else_queues_and_a_test_never_interrupts():
    from app.services.danger_levels import ALL_CLEAR_TEXT, RED_TEXT
    n, w, _ = _notifier()
    n.start_voice(); _init()
    for text in (ALL_CLEAR_TEXT, "Тест. Це не справжня тривога. " + RED_TEXT, RED_TEXT):
        assert n.speak(text) is True
    modes = [c[1][1] for c in TTS.last.calls if c[0] == "speak"]
    assert modes == [1, 1, 0]                                               # ADD, ADD, FLUSH (only the real RED)


def test_a_waiting_red_announcement_replaces_what_was_waiting():
    from app.services.danger_levels import RED_TEXT
    n, w, _ = _notifier()
    n.speak("старе"); n.speak(RED_TEXT)
    _init()
    assert [c[1][0] for c in TTS.last.calls if c[0] == "speak"] == [RED_TEXT]


def test_ordinary_speech_follows_the_ringer_and_only_critical_speech_uses_the_alarm_stream():
    n, w, _ = _notifier()
    n.start_voice(); _init()
    assert n.speak("a") is True and n.speak("b", critical=True) is True
    usages = [c[1][0][1] for c in TTS.last.calls if c[0] == "setAudioAttributes"]
    contents = [c[1][0][2] for c in TTS.last.calls if c[0] == "setAudioAttributes"]
    assert usages == [5, 4] and set(contents) == {1}                        # NOTIFICATION, then ALARM; both SPEECH
    speak = [c for c in TTS.last.calls if c[0] == "speak"][0][1]
    assert speak == ("a", 1, None, "air-alert")      # QUEUE_ADD: only a real RED interrupts


def test_engine_init_failure_is_an_error_state_and_the_next_announcement_retries_cleanly():
    n, w, _ = _notifier()
    n.start_voice(); first = TTS.last; _init(status=-1)
    assert n.voice_state is VoiceState.ERROR and ("shutdown", ()) in first.calls      # the failed engine was released
    assert n.speak("x") is True                      # the next announcement starts a FRESH attempt (queued)...
    assert TTS.last is not first and n.voice_state is VoiceState.STARTING
    _init(status=-1)                                 # ...which fails again: nothing is ever spoken, state stays honest
    assert n.voice_state is VoiceState.ERROR and not [c for c in TTS.last.calls if c[0] == "speak"]


def test_a_failing_speak_call_returns_false():
    n, w, logs = _notifier()
    n.start_voice(); _init()
    TTS.speak_result = -1
    assert n.speak("x") is False


def test_an_exception_while_starting_the_engine_is_an_error_not_a_crash():
    def boom(name):
        raise RuntimeError("no tts")
    jnius = type("J", (), {"autoclass": staticmethod(boom), "PythonJavaClass": object,
                           "java_method": staticmethod(lambda sig: (lambda f: f))})
    n = AndroidNotifier(jnius)
    assert n.start_voice() is VoiceState.ERROR


# ------------------------------------------------------------------ crash regression

def test_no_java_listener_or_python_proxy_is_ever_created():
    n, w, _ = _notifier()

    class Forbidden:
        def __init__(self, *a): raise AssertionError("a pyjnius proxy must not be built")
    w.module.PythonJavaClass = Forbidden
    n.start_voice()
    assert TTS.last.listener is None
    _init()
    assert n.voice_state is VoiceState.READY


def test_repeated_voice_taps_start_one_engine_and_one_wait_thread():
    n, w, _ = _notifier()
    for i in range(20):
        n.speak(str(i))
    assert len(PENDING) == 1
    _init()
    assert [c[1][0] for c in TTS.last.calls if c[0] == "speak"] == ["16", "17", "18", "19"]   # bounded, still one engine


def test_two_deaths_in_a_row_during_voice_start_suspend_automatic_voice(tmp_path):
    marker = tmp_path / "voice.marker"
    first, w, _ = _notifier(crash_marker=marker)
    first.start_voice()
    assert marker.exists()                       # the "process" now dies: the wait thread never finishes
    TTS.last = None
    second, _, _ = _notifier(World(), crash_marker=marker)
    assert second.voice_state is VoiceState.STARTING                 # ONE interrupted start is not a crash loop
    second.start_voice()                                              # ...it dies again
    TTS.last = None
    third, _, _ = _notifier(World(), crash_marker=marker)
    assert third.voice_state is VoiceState.SUSPENDED
    assert third.start_voice() is VoiceState.SUSPENDED and third.speak("x") is False and TTS.last is None
    third.clear_voice_suspension()               # the user taps «Прослухати голос»
    assert third.speak("x") is True
    _init()
    assert third.voice_state is VoiceState.READY and not marker.exists()


def test_closing_the_app_once_while_the_voice_was_starting_does_not_silence_real_alerts(tmp_path):
    marker = tmp_path / "voice.marker"
    first, _, _ = _notifier(crash_marker=marker)
    first.start_voice()                          # the user closed the app before the engine finished starting
    second, _, _ = _notifier(World(), crash_marker=marker)
    assert second.speak("Увага! Червоний рівень небезпеки!") is True       # queued, not refused
    _init()
    assert second.voice_state is VoiceState.READY and not marker.exists()
    assert [c[1][0] for c in TTS.last.calls if c[0] == "speak"] == ["Увага! Червоний рівень небезпеки!"]


@pytest.mark.parametrize("language,status", [(0, 0), (-1, 0), (0, -1)])
def test_a_start_the_app_survives_leaves_no_marker_and_detaches_its_thread(tmp_path, language, status):
    TTS.language_result = language
    marker = tmp_path / "voice.marker"
    n, w, _ = _notifier(crash_marker=marker)
    detached = []
    w.module.detach = lambda: detached.append(True)
    n.start_voice(); _init(status)
    assert not marker.exists() and detached == [True]


def test_the_preview_timer_thread_detaches_from_the_jvm():
    n, w, _ = _notifier()
    detached = []
    w.module.detach = lambda: detached.append(True)
    n.preview_sound("alarm")
    n._timed_stop_preview()
    assert detached == [True] and ("stop", ()) in w.ringtones[0].calls
    n.stop_preview()


def test_a_voice_installed_later_is_picked_up_without_a_restart():
    TTS.language_result = -1
    n, w, _ = _notifier()
    n.start_voice(); _init()
    TTS.language_result = 0
    assert n.speak("x") is True and n.voice_state is VoiceState.READY


# ------------------------------------------------------------------ playback evidence helpers (never raise, never guess)

def test_speaking_and_voice_requested_report_engine_facts_only():
    n, w, _ = _notifier()
    assert n.voice_requested is False and n.speaking() is False
    n.start_voice(); _init()
    assert n.voice_requested is True and n.speaking() is False          # fake engine has no isSpeaking: unknown = False
    TTS.last.isSpeaking = lambda: True
    assert n.speaking() is True
    TTS.last.isSpeaking = lambda: 1 / 0
    assert n.speaking() is False                                        # a failing query is not "speaking"


def test_voice_muted_reads_the_stream_the_speech_uses_and_is_false_when_unknown(monkeypatch):
    n, w, _ = _notifier()
    assert n.voice_muted() is False                                     # no audio service in the fake: unknown
    volumes = {5: 0, 4: 7}
    audio = type("A", (), {"getStreamVolume": lambda s, stream: volumes[stream]})()
    original = Context.getSystemService
    monkeypatch.setattr(Context, "getSystemService", lambda self, name: audio if name == "audio" else original(self, name))
    assert n.voice_muted() is True and n.voice_muted(critical=True) is False


@pytest.mark.parametrize("notification, alarm, expected_usage", [
    (7, 0, 5),    # alarm stream silent, notification audible -> a critical alert falls back so it is HEARD
    (7, 7, 4),    # both audible -> critical keeps the alarm stream
    (0, 0, 4),    # nothing audible anyway -> unchanged
])
def test_critical_speech_falls_back_to_the_audible_stream(monkeypatch, notification, alarm, expected_usage):
    n, w, _ = _notifier()
    n.start_voice(); _init()
    volumes = {5: notification, 4: alarm}
    audio = type("A", (), {"getStreamVolume": lambda s, stream: volumes[stream]})()
    original = Context.getSystemService
    monkeypatch.setattr(Context, "getSystemService", lambda self, name: audio if name == "audio" else original(self, name))
    assert n.speak("Увага!", critical=True) is True
    assert [c[1][0][1] for c in TTS.last.calls if c[0] == "setAudioAttributes"] == [expected_usage]
