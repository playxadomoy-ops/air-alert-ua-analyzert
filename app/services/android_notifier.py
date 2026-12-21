"""Android side of the notification system (pyjnius). **NOT VERIFIED ON A DEVICE** -- see the report; the tests drive it
against a fake jnius, which checks OUR call flow (channels, arguments, failure handling), not Android/Samsung behaviour.

What it does, using only public Android APIs:

* ``post_notification``  -- a system notification on a channel that carries the chosen sound and vibration. The OS plays
  them, so they follow the user's own channel / ringer / Do-Not-Disturb settings. A channel's sound and vibration are
  immutable once created, so every (sound, vibration) pair gets its own VERSIONED channel, created on first use.
  Critical alerts go through ``AndroidCriticalAlerts.post`` (alarm usage, DND bypass) and only if access is granted.
* ``preview_sound`` / ``preview_vibration`` -- so the user can hear / feel a choice in Settings.
* Ukrainian text-to-speech through ``android.speech.tts.TextToSpeech``. The language is CHECKED
  (``isLanguageAvailable``): if the phone has no Ukrainian voice we say so and offer to install one; we never pretend.
* Permission helpers: ask for ``POST_NOTIFICATIONS`` (Android 13+) at runtime, open the system screens for app
  notification settings, voice-data installation and battery optimisation. Nothing is bypassed and nothing is granted
  by the app itself.

What it can NOT do (platform limits, stated rather than hidden): with the app swiped away or frozen by the OS (Samsung
"sleeping apps", Android 16 cached-app freezer) there is no process to poll the server, so no notification can be
produced. That needs a native foreground service or push, which a Flet/Python app cannot declare by itself.
"""
from __future__ import annotations

import enum
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from app.models.notification_options import (
    SOUND_ALARM, SOUND_NONE, SOUND_RINGTONE, VIBRATION_PATTERNS, vibration_pattern, valid_sound,
)
from app.services.critical_alerts import AndroidCriticalAlerts
from app.services.danger_levels import MISSILE_RED_TEXT, RED_TEXT

_IMPORTANCE_HIGH = 4
_USAGE_NOTIFICATION = 5
_USAGE_ALARM = 4
_CONTENT_TYPE_SONIFICATION = 4
_CONTENT_TYPE_SPEECH = 1
_REQUEST_POST_NOTIFICATIONS = 7002
_PERMISSION_POST_NOTIFICATIONS = "android.permission.POST_NOTIFICATIONS"
_ACTION_INSTALL_TTS_DATA = "android.speech.tts.engine.INSTALL_TTS_DATA"
_ACTION_TTS_SETTINGS = "com.android.settings.TTS_SETTINGS"
_ACTION_BATTERY_SETTINGS = "android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS"
_TTS_SUCCESS = 0
_QUEUE_ADD = 1
_TTS_POLL_SECONDS = 0.2
_TTS_TIMEOUT_SECONDS = 10.0
#: The start marker is kept this long after the engine is up, so a delayed native crash is still noticed next launch.
_TTS_GRACE_SECONDS = 5.0
_MAX_UNFINISHED_STARTS = 2
_LANG_MISSING_DATA = -1
_LANG_NOT_SUPPORTED = -2
_QUEUE_FLUSH = 0
_PREVIEW_SECONDS = 4.0
_MAX_PENDING_SPEECH = 4
_STREAM_NOTIFICATION = 5
_STREAM_ALARM = 4
CHANNEL_PREFIX = "air_alerts_v1"
CHANNEL_NAME = "Повітряні тривоги"


class VoiceState(str, enum.Enum):
    UNSUPPORTED = "unsupported"          # not Android / no TextToSpeech
    STARTING = "starting"                # engine is initialising (asynchronous in Android)
    READY = "ready"                      # a Ukrainian voice is available
    NEEDS_VOICE_DATA = "needs_voice_data"  # engine present, Ukrainian voice data missing / not supported
    ERROR = "error"
    SUSPENDED = "suspended"              # the app died during the last voice start: no automatic retry


def channel_id(sound: str, vibration: str) -> str:
    """The channel for one (sound, vibration) pair; ``vibration`` is a pattern key or ``"off"``."""
    return f"{CHANNEL_PREFIX}_{valid_sound(sound)}_{vibration if vibration in VIBRATION_PATTERNS else 'off'}"


class AndroidNotifier(AndroidCriticalAlerts):
    """Everything Android-specific beyond the critical channel. Every public method is exception-safe."""

    def __init__(self, jnius_module: Any = None, log: Callable[[str], None] = lambda _m: None,
                 on_voice_state: Optional[Callable[[VoiceState], None]] = None,
                 crash_marker: Optional[Path] = None,
                 spawn: Optional[Callable[[Callable[[], None]], None]] = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(jnius_module, log)
        self._on_voice_state = on_voice_state
        self._voice_state = VoiceState.UNSUPPORTED if self._jnius is None else VoiceState.STARTING
        self._tts: Any = None
        self._tts_started = False
        self._sleep = sleep
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, name="tts-init", daemon=True).start())
        self._marker = Path(crash_marker) if crash_marker else None
        #: How many launches in a row never finished starting the engine. ONE is normal (the app was closed or killed
        #: while the engine was still starting) and the voice is simply tried again; TWO in a row look like a native
        #: crash loop and suspend automatic voice until the user taps «Прослухати голос».
        self._unfinished_starts = self._read_marker() if self._jnius is not None else 0
        if self._unfinished_starts >= _MAX_UNFINISHED_STARTS:
            self._voice_state = VoiceState.SUSPENDED
        self._pending_speech: list[tuple[str, bool]] = []
        #: The last sentence handed to a ready engine was refused.
        self.speech_failed = False
        self._ringtone: Any = None
        self._stop_timer: Optional[threading.Timer] = None
        self._lock = threading.RLock()

    @property
    def available(self) -> bool:
        return self._jnius is not None

    # ------------------------------------------------------------------------------------------ notifications

    def _sdk(self) -> int:
        return int(self._jnius.autoclass("android.os.Build$VERSION").SDK_INT)

    def _sound_uri(self, sound: str) -> Any:
        RingtoneManager = self._jnius.autoclass("android.media.RingtoneManager")
        kind = {SOUND_ALARM: RingtoneManager.TYPE_ALARM, SOUND_RINGTONE: RingtoneManager.TYPE_RINGTONE}.get(
            valid_sound(sound), RingtoneManager.TYPE_NOTIFICATION)
        return RingtoneManager.getDefaultUri(kind)

    def _ensure_alert_channel(self, manager: Any, sound: str, vibration: str) -> str:
        cid = channel_id(sound, vibration)
        if cid in self._channels_ready:
            return cid
        if self._sdk() >= 26:
            autoclass = self._jnius.autoclass
            channel = autoclass("android.app.NotificationChannel")(cid, CHANNEL_NAME, _IMPORTANCE_HIGH)
            channel.setDescription("Повітряні тривоги та зростання загрози в обраних областях.")
            if vibration in VIBRATION_PATTERNS:
                channel.enableVibration(True)
                channel.setVibrationPattern([int(x) for x in vibration_pattern(vibration)])
            else:
                channel.enableVibration(False)
            if valid_sound(sound) == SOUND_NONE:
                channel.setSound(None, None)
            else:
                attrs = autoclass("android.media.AudioAttributes$Builder")()
                attrs.setUsage(_USAGE_NOTIFICATION).setContentType(_CONTENT_TYPE_SONIFICATION)
                channel.setSound(self._sound_uri(sound), attrs.build())
            manager.createNotificationChannel(channel)
        self._channels_ready.add(cid)
        return cid

    def post_notification(self, title: str, text: str, *, sound: str, vibration: str, critical: bool = False,
                          notification_id: int = 7101) -> bool:
        """Post the alert as a system notification. ``False`` (never an exception) when it could not be posted, so the
        caller can fall back to the in-app path. Re-checks the permission on every call: it can be revoked any time."""
        if self._jnius is None:
            return False
        try:
            context = self._context()
            manager = self._manager(context)
            if not manager.areNotificationsEnabled():
                self._log("Сповіщення: Android блокує сповіщення застосунку (дозвіл не надано або вимкнено).")
                return False                                # blocked in system settings / POST_NOTIFICATIONS not granted
            if critical:
                return self.post(title, text, notification_id, vibration=vibration)
            cid = self._ensure_alert_channel(manager, sound, vibration)
            autoclass = self._jnius.autoclass
            Builder = autoclass("android.app.Notification$Builder")
            sdk = self._sdk()
            builder = Builder(context, cid) if sdk >= 26 else Builder(context)
            builder.setSmallIcon(context.getApplicationInfo().icon)
            builder.setContentTitle(title)
            builder.setContentText(text)
            builder.setCategory("alarm")
            builder.setAutoCancel(True)
            if sdk < 26:                                     # before channels the notification itself carries them
                builder.setPriority(1)
                if valid_sound(sound) != SOUND_NONE:
                    builder.setSound(self._sound_uri(sound))
                if vibration in VIBRATION_PATTERNS:
                    builder.setVibrate([int(x) for x in vibration_pattern(vibration)])
            intent = self._content_intent(context)
            if intent is not None:
                builder.setContentIntent(intent)
            manager.notify(int(notification_id), builder.build())
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Сповіщення: не вдалося показати: {type(exc).__name__}")
            return False

    # ------------------------------------------------------------------------------------------ permissions

    def notifications_allowed(self) -> bool:
        if self._jnius is None:
            return False
        try:
            return bool(self._manager(self._context()).areNotificationsEnabled())
        except Exception:  # noqa: BLE001
            return False

    def request_notification_permission(self) -> bool:
        """Ask for POST_NOTIFICATIONS (Android 13+). True if the system dialog was requested. Android shows it at most
        a couple of times; afterwards the user has to use the system notification settings (``open_notification_settings``)."""
        if self._jnius is None:
            return False
        try:
            if self._sdk() < 33:
                return False                                  # granted at install on older versions
            context = self._context()
            if self.notifications_allowed():
                return False
            context.requestPermissions([_PERMISSION_POST_NOTIFICATIONS], _REQUEST_POST_NOTIFICATIONS)
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Сповіщення: не вдалося запитати дозвіл: {type(exc).__name__}")
            return False

    def package_version(self) -> Optional[Any]:
        """The installed APK's version name and version code, straight from Android (``None`` if unavailable)."""
        if self._jnius is None:
            return None
        try:
            from app.services.app_version import from_package_info

            context = self._context()
            info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0)
            code = info.getLongVersionCode() if self._sdk() >= 28 else info.versionCode
            return from_package_info(info.versionName, int(code))
        except Exception as exc:  # noqa: BLE001
            self._log(f"Версія застосунку: не вдалося прочитати: {type(exc).__name__}")
            return None

    def is_ignoring_battery_optimizations(self) -> Optional[bool]:
        """True/False, or None when it cannot be determined (not Android / error)."""
        if self._jnius is None:
            return None
        try:
            context = self._context()
            power = context.getSystemService(self._jnius.autoclass("android.content.Context").POWER_SERVICE)
            return bool(power.isIgnoringBatteryOptimizations(context.getPackageName()))
        except Exception:  # noqa: BLE001
            return None

    def open_battery_settings(self) -> bool:
        return self._open(_ACTION_BATTERY_SETTINGS)

    def open_voice_install(self) -> bool:
        return self._open(_ACTION_INSTALL_TTS_DATA) or self._open(_ACTION_TTS_SETTINGS)

    # ------------------------------------------------------------------------------------------ previews

    def stop_preview(self) -> None:
        with self._lock:
            if self._stop_timer is not None:
                self._stop_timer.cancel()
                self._stop_timer = None
            ringtone, self._ringtone = self._ringtone, None
        if ringtone is not None:
            try:
                ringtone.stop()
            except Exception:  # noqa: BLE001
                pass

    def _detach_thread(self) -> None:
        """Android aborts the process if a thread that called into Java exits while still attached to the JVM.
        Call this as the last thing on every short-lived thread of ours (never on a pool or UI thread)."""
        try:
            detach = getattr(self._jnius, "detach", None)
            if detach is not None:
                detach()
        except Exception:  # noqa: BLE001
            pass

    def _timed_stop_preview(self) -> None:
        try:
            self.stop_preview()
        finally:
            self._detach_thread()

    def preview_sound(self, sound: str) -> bool:
        """Play the chosen sound once (stopped after a few seconds). ``False`` for "no sound" or on failure."""
        if self._jnius is None or valid_sound(sound) == SOUND_NONE:
            return False
        try:
            self.stop_preview()
            context = self._context()
            ringtone = self._jnius.autoclass("android.media.RingtoneManager").getRingtone(context, self._sound_uri(sound))
            if ringtone is None:
                return False
            if self._sdk() >= 28:
                attrs = self._jnius.autoclass("android.media.AudioAttributes$Builder")()
                attrs.setUsage(_USAGE_ALARM if valid_sound(sound) == SOUND_ALARM else _USAGE_NOTIFICATION)
                attrs.setContentType(_CONTENT_TYPE_SONIFICATION)
                ringtone.setAudioAttributes(attrs.build())
            ringtone.play()
            with self._lock:
                self._ringtone = ringtone
                self._stop_timer = threading.Timer(_PREVIEW_SECONDS, self._timed_stop_preview)
                self._stop_timer.daemon = True
                self._stop_timer.start()
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Звук: не вдалося відтворити: {type(exc).__name__}")
            return False

    def _vibrator(self, context: Any) -> Any:
        if self._sdk() >= 31:
            manager = context.getSystemService("vibrator_manager")
            return manager.getDefaultVibrator()
        return context.getSystemService("vibrator")

    def preview_vibration(self, pattern_key: str) -> bool:
        """Vibrate with the chosen pattern. ``False`` when the phone has no vibrator or on failure."""
        if self._jnius is None or pattern_key not in VIBRATION_PATTERNS:
            return False
        try:
            vibrator = self._vibrator(self._context())
            if vibrator is None or not vibrator.hasVibrator():
                return False
            pattern = [int(x) for x in vibration_pattern(pattern_key)]
            if self._sdk() >= 26:
                Effect = self._jnius.autoclass("android.os.VibrationEffect")
                vibrator.vibrate(Effect.createWaveform(pattern, -1))
            else:
                vibrator.vibrate(pattern, -1)
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Вібрація: не вдалося: {type(exc).__name__}")
            return False

    # ------------------------------------------------------------------------------------------ Ukrainian voice

    @property
    def voice_state(self) -> VoiceState:
        return self._voice_state

    def _set_voice_state(self, state: VoiceState) -> None:
        self._voice_state = state
        if self._on_voice_state is not None:
            try:
                self._on_voice_state(state)
            except Exception:  # noqa: BLE001
                pass

    # No Python implementation of a Java interface here, on purpose. TextToSpeech accepts a null OnInitListener, and
    # until the engine is bound every call returns ERROR, so readiness is polled instead of delivered by a Java->Python
    # callback (a pyjnius proxy, which this app's packaging does not support reliably).

    def _read_marker(self) -> int:
        """Unfinished starts recorded by earlier launches (0 = none; an old-format marker counts as one)."""
        try:
            if self._marker is None or not self._marker.exists():
                return 0
            text = self._marker.read_text(encoding="utf-8").strip()
            return int(text) if text.isdigit() else 1
        except OSError:
            return 0

    def _set_marker(self, present: bool) -> None:
        if self._marker is None:
            return
        try:
            if present:
                self._marker.parent.mkdir(parents=True, exist_ok=True)
                self._marker.write_text(str(self._unfinished_starts + 1), encoding="utf-8")
            else:
                self._marker.unlink(missing_ok=True)
                self._unfinished_starts = 0
        except OSError as exc:
            self._log(f"Голос: не вдалося оновити позначку запуску: {type(exc).__name__}")

    def clear_voice_suspension(self) -> None:
        """The user explicitly asked to try the voice again."""
        if self._voice_state is VoiceState.SUSPENDED:
            self._set_marker(False)
            self._voice_state = VoiceState.STARTING

    def start_voice(self) -> VoiceState:
        """Start the text-to-speech engine (asynchronous: the result arrives via ``on_voice_state``)."""
        if self._jnius is None:
            return VoiceState.UNSUPPORTED
        with self._lock:
            if self._tts_started or self._voice_state is VoiceState.SUSPENDED:
                return self._voice_state
            self._tts_started = True
        try:
            self._set_voice_state(VoiceState.STARTING)
            self._set_marker(True)                          # written BEFORE the first native call
            self._tts = self._jnius.autoclass("android.speech.tts.TextToSpeech")(self._context(), None)
            self._spawn(self._await_tts)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Голос: не вдалося запустити синтезатор: {type(exc).__name__}")
            self._fail_voice()
        return self._voice_state

    def _fail_voice(self) -> None:
        with self._lock:
            self._pending_speech = []
            self._tts_started = False                       # the NEXT announcement starts a fresh attempt
            failed, self._tts = self._tts, None
        if failed is not None:
            try:
                failed.shutdown()
            except Exception:  # noqa: BLE001
                pass
        self._set_marker(False)
        self._set_voice_state(VoiceState.ERROR)

    def _await_tts(self) -> None:
        """Runs on its own short-lived thread: wait for the engine, check Ukrainian, speak what was queued."""
        try:
            tts = self._tts
            for _ in range(int(_TTS_TIMEOUT_SECONDS / _TTS_POLL_SECONDS)):
                if int(tts.playSilentUtterance(1, _QUEUE_ADD, "air-alert-probe")) == _TTS_SUCCESS:
                    break
                self._sleep(_TTS_POLL_SECONDS)
            else:
                self._log("Голос: синтезатор не відповів вчасно.")
                self._fail_voice()
                return
            Locale = self._jnius.autoclass("java.util.Locale")
            if int(tts.setLanguage(Locale("uk", "UA"))) in (_LANG_MISSING_DATA, _LANG_NOT_SUPPORTED):
                with self._lock:
                    self._pending_speech = []
                self._log("Голос: на телефоні немає українського голосу, озвучення неможливе.")
                self._set_voice_state(VoiceState.NEEDS_VOICE_DATA)
            else:
                with self._lock:
                    self._set_voice_state(VoiceState.READY)
                    pending, self._pending_speech = self._pending_speech, []
                for item in pending:
                    self.speak(*item)
            self._sleep(_TTS_GRACE_SECONDS)
            self._set_marker(False)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Голос: помилка ініціалізації: {type(exc).__name__}")
            self._fail_voice()
        finally:
            tts = None                                      # drop the Java reference before detaching
            self._detach_thread()

    def _recheck_language(self) -> None:
        try:
            Locale = self._jnius.autoclass("java.util.Locale")
            if int(self._tts.setLanguage(Locale("uk", "UA"))) not in (_LANG_MISSING_DATA, _LANG_NOT_SUPPORTED):
                self._set_voice_state(VoiceState.READY)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Голос: не вдалося перевірити мову: {type(exc).__name__}")

    def speak(self, text: str, critical: bool = False) -> bool:
        """Speak ``text`` in Ukrainian. True if speech was started (or is queued until the engine is ready)."""
        if self._jnius is None or not text:
            return False
        self.speech_failed = False
        # The Settings test speaks on the NOTIFICATION stream; a critical alert asks for the ALARM stream. If that
        # stream is at volume 0 while the notification stream is audible, the alert would be silent although the test
        # is not -- so fall back to the stream the user can hear (never the other way round).
        if critical and self.voice_muted(True) and not self.voice_muted(False):
            self._log("Голос: потік будильника без звуку, озвучую через потік сповіщень")
            critical = False
        # Only a RED announcement interrupts. Everything else (cancellations above all) waits its turn instead of
        # being cut off or cutting off a RED one. A TEST starts with "Тест", so it never interrupts.
        urgent = text.startswith(RED_TEXT) or text.startswith(MISSILE_RED_TEXT)
        if self._voice_state is VoiceState.NEEDS_VOICE_DATA and self._tts is not None:
            self._recheck_language()
        state = self.start_voice()
        with self._lock:                                      # the init thread may finish at this very moment
            state = self._voice_state
            if state is VoiceState.STARTING:
                if urgent:
                    self._pending_speech = []                 # RED replaces whatever was still waiting
                if (text, critical) not in self._pending_speech:
                    self._pending_speech = (self._pending_speech + [(text, critical)])[-_MAX_PENDING_SPEECH:]
                return True
        if state is not VoiceState.READY or self._tts is None:
            return False
        try:
            if self._sdk() >= 21:
                attrs = self._jnius.autoclass("android.media.AudioAttributes$Builder")()
                # Ordinary speech follows the ringer like any notification; only an alert the user explicitly made
                # critical (and Android granted) uses the alarm stream.
                attrs.setUsage(_USAGE_ALARM if critical else _USAGE_NOTIFICATION).setContentType(_CONTENT_TYPE_SPEECH)
                self._tts.setAudioAttributes(attrs.build())
            # speak() takes a CharSequence; pyjnius only matches a Python str to java.lang.String,
            # so the str has to be wrapped or no overload is found and nothing is ever spoken.
            java_text = self._jnius.autoclass("java.lang.String")(text)
            ok = int(self._tts.speak(java_text, _QUEUE_FLUSH if urgent else _QUEUE_ADD, None, "air-alert")) == 0
        except Exception as exc:  # noqa: BLE001
            self._log(f"Голос: не вдалося озвучити: {type(exc).__name__}: {exc}")
            ok = False
        self.speech_failed = not ok
        return ok

    @property
    def voice_requested(self) -> bool:
        """The engine has been asked to start at least once (before that STARTING just means "never checked")."""
        return self._tts_started

    def speaking(self) -> bool:
        """Whether the synthesizer says it is speaking right now (``False`` when unknown)."""
        try:
            return self._tts is not None and bool(self._tts.isSpeaking())
        except Exception:  # noqa: BLE001
            return False

    def voice_muted(self, critical: bool = False) -> bool:
        """The stream speech plays on is at volume 0 (silent / vibrate mode does this too). ``False`` if unknown."""
        try:
            audio = self._context().getSystemService("audio")
            return int(audio.getStreamVolume(_STREAM_ALARM if critical else _STREAM_NOTIFICATION)) == 0
        except Exception:  # noqa: BLE001
            return False
