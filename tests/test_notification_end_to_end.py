"""Real AlertService -> dispatcher, wired exactly as main.py wires them. Which events produce a notification, how many.

Everything here is automated/simulated (fake Android effects, injected clock): no device was involved.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.config import ALERTS_OBLAST_ORDER
from app.models.alert_models import ApiStatus, Region
from app.models.settings_models import AppSettings
from app.services.alert_service import AlertService
from app.services.notification_center import NotificationPolicy
from app.services.notification_dispatcher import Effects, NotificationDispatcher
from app.services.risk_analyzer import RiskAnalyzer

from .fakes import FakeLogger
from .test_main_map_region_alerts import _payload
from .test_primary_region import CHERKASY, KYIV, _state
from app.services.danger_levels import RED_TEXT

T0 = datetime(2026, 11, 28, 12, 0, 0)


class World:
    def __init__(self, watched=(KYIV, CHERKASY), settings=None):
        self.now = T0
        self.settings = settings or AppSettings()
        self.posts, self.toasts, self.spoken = [], [], []
        self.service = AlertService(FakeLogger(), RiskAnalyzer())
        self.service.set_selected_region(KYIV)
        self.service.set_watched_regions({Region(v) for v in watched})
        self.dispatcher = NotificationDispatcher(
            NotificationPolicy(clock=lambda: self.now), lambda: self.settings,
            Effects(toast=self.toasts.append, haptic=lambda: None,
                    system_notify=lambda t, x, **kw: (self.posts.append((t, x, kw)), True)[1],
                    speak=lambda text, critical: (self.spoken.append(text), True)[0]),
            clock=lambda: self.now)
        self.service.set_region_alert_listener(self.dispatcher.alert_started)       # as in main.py
        self.service.set_region_threat_listener(self.dispatcher.threat_raised)
        self.seq = 0

    def advance(self, seconds): self.now += timedelta(seconds=seconds)

    def regional(self, **states):
        self.seq += 1
        return self.service.apply_server_regional_state(_payload(self.seq, **states))

    def threat(self, **scores):
        self.seq += 1
        return self.service.apply_server_threat_state(_state(self.seq, **scores))

    def api(self, *active):
        chars = ["N"] * len(ALERTS_OBLAST_ORDER)
        for r in active:
            chars[ALERTS_OBLAST_ORDER.index(r.value if isinstance(r, Region) else r)] = "A"
        self.service._apply_api_payload("".join(chars))


@pytest.fixture()
def w(): return World()


def test_the_first_payload_is_only_a_baseline_and_announces_nothing(w):
    w.regional(KYIV_OBLAST="alert")
    assert w.posts == []                                    # app just started: not "news"


def test_a_watched_oblast_entering_alert_is_announced_exactly_once(w):
    w.regional()
    w.regional(CHERKASY="alert")
    assert [(p[0], p[1]) for p in w.posts] == [("Повітряна тривога", "Черкаська область")]
    for _ in range(5):                                      # every following poll repeats the same state
        w.regional(CHERKASY="alert")
    assert len(w.posts) == 1 and w.toasts == []


def test_an_unselected_oblast_never_notifies(w):
    w.regional()
    w.regional(LVIV="alert", ODESA="alert")                 # not in the watched set
    assert w.posts == []


def test_only_the_selected_ones_are_named_when_several_oblasts_go_into_alert(w):
    w.regional()
    w.regional(CHERKASY="alert", LVIV="alert", KYIV_OBLAST="alert")
    assert len(w.posts) == 1 and w.posts[0][1] == "Київська область, Черкаська область"


def test_a_flapping_alert_is_announced_once_within_the_cooldown_and_again_after_it(w):
    w.regional()
    w.regional(CHERKASY="alert")
    w.advance(20); w.regional(CHERKASY="clear")
    w.advance(20); w.regional(CHERKASY="alert")             # the data blinked: alert -> clear -> alert
    assert len(w.posts) == 1
    w.advance(20); w.regional(CHERKASY="clear")
    w.advance(200); w.regional(CHERKASY="alert")            # a genuinely new alert much later
    assert len(w.posts) == 2


def test_alert_and_the_threat_rise_it_causes_are_one_notification_not_two(w):
    w.threat(KYIV=0)                                        # baseline scores
    w.regional()
    w.regional(KYIV_OBLAST="alert")
    w.advance(5)
    w.threat(KYIV=70)                                       # the same event now also raises the oblast's risk level
    assert [p[0] for p in w.posts] == ["Повітряна тривога"]


def test_a_threat_rise_on_its_own_is_announced_once_even_if_the_level_wobbles(w):
    w.threat(CHERKASY=0)
    w.threat(CHERKASY=40)
    assert [p[0] for p in w.posts] == ["Загроза"]
    w.advance(15); w.threat(CHERKASY=10)
    w.advance(15); w.threat(CHERKASY=40)                    # back up to the same level
    assert len(w.posts) == 1


def test_the_official_alerts_in_ua_source_notifies_once_and_does_not_repeat_when_the_server_agrees(w):
    w.service.set_selected_region(KYIV)
    w.api()                                                 # baseline: nothing active
    w.api(CHERKASY)
    assert len(w.posts) == 1
    w.api(CHERKASY)                                         # refresh again: still active
    w.regional(CHERKASY="alert")                            # the server reports the same alert on another channel
    w.regional(CHERKASY="alert")
    assert len(w.posts) == 1


def test_server_then_official_source_for_the_same_alert_is_still_one_notification(w):
    w.regional()
    w.regional(CHERKASY="alert")
    w.api(CHERKASY)                                         # alerts.in.ua becomes available and agrees
    w.api(CHERKASY)
    assert len(w.posts) == 1


# ------------------------------------------------------------------ outage / reconnect

def test_an_alert_that_began_during_an_outage_is_announced_once_and_says_so(w):
    w.regional()
    w.dispatcher.note_connection(True)
    w.advance(10)
    w.dispatcher.note_connection(False)                     # connection lost; the server keeps going without us
    w.advance(180)
    w.dispatcher.note_connection(True)                      # back: the very first state already contains the alert
    w.regional(CHERKASY="alert")
    w.regional(CHERKASY="alert")
    assert len(w.posts) == 1 and w.posts[0][1].endswith("(виявлено після перерви в зв'язку)")


def test_an_alert_announced_before_the_outage_is_not_announced_again_after_it(w):
    w.regional()
    w.regional(CHERKASY="alert")
    w.dispatcher.note_connection(True); w.advance(5); w.dispatcher.note_connection(False)
    w.advance(120); w.dispatcher.note_connection(True)
    w.regional(CHERKASY="alert")                            # same alert still active after reconnect
    assert len(w.posts) == 1


def test_an_alert_that_started_and_ended_during_the_outage_is_not_invented(w):
    w.regional()
    w.dispatcher.note_connection(False); w.advance(200); w.dispatcher.note_connection(True)
    w.regional()                                            # all clear again when we return
    assert w.posts == []


def test_a_server_change_resets_the_baseline_without_announcing_what_is_already_active(w):
    w.regional(); w.regional(CHERKASY="alert")
    w.service.reset_server_threat_state()                   # paired to another server
    w.regional(CHERKASY="alert")                            # its first payload: baseline again
    assert len(w.posts) == 1


# ------------------------------------------------------------------ settings take effect immediately

def test_settings_are_read_at_event_time(w):
    w.regional()
    w.settings = AppSettings(notifications_enabled=False)
    w.regional(CHERKASY="alert")
    assert w.posts == []                                    # muted: nothing
    w.settings = AppSettings(notification_sound="alarm", vibration_pattern="long", voice_announcements_enabled=True)
    w.regional(CHERKASY="clear"); w.advance(300)
    w.regional(CHERKASY="alert")
    assert w.posts[-1][2]["sound"] == "alarm" and w.posts[-1][2]["vibration"] == "long"
    assert w.spoken == [RED_TEXT]


def test_voice_is_spoken_once_per_event_not_per_poll(w):
    w.settings = AppSettings(voice_announcements_enabled=True)
    w.regional()
    for _ in range(4):
        w.regional(CHERKASY="alert")
    assert len(w.spoken) == 1
