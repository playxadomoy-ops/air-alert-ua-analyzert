"""Regional RED from an explicit missile event, and the REAL-alert voice/notification path.

Isolated: synthetic server payloads and a recording dispatcher -- nothing touches a real user, a real alert or Android.
What this does NOT prove: audible playback on a device (see test_android_notifier for the call-flow fakes).
"""
from __future__ import annotations

import pytest

from app.models.alert_models import Region
from app.models.settings_models import AppSettings
from app.services.alert_service import AlertService
from app.services.danger_levels import MISSILE_RED_TEXT, YELLOW_TEXT
from app.services.notification_center import NotificationPolicy
from app.services.notification_dispatcher import Effects, NotificationDispatcher
from app.services.risk_analyzer import RiskAnalyzer

KYIV, CHERNIHIV = Region.KYIV_CITY, Region.CHERNIHIV
_BY_KEY = {"KYIV": KYIV, "CHERNIHIV": CHERNIHIV}


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


def _state(seq, **regions):
    risk = {r.value: {"risk_score": 0.0, "risk_level": "none", "active_events": 0, "missile_threat": False,
                      "last_report": ""} for r in Region}
    for region, (score, missile) in regions.items():
        risk[_BY_KEY[region].value] = {"risk_score": score, "risk_level": "high", "active_events": 1,
                                      "missile_threat": missile, "last_report": ""}
    return {"seq": seq, "status": "none", "status_label": "", "risk_level": "none", "risk_label": "", "risk_score": 0.0,
            "has_active_threat": False, "active_events": [], "active_targets": 0, "regional_risk": risk,
            "updated_at": "2026-01-01T00:00:00"}


def _phone(watched):
    phone = AlertService(_Log(), RiskAnalyzer())
    phone.set_watched_regions(set(watched))
    missiles, threats = [], []
    phone.set_region_missile_listener(missiles.append)
    phone.set_region_threat_listener(threats.append)
    return phone, missiles, threats


# --- regional levels ---------------------------------------------------------------------------------------------
def test_missile_flag_makes_only_that_oblast_red_and_a_shahed_score_stays_yellow():
    phone, _, _ = _phone([KYIV])
    phone.apply_server_threat_state(_state(1))
    phone.apply_server_threat_state(_state(2, KYIV=(59.5, True), CHERNIHIV=(27.9, False)))
    levels = phone.area_levels()
    assert levels == {KYIV: "red", CHERNIHIV: "yellow"}                  # not nationwide; Shahed level stays yellow


def test_red_has_priority_over_yellow_for_the_same_oblast():
    phone, _, _ = _phone([KYIV])
    phone.apply_server_threat_state(_state(1, KYIV=(30.0, False)))
    assert phone.area_levels()[KYIV] == "yellow"
    phone.apply_server_threat_state(_state(2, KYIV=(30.0, True)))
    assert phone.area_levels()[KYIV] == "red"


def test_missile_red_clears_when_the_server_clears_the_flag():
    phone, _, _ = _phone([KYIV])
    phone.apply_server_threat_state(_state(1))
    phone.apply_server_threat_state(_state(2, KYIV=(59.5, True)))
    phone.apply_server_threat_state(_state(3))
    assert phone.area_levels() == {}


def test_missile_listener_fires_once_for_watched_only_never_for_the_first_baseline_state():
    phone, missiles, _ = _phone([KYIV])
    phone.apply_server_threat_state(_state(1, KYIV=(59.5, True)))        # first state after connect = baseline
    assert missiles == []
    phone.apply_server_threat_state(_state(2))
    phone.apply_server_threat_state(_state(3, KYIV=(59.5, True), CHERNIHIV=(59.5, True)))
    assert missiles == [[KYIV]]                                          # Chernihiv is not watched
    phone.apply_server_threat_state(_state(4, KYIV=(59.5, True), CHERNIHIV=(59.5, True)))
    assert missiles == [[KYIV]]                                          # unchanged state: no repeat


# --- dispatcher: notification and voice are independent -----------------------------------------------------------
def _dispatcher(settings, notify_ok=True):
    log = {"notify": [], "speak": []}

    def notify(title, text, **kw):
        log["notify"].append(title)
        return notify_ok

    def speak(text, critical):
        log["speak"].append(text)
        return True

    d = NotificationDispatcher(NotificationPolicy(), lambda: settings,
                               Effects(toast=lambda t: None, haptic=lambda: None, system_notify=notify, speak=speak),
                               log=lambda *_: None)
    return d, log


def test_missile_alert_posts_a_notification_and_speaks_the_red_text_when_voice_is_on():
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=True))
    d.missile_started([KYIV])
    assert log["notify"] == ["Червоний рівень: ракетна загроза"] and log["speak"] == [MISSILE_RED_TEXT]


def test_notification_is_delivered_without_voice_when_the_voice_switch_is_off():
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=False))
    d.missile_started([KYIV])
    assert log["notify"] and log["speak"] == []


def test_voice_is_still_spoken_when_the_system_notification_could_not_be_posted():
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=True), notify_ok=False)
    d.missile_started([KYIV])
    assert log["speak"] == [MISSILE_RED_TEXT]


def test_missile_alert_is_not_announced_twice_in_a_row():
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=True))
    d.missile_started([KYIV]); d.missile_started([KYIV])
    assert log["speak"] == [MISSILE_RED_TEXT]


def test_the_settings_voice_test_plays_even_with_the_switch_off_but_a_real_alert_does_not():
    d, log = _dispatcor = _dispatcher(AppSettings(voice_announcements_enabled=False))
    assert d.preview_voice() is True and len(log["speak"]) == 1          # the Settings button: always speaks
    log["speak"].clear()
    d.missile_started([KYIV])
    assert log["speak"] == []                                            # real alert: obeys the user's switch


def test_a_shahed_rise_speaks_yellow_never_the_missile_text():
    phone, _, threats = _phone([CHERNIHIV])
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=True))
    phone.set_region_threat_listener(d.threat_raised)
    phone.apply_server_threat_state(_state(1))
    phone.apply_server_threat_state(_state(2, CHERNIHIV=(27.9, False)))
    assert log["speak"] and log["speak"][0].startswith(YELLOW_TEXT[:20]) and MISSILE_RED_TEXT not in log["speak"]


def test_end_to_end_listener_wiring_speaks_missile_red_for_a_live_alert():
    phone, _, _ = _phone([KYIV])
    d, log = _dispatcher(AppSettings(voice_announcements_enabled=True))
    phone.set_region_missile_listener(d.missile_started); phone.set_region_threat_listener(d.threat_raised)
    phone.apply_server_threat_state(_state(1))
    phone.apply_server_threat_state(_state(2, KYIV=(59.5, True)))
    assert log["speak"] == [MISSILE_RED_TEXT]                            # and no second, yellow announcement
    assert log["notify"] == ["Червоний рівень: ракетна загроза"]
