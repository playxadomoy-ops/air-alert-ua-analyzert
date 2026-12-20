"""Notification POLICY: what to announce, to whom, how -- and what NOT to announce twice. Pure logic, no Android, no UI.

Why this exists (root causes found in the previous wiring in ``main.py``):

* One real event could produce several announcements: an oblast entering alert fires "alert started" AND (a moment
  later, when its risk score jumps) "threat rose", each with its own vibration and toast.
* Flapping data re-announced: an oblast that goes alert -> clear -> alert across polls, or a risk level that oscillates
  around a threshold, announced every swing.
* After a connection gap the user could not tell that an alert had started while they were away.

Rules implemented here (all unit-tested in ``tests/test_notification_center.py``):

1. Master switch off -> nothing is announced and nothing is remembered.
2. Only the oblasts the caller passes are considered. AlertService has already restricted them to the user's selected
   oblasts; this module never widens that set.
3. ALERT_START for an oblast is not repeated within ``ALERT_COOLDOWN`` (flapping).
4. THREAT_RISE for an oblast is dropped when an alert for it was announced within ``SUPERSEDE_WINDOW`` (same event),
   or when the same-or-lower level was announced within ``THREAT_COOLDOWN``. A genuine escalation (a higher level
   than the last announced one) always passes.
5. One decision per call: several oblasts are ONE notification, ONE sound, ONE vibration, ONE spoken sentence.
6. A spoken sentence is not repeated within ``VOICE_REPEAT``.
7. A decision made during connection recovery says so (" (виявлено після перерви в зв'язку)"), and is still a single
   notification: an alert that began while the phone was offline is announced once when the connection returns, never
   twice.
8. Only ALERT_START may be "critical" (sound in silent mode), and only when the user enabled it AND Android has granted
   the access (``critical_ready``). Nothing here claims delivery; actual delivery is the Android bridge's business.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional

from app.models.alert_models import Region, RiskLevel
from app.services.danger_levels import MISSILE_RED_TEXT, RED_TEXT, YELLOW_TEXT
from app.models.notification_options import DEFAULT_SOUND, DEFAULT_VIBRATION, valid_sound, valid_vibration

ALERT_COOLDOWN = timedelta(seconds=120)
THREAT_COOLDOWN = timedelta(seconds=90)
SUPERSEDE_WINDOW = timedelta(seconds=60)
VOICE_REPEAT = timedelta(seconds=30)

_LEVEL_RANK = {RiskLevel.NONE: 0, RiskLevel.LOW: 1, RiskLevel.MEDIUM: 2, RiskLevel.HIGH: 3, RiskLevel.CRITICAL: 4}

#: Android notification ids: one slot per kind, so a newer one REPLACES the previous instead of stacking duplicates.
NOTIFICATION_ID_ALERT = 7101
NOTIFICATION_ID_THREAT = 7102
NOTIFICATION_ID_CRITICAL = 7001
NOTIFICATION_ID_MISSILE = 7104

VIBRATION_OFF = "off"

TITLE_ALERT = "Повітряна тривога"
TITLE_THREAT = "Загроза"
TITLE_MISSILE = "Червоний рівень: ракетна загроза"
CATCH_UP_SUFFIX = " (виявлено після перерви в зв'язку)"


class EventKind(str, enum.Enum):
    ALERT_START = "alert_start"
    THREAT_RISE = "threat_rise"
    MISSILE_THREAT = "missile_threat"


@dataclass(frozen=True, slots=True)
class NotificationPrefs:
    """The user's notification choices, as the policy needs them (a snapshot; build a new one per event)."""

    enabled: bool = True
    vibration: bool = True
    sound: str = DEFAULT_SOUND
    vibration_pattern: str = DEFAULT_VIBRATION
    voice: bool = False
    #: The user switched "critical alerts in silent mode" on AND Android currently grants it (checked by the caller).
    critical_ready: bool = False

    @staticmethod
    def from_settings(settings: object, critical_ready: bool = False) -> "NotificationPrefs":
        return NotificationPrefs(
            enabled=bool(getattr(settings, "notifications_enabled", True)),
            vibration=bool(getattr(settings, "vibration_enabled", True)),
            sound=valid_sound(getattr(settings, "notification_sound", DEFAULT_SOUND)),
            vibration_pattern=valid_vibration(getattr(settings, "vibration_pattern", DEFAULT_VIBRATION)),
            voice=bool(getattr(settings, "voice_announcements_enabled", False)),
            critical_ready=bool(critical_ready),
        )


@dataclass(frozen=True, slots=True)
class Decision:
    """What to do for one event. ``suppressed`` is set (and every effect is off) when nothing should be announced."""

    kind: EventKind
    regions: tuple[Region, ...] = ()
    title: str = ""
    text: str = ""
    sound: str = DEFAULT_SOUND
    vibration: str = VIBRATION_OFF                   # a pattern key, or VIBRATION_OFF
    voice_text: Optional[str] = None
    critical: bool = False
    catch_up: bool = False
    notification_id: int = NOTIFICATION_ID_ALERT
    suppressed: Optional[str] = None                 # "disabled" | "duplicate" | "empty"

    @property
    def announce(self) -> bool:
        return self.suppressed is None


# ----------------------------------------------------------------------------------------------- Ukrainian phrasing

_SPECIAL_LOCATIVE = {
    "Автономна Республіка Крим": "Автономній Республіці Крим",
    "м. Київ": "місті Київ",
    "м. Севастополь": "місті Севастополь",
}


def locative(region: Region | str) -> str:
    """The region in the locative case, for "в ...": «Київська область» -> «Київській області»."""
    name = region.value if isinstance(region, Region) else str(region)
    if name in _SPECIAL_LOCATIVE:
        return _SPECIAL_LOCATIVE[name]
    words = name.split()
    if len(words) == 2 and words[1] == "область" and words[0].endswith("а"):
        return f"{words[0][:-1]}ій області"
    return name                                      # unknown shape: say it as written rather than mangle it


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " та " + parts[-1]


def _ordered(regions: Iterable[Region]) -> list[Region]:
    return sorted(set(regions), key=lambda r: r.value)


def alert_voice_text(regions: Iterable[Region]) -> str:
    places = _join([locative(r) for r in _ordered(regions)])
    return f"Увага! Повітряна тривога в {places}."


def threat_voice_text(regions: Iterable[Region]) -> str:
    """A rise that stays below the YELLOW level (LOW): named, without telling anyone to take shelter."""
    places = _join([locative(r) for r in _ordered(regions)])
    return f"Увага! Зросла загроза в {places}."


# ----------------------------------------------------------------------------------------------- the policy

@dataclass
class NotificationPolicy:
    """Decides, remembers what it announced, and so can refuse a repeat. One instance per app run."""

    clock: Callable[[], datetime] = datetime.now
    _last_alert: dict[Region, datetime] = field(default_factory=dict)
    _last_threat: dict[Region, tuple[datetime, RiskLevel]] = field(default_factory=dict)
    _last_voice: dict[str, datetime] = field(default_factory=dict)
    _last_missile: dict[Region, datetime] = field(default_factory=dict)

    def decide(
        self,
        kind: EventKind,
        items: Iterable[tuple[Region, Optional[RiskLevel]]],
        prefs: NotificationPrefs,
        *,
        catch_up: bool = False,
    ) -> Decision:
        now = self.clock()
        pairs = list(items)
        if not prefs.enabled:
            return Decision(kind, suppressed="disabled")
        if not pairs:
            return Decision(kind, suppressed="empty")

        kept: list[tuple[Region, Optional[RiskLevel]]] = []
        for region, level in pairs:
            if kind is EventKind.MISSILE_THREAT:
                last = self._last_missile.get(region)
                if last is not None and now - last < ALERT_COOLDOWN:
                    continue
            elif kind is EventKind.ALERT_START:
                last = self._last_alert.get(region)
                if last is not None and now - last < ALERT_COOLDOWN:
                    continue                                              # flapping: announced a moment ago
            else:
                alert_at = self._last_alert.get(region)
                if alert_at is not None and now - alert_at < SUPERSEDE_WINDOW:
                    continue                                              # the alert already told them
                previous = self._last_threat.get(region)
                if previous is not None and now - previous[0] < THREAT_COOLDOWN:
                    if _LEVEL_RANK[level or RiskLevel.NONE] <= _LEVEL_RANK[previous[1]]:
                        continue                                          # same or lower level: no news
            kept.append((region, level))
        if not kept:
            return Decision(kind, suppressed="duplicate")

        for region, level in kept:
            if kind is EventKind.MISSILE_THREAT:
                self._last_missile[region] = now
            elif kind is EventKind.ALERT_START:
                self._last_alert[region] = now
            else:
                self._last_threat[region] = (now, level or RiskLevel.NONE)

        regions = tuple(_ordered(r for r, _ in kept))
        if kind is EventKind.MISSILE_THREAT:
            title, body = TITLE_MISSILE, ", ".join(r.value for r in regions)
            voice, critical, notification_id = MISSILE_RED_TEXT, prefs.critical_ready, NOTIFICATION_ID_MISSILE
        elif kind is EventKind.ALERT_START:
            title, body = TITLE_ALERT, ", ".join(r.value for r in regions)
            voice = RED_TEXT
            critical = prefs.critical_ready
            notification_id = NOTIFICATION_ID_CRITICAL if critical else NOTIFICATION_ID_ALERT
        else:
            levels = {r: lv for r, lv in kept}
            title = TITLE_THREAT
            body = ", ".join(f"{r.value} ({(levels[r] or RiskLevel.NONE).label_uk})" for r in regions)
            yellow = any(_LEVEL_RANK[lv or RiskLevel.NONE] >= _LEVEL_RANK[RiskLevel.MEDIUM] for lv in levels.values())
            voice = YELLOW_TEXT if yellow else threat_voice_text(regions)
            critical = False
            notification_id = NOTIFICATION_ID_THREAT
        if catch_up:
            body += CATCH_UP_SUFFIX

        speak: Optional[str] = None
        if prefs.voice:
            last_spoken = self._last_voice.get(voice)
            if last_spoken is None or now - last_spoken >= VOICE_REPEAT:
                speak = voice
                self._last_voice[voice] = now
        return Decision(
            kind=kind, regions=regions, title=title, text=body, sound=prefs.sound,
            vibration=prefs.vibration_pattern if prefs.vibration else VIBRATION_OFF,
            voice_text=speak, critical=critical, catch_up=catch_up, notification_id=notification_id,
        )

    def release(self, red: Iterable[Region] = (), yellow: Iterable[Region] = ()) -> None:
        """A level was cancelled: its next start is news again, so the repeat guards for it are dropped."""
        for region in red:
            self._last_alert.pop(region, None)
            self._last_missile.pop(region, None)
            self._last_voice.pop(RED_TEXT, None)
            self._last_voice.pop(MISSILE_RED_TEXT, None)
        for region in yellow:
            self._last_threat.pop(region, None)
            self._last_voice.pop(YELLOW_TEXT, None)

    def forget(self) -> None:
        """Drop all memory (e.g. the user re-paired to another server)."""
        self._last_alert.clear()
        self._last_missile.clear()
        self._last_threat.clear()
        self._last_voice.clear()
