"""Glue between the Orange engine and the app: evaluate, show, deliver.

Kept free of Flet so it can be tested: everything it touches arrives as a callback. It reads the current threats and
preferences, asks :class:`~app.services.orange_warning.OrangeEngine` what applies, updates the Home banner and the
map's district states, and delivers new notices through the channels the user allows.

Independence from official alerts: this class is never called from the red-alert path and never reads or writes the
official-alert settings. The ONLY global setting it honours is the notification bell (through the ``is_muted`` callback):
muted means "do not interrupt me", and it silences Orange delivery (not the banner or the map). Red alerts keep their
own, unchanged handling.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Iterable, Optional

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement
from app.models.orange_prefs import OrangePrefs
from app.services.orange_warning import OrangeEngine, OrangeNotice, OrangeResult, channels_for


class OrangeCoordinator:
    """Runs the Orange evaluation and applies its result to the UI and the delivery channels."""

    def __init__(
        self,
        *,
        get_prefs: Callable[[], OrangePrefs],
        get_primary_oblast: Callable[[], Optional[Region]],
        get_movements: Callable[[], Iterable[ThreatMovement]],
        is_muted: Callable[[], bool],
        show_push: Callable[[str], None],
        play_sound: Callable[[], None],
        speak: Optional[Callable[[str], None]] = None,
        set_banner: Callable[[str], None] = lambda text: None,
        set_district_states: Callable[[dict], None] = lambda states: None,
        engine: Optional[OrangeEngine] = None,
        clock: Callable[[], datetime] = datetime.now,
        min_interval_s: float = 15.0,
        log: Callable[[str], None] = lambda message: None,
        get_watched_oblasts: Callable[[], Iterable[Region]] = lambda: (),
        system_notify: Optional[Callable[[str, str, str, bool], bool]] = None,
    ) -> None:
        self._get_prefs = get_prefs
        self._get_watched_oblasts = get_watched_oblasts
        self._system_notify = system_notify
        self._get_primary_oblast = get_primary_oblast
        self._get_movements = get_movements
        self._is_muted = is_muted
        self._show_push = show_push
        self._play_sound = play_sound
        self._speak = speak
        self._set_banner = set_banner
        self._set_district_states = set_district_states
        self.engine = engine or OrangeEngine()
        self._clock = clock
        self._min_interval_s = min_interval_s
        self._log = log
        self._last_run: Optional[datetime] = None
        self.last_result = OrangeResult()

    def refresh(self) -> OrangeResult:
        """Evaluate now (new movement data, changed preferences). Never raises: a failure only logs."""
        try:
            return self._refresh()
        except Exception as exc:  # noqa: BLE001 - an early warning must never break the app or the red-alert path
            self._log(f"Помаранчеві попередження: помилка оцінки: {exc}")
            return self.last_result

    def refresh_if_due(self) -> Optional[OrangeResult]:
        """Periodic tick: re-evaluate only if ``min_interval_s`` passed (positions go stale with time alone)."""
        now = self._clock()
        if self._last_run is not None and (now - self._last_run).total_seconds() < self._min_interval_s:
            return None
        return self.refresh()

    def _refresh(self) -> OrangeResult:
        now = self._clock()
        self._last_run = now
        prefs = self._get_prefs()
        # What was announced is remembered per place, so changing the selection warns about newly added places only.
        result = self.engine.evaluate(self._get_movements(), prefs, self._get_primary_oblast(), now,
                                      watched=self._get_watched_oblasts())
        self.last_result = result
        self._set_district_states({(u.region, u.name): s.level for u, s in result.district_states.items()})
        self._set_banner(result.banner_text if prefs.enabled and prefs.push else "")
        if prefs.enabled and result.notices and not self._is_muted():
            for notice in result.notices:
                self._deliver(notice, prefs)
        return result

    def _deliver(self, notice: OrangeNotice, prefs: OrangePrefs) -> None:
        channels = channels_for(prefs)
        self._log(f"Помаранчеве попередження ({notice.kind.value}): {notice.text_uk}")
        posted = False
        if channels.push and self._system_notify is not None:
            posted = self._system_notify(notice.threat_id, notice.text_uk, notice.detail_uk, channels.sound)
        if channels.push and not posted:
            self._show_push(f"{notice.text_uk}\n{notice.detail_uk}")
        if channels.sound and not posted:      # a posted system notification carries its own sound / vibration
            self._play_sound()
        if channels.voice and self._speak is not None:
            self._speak(notice.voice_uk or notice.text_uk)
