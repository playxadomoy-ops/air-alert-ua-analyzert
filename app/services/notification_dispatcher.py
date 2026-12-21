"""Turns a policy :class:`Decision` into effects, with fallbacks, and never lets a notification failure escape.

The effects are injected (``Effects``) so this is fully testable without Android or Flet:

* ``system_notify`` -- post an Android system notification on a channel carrying the chosen sound and vibration. This
  is the primary path: the OS plays the sound/vibration, so it works with the app in the background (while the
  process is alive) and honours the user's channel/silent/Do-Not-Disturb settings. ``None`` off Android.
* ``toast`` / ``haptic`` -- the in-app fallback (snackbar + device haptic tick), used only when the system
  notification could not be posted (not Android, notifications blocked, bridge failure). So an event is shown ONCE,
  by whichever path actually worked, never by both.
* ``speak`` -- Ukrainian text-to-speech, only when the user enabled voice announcements.

Connection recovery: ``note_connection`` tracks the link; events detected right after an outage longer than
``MIN_GAP`` are flagged ``catch_up`` so the text says the alert was found after a gap. They are still one
notification, subject to the same dedup as any other event.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Callable, Optional

from app.models.alert_models import Region, RiskLevel
from app.services.notification_center import (
    Decision, EventKind, NotificationPolicy, NotificationPrefs, VIBRATION_OFF,
)
from app.models.notification_options import SOUND_NONE
from app.services import voice_feedback as vf
from app.services.danger_levels import RED_TEXT, YELLOW_TEXT, Cancellation, LevelTracker, orange_text

#: An outage shorter than this is a blip, not a gap worth mentioning.
MIN_GAP = timedelta(seconds=30)
#: How long after the link returns the first events still count as "found after the gap".
RECOVERY_WINDOW = timedelta(seconds=45)

NOTIFICATION_ID_CLEAR = 7103
NOTIFICATION_ID_TEST = 7199
#: Orange warnings: one slot per threat in 7300-8299, so two threats never replace each other's notification.
NOTIFICATION_ID_ORANGE_BASE = 7300
DEFAULT_VOICE_TEST_TEXT = ("Увага! Це перевірка голосового сповіщення Air Alert Analyzer. Якщо ви чуєте це "
                           "повідомлення, голосова система працює.")
_TEST_PREFIX = "Тест. Це не справжня тривога. "
#: scenario -> (title, level tracker states before / after) for the cancellation tests
_CLEAR_SCENARIOS = {"clear_all": (False, False), "clear_red": (False, True)}   # (red after, yellow after)


@dataclass
class Effects:
    toast: Callable[[str], None]
    haptic: Callable[[], None]
    system_notify: Optional[Callable[..., bool]] = None      # (title, text, *, sound, vibration, critical, notification_id)
    speak: Optional[Callable[[str, bool], bool]] = None      # (text, critical) -> started
    preview_sound: Optional[Callable[[str], bool]] = None    # (sound key) -> played
    preview_vibration: Optional[Callable[[str], bool]] = None  # (pattern key) -> vibrated


class NotificationDispatcher:
    def __init__(
        self,
        policy: NotificationPolicy,
        get_settings: Callable[[], object],
        effects: Effects,
        critical_ready: Callable[[], bool] = lambda: False,
        clock: Callable[[], datetime] = datetime.now,
        log: Callable[[str], None] = lambda _m: None,
    ) -> None:
        self._policy = policy
        self._get_settings = get_settings
        self._fx = effects
        self._critical_ready = critical_ready
        self._clock = clock
        self._log = log
        self._connected: Optional[bool] = None
        self._offline_since: Optional[datetime] = None
        self._recovery_until: Optional[datetime] = None
        self.history: list[Decision] = []                    # what was announced / suppressed (for tests and the log)
        #: Real danger levels (never fed by tests).
        self.levels = LevelTracker()

    # -- connection recovery ----------------------------------------------------------------------------------
    def note_connection(self, connected: bool) -> None:
        now = self._clock()
        if connected is self._connected:
            return
        if not connected:
            self._offline_since = now
        elif self._offline_since is not None and now - self._offline_since >= MIN_GAP:
            self._recovery_until = now + RECOVERY_WINDOW
        if connected:
            self._offline_since = None
        self._connected = connected

    def _in_recovery(self) -> bool:
        return self._recovery_until is not None and self._clock() < self._recovery_until

    # -- events -----------------------------------------------------------------------------------------------
    def _prefs(self, *, for_alert: bool) -> NotificationPrefs:
        ready = False
        if for_alert:
            try:
                ready = bool(getattr(self._get_settings(), "critical_alerts_silent_mode", False)) \
                    and bool(self._critical_ready())
            except Exception as exc:  # noqa: BLE001
                self._log(f"Критичні тривоги: не вдалося перевірити готовність: {exc}")
        return NotificationPrefs.from_settings(self._get_settings(), critical_ready=ready)

    def alert_started(self, regions: list[Region]) -> Decision:
        decision = self._policy.decide(
            EventKind.ALERT_START, [(r, None) for r in regions], self._prefs(for_alert=True),
            catch_up=self._in_recovery())
        return self._apply(decision)

    def missile_started(self, regions: list[Region]) -> Decision:
        """A watched oblast just gained an explicit missile-threat RED (never nationwide, never from a Shahed)."""
        decision = self._policy.decide(
            EventKind.MISSILE_THREAT, [(r, None) for r in regions], self._prefs(for_alert=True),
            catch_up=self._in_recovery())
        return self._apply(decision)

    def observe_service(self, service, orange_active: bool, watched) -> Optional[Cancellation]:
        """Read the complete current state from the real ``AlertService`` and announce any cancellation."""
        red, yellow, clear = service.danger_levels()
        return self.levels_changed(red, yellow, orange_active, clear, watched)

    def levels_changed(self, red, yellow, orange: bool, confirmed_clear, watched) -> Optional[Cancellation]:
        """The complete current state after an update. Announces a full or partial cancellation, once."""
        cancel = self.levels.observe(red, yellow, orange, confirmed_clear, watched)
        if cancel is None:
            return None
        self._policy.release(cancel.red_ended, cancel.yellow_ended)
        prefs = self._prefs(for_alert=False)
        if not prefs.enabled:
            return cancel
        self._apply(Decision(
            EventKind.ALERT_START, title=cancel.title, text=cancel.voice_text.removeprefix("Увага! "),
            sound=prefs.sound, vibration=prefs.vibration_pattern if prefs.vibration else VIBRATION_OFF,
            voice_text=cancel.voice_text if prefs.voice else None, notification_id=NOTIFICATION_ID_CLEAR))
        return cancel

    def threat_raised(self, raised: list[tuple[Region, RiskLevel]]) -> Decision:
        decision = self._policy.decide(
            EventKind.THREAT_RISE, list(raised), self._prefs(for_alert=False), catch_up=self._in_recovery())
        # Not spoken over an active RED, and YELLOW is not repeated where it was already active.
        if decision.voice_text == YELLOW_TEXT and \
                set(decision.regions) <= (self.levels.red | self.levels.yellow):
            decision = replace(decision, voice_text=None)
        return self._apply(decision)

    def test_alert(self, regions: list[Region], scenario: str = "red", *, message: str = "",
                   destination: str = "", direction: str = "") -> tuple[str, str, str]:
        """Server-initiated TEST. Uses the same wording / policy as real alerts with THROWAWAY state, so it can never
        suppress or cancel a real one. Returns ``(notification outcome, voice status, spoken text)``; the outcome is
        "system", "in_app", "disabled", "failed" or (voice-only test) "received"."""
        prefs = self._prefs(for_alert=False)
        if scenario == "voice":
            text = f"{_TEST_PREFIX}{message.strip() or DEFAULT_VOICE_TEST_TEXT}"
            return ("received",) + self._test_voice(prefs, text)
        decision = NotificationPolicy().decide(EventKind.ALERT_START, [(r, None) for r in regions], prefs)
        if not decision.announce:
            return ("disabled" if decision.suppressed == "disabled" else "failed"), vf.DISABLED, ""
        title, voice = decision.title, RED_TEXT
        if scenario == "yellow":
            title, voice = "Жовтий рівень небезпеки", YELLOW_TEXT
        elif scenario == "orange":
            title, voice = "Помаранчевий рівень небезпеки", orange_text(destination, direction)
        elif scenario in _CLEAR_SCENARIOS:
            red_after, yellow_after = _CLEAR_SCENARIOS[scenario]
            tracker, here = LevelTracker(), set(regions)
            tracker.observe(here, here, False, (), here)
            cancel = tracker.observe(here if red_after else (), here if yellow_after else (), False, here, here)
            title, voice = cancel.title, cancel.voice_text
        body = f"Це перевірка, не справжня тривога. {decision.text}"
        if message.strip():
            body += f". {message.strip()}"
        title = f"ТЕСТ: {title}"
        outcome = "failed"
        try:
            if self._fx.system_notify is not None and self._fx.system_notify(
                    title, body, sound=decision.sound, vibration=decision.vibration,
                    critical=False, notification_id=NOTIFICATION_ID_TEST):
                outcome = "system"
        except Exception as exc:  # noqa: BLE001
            self._log(f"Тестове сповіщення не вдалося: {type(exc).__name__}: {exc}")
        if outcome != "system":
            try:
                self._fx.toast(f"{title}: {body}")
                outcome = "in_app"
            except Exception as exc:  # noqa: BLE001
                self._log(f"Тестове сповіщення не вдалося: {type(exc).__name__}: {exc}")
        spoken = f"{_TEST_PREFIX}{voice}"
        if scenario in _CLEAR_SCENARIOS and self.levels.active:
            return outcome, vf.REAL_ALERT, ""          # never say "cancelled" aloud while a real danger is active
        return (outcome,) + self._test_voice(prefs, spoken)

    def _test_voice(self, prefs: NotificationPrefs, text: str) -> tuple[str, str]:
        if not (prefs.enabled and prefs.voice):
            return vf.DISABLED, ""
        if self._fx.speak is None:
            return vf.UNSUPPORTED, ""
        return (vf.PENDING if self._speak(text) else vf.FAILED), text

    def _apply(self, decision: Decision) -> Decision:
        self.history.append(decision)
        if not decision.announce:
            self._log(f"Сповіщення не показано ({decision.suppressed}).")
            return decision
        posted = False
        if self._fx.system_notify is not None:
            try:
                posted = bool(self._fx.system_notify(
                    decision.title, decision.text, sound=decision.sound, vibration=decision.vibration,
                    critical=decision.critical, notification_id=decision.notification_id))
            except Exception as exc:  # noqa: BLE001 - a notification hiccup must never break polling
                self._log(f"Системне сповіщення не вдалося: {type(exc).__name__}: {exc}")
        if not posted:                                       # fallback: in-app, once
            try:
                self._fx.toast(f"{decision.title}: {decision.text}")
                if decision.vibration != VIBRATION_OFF:
                    self._fx.haptic()
            except Exception as exc:  # noqa: BLE001
                self._log(f"Не вдалося показати сповіщення: {type(exc).__name__}: {exc}")
        if decision.voice_text:
            self._speak(decision.voice_text, decision.critical)
        self._log(f"Сповіщення: {decision.title}: {decision.text}")
        return decision

    # -- voice / previews (also used by Settings and the Orange coordinator) -----------------------------------------
    def _speak(self, text: str, critical: bool = False) -> bool:
        if self._fx.speak is None:
            self._log("Голосове оголошення недоступне на цьому пристрої.")
            return False
        try:
            return bool(self._fx.speak(text, critical))
        except Exception as exc:  # noqa: BLE001
            self._log(f"Голосове оголошення не вдалося: {type(exc).__name__}: {exc}")
            return False

    def speak(self, text: str) -> bool:
        """Speak ``text`` now if the user enabled voice announcements (Orange early warnings use this)."""
        settings = self._get_settings()
        if not (getattr(settings, "notifications_enabled", True)
                and getattr(settings, "voice_announcements_enabled", False)):
            return False
        return self._speak(text)

    def orange_notify(self, threat_id: str, text: str, detail: str, with_sound: bool) -> bool:
        """Post an Orange early warning as a system notification with the user's sound and vibration.

        ``False`` if it could not be posted (the caller then uses the in-app path). Never critical: it cannot break
        through silent mode, and its id range never replaces a red or yellow notification.
        """
        if self._fx.system_notify is None:
            return False
        try:
            prefs = self._prefs(for_alert=False)
            sound = prefs.sound if with_sound else SOUND_NONE
            vibration = prefs.vibration_pattern if with_sound and prefs.vibration else VIBRATION_OFF
            return bool(self._fx.system_notify(
                "Помаранчевий рівень небезпеки", f"{text} {detail}", sound=sound, vibration=vibration,
                critical=False, notification_id=NOTIFICATION_ID_ORANGE_BASE + zlib.crc32(threat_id.encode()) % 1000))
        except Exception as exc:  # noqa: BLE001
            self._log(f"Системне сповіщення не вдалося: {type(exc).__name__}: {exc}")
            return False

    def preview_sound(self, key: str) -> bool:
        if self._fx.preview_sound is None:
            return False
        try:
            return bool(self._fx.preview_sound(key))
        except Exception as exc:  # noqa: BLE001
            self._log(f"Не вдалося відтворити звук: {type(exc).__name__}: {exc}")
            return False

    def preview_vibration(self, key: str) -> bool:
        try:
            if self._fx.preview_vibration is not None and self._fx.preview_vibration(key):
                return True
            self._fx.haptic()                                # no vibrator API: the device's haptic tick
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Не вдалося увімкнути вібрацію: {type(exc).__name__}: {exc}")
            return False

    def preview_voice(self) -> bool:
        return self._speak("Увага! Це перевірка голосового сповіщення Air Alert Analyzer. "
                           "Якщо ви чуєте це повідомлення, голосова система працює.")
