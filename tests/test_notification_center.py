"""Notification policy: what is announced, what is NOT announced twice, and the Ukrainian wording."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models import notification_options as opts
from app.models.alert_models import Region, RiskLevel
from app.models.settings_models import AppSettings
from app.services import notification_center as nc
from app.services.notification_center import EventKind, NotificationPolicy, NotificationPrefs

KYIV, LVIV, ODESA = Region.KYIV_OBLAST, Region.LVIV, Region.ODESA
T0 = datetime(2026, 11, 28, 12, 0, 0)


class Clock:
    def __init__(self): self.now = T0
    def __call__(self): return self.now
    def advance(self, seconds): self.now += timedelta(seconds=seconds)


def _policy():
    clock = Clock()
    return NotificationPolicy(clock=clock), clock


def _alert(policy, regions, prefs=None, **kw):
    return policy.decide(EventKind.ALERT_START, [(r, None) for r in regions], prefs or NotificationPrefs(), **kw)


def _threat(policy, pairs, prefs=None, **kw):
    return policy.decide(EventKind.THREAT_RISE, pairs, prefs or NotificationPrefs(), **kw)


# ------------------------------------------------------------------ basics

def test_an_alert_is_announced_with_everything_the_prefs_ask_for():
    policy, _ = _policy()
    d = _alert(policy, [KYIV], NotificationPrefs(sound=opts.SOUND_ALARM, vibration_pattern=opts.VIBRATION_LONG, voice=True))
    assert d.announce and d.title == "Повітряна тривога" and d.text == "Київська область"
    assert d.sound == opts.SOUND_ALARM and d.vibration == opts.VIBRATION_LONG
    assert d.voice_text == "Увага! Повітряна тривога в Київській області."
    assert d.notification_id == nc.NOTIFICATION_ID_ALERT and not d.critical and not d.catch_up


def test_master_switch_off_announces_nothing_and_remembers_nothing():
    policy, _ = _policy()
    assert _alert(policy, [KYIV], NotificationPrefs(enabled=False)).suppressed == "disabled"
    assert _alert(policy, [KYIV]).announce                      # not treated as a duplicate of the muted one


def test_vibration_switch_off_means_no_vibration_at_all():
    policy, _ = _policy()
    assert _alert(policy, [KYIV], NotificationPrefs(vibration=False)).vibration == nc.VIBRATION_OFF


def test_voice_is_off_unless_enabled():
    policy, _ = _policy()
    assert _alert(policy, [KYIV], NotificationPrefs(voice=False)).voice_text is None


def test_an_empty_event_is_ignored():
    policy, _ = _policy()
    assert _alert(policy, []).suppressed == "empty"


# ------------------------------------------------------------------ selected oblasts

def test_only_the_oblasts_passed_in_are_ever_announced():
    """AlertService restricts to the user's selected oblasts; the policy must never add any."""
    policy, _ = _policy()
    d = _alert(policy, [KYIV])
    assert d.regions == (KYIV,) and "Львів" not in d.text and "Львів" not in (d.voice_text or "")


def test_several_oblasts_are_one_notification_one_sound_one_sentence():
    policy, _ = _policy()
    d = _alert(policy, [LVIV, KYIV], NotificationPrefs(voice=True))
    assert d.regions == (KYIV, LVIV)                                       # stable order
    assert d.text == "Київська область, Львівська область"
    assert d.voice_text == "Увага! Повітряна тривога в Київській області та Львівській області."


def test_three_oblasts_are_joined_naturally():
    assert nc.alert_voice_text([KYIV, LVIV, ODESA]) == \
        "Увага! Повітряна тривога в Київській області, Львівській області та Одеській області."


# ------------------------------------------------------------------ duplicates

def test_the_same_alert_is_not_announced_twice_within_the_cooldown():
    policy, clock = _policy()
    assert _alert(policy, [KYIV]).announce
    clock.advance(30)
    d = _alert(policy, [KYIV])                                              # alert -> clear -> alert flap
    assert d.suppressed == "duplicate" and d.voice_text is None


def test_a_new_alert_after_the_cooldown_is_announced_again():
    policy, clock = _policy()
    _alert(policy, [KYIV])
    clock.advance(nc.ALERT_COOLDOWN.total_seconds() + 1)
    assert _alert(policy, [KYIV]).announce


def test_a_repeated_oblast_is_dropped_but_a_new_one_in_the_same_event_still_announced():
    policy, clock = _policy()
    _alert(policy, [KYIV])
    clock.advance(10)
    d = _alert(policy, [KYIV, LVIV])
    assert d.announce and d.regions == (LVIV,) and "Київ" not in d.text


def test_threat_rise_right_after_the_alert_is_the_same_event_and_is_dropped():
    policy, clock = _policy()
    _alert(policy, [KYIV])
    clock.advance(5)
    assert _threat(policy, [(KYIV, RiskLevel.HIGH)]).suppressed == "duplicate"


def test_threat_rise_long_after_the_alert_is_announced():
    policy, clock = _policy()
    _alert(policy, [KYIV])
    clock.advance(nc.SUPERSEDE_WINDOW.total_seconds() + 1)
    assert _threat(policy, [(KYIV, RiskLevel.HIGH)]).announce


def test_an_oscillating_threat_level_is_announced_once_but_a_real_escalation_passes():
    policy, clock = _policy()
    assert _threat(policy, [(KYIV, RiskLevel.MEDIUM)]).announce
    clock.advance(20)
    assert _threat(policy, [(KYIV, RiskLevel.MEDIUM)]).suppressed == "duplicate"     # flap back up
    clock.advance(20)
    escalated = _threat(policy, [(KYIV, RiskLevel.CRITICAL)])
    assert escalated.announce and "Критичний рівень" in escalated.text


def test_a_lower_level_within_the_cooldown_is_not_news():
    policy, clock = _policy()
    _threat(policy, [(KYIV, RiskLevel.HIGH)])
    clock.advance(10)
    assert _threat(policy, [(KYIV, RiskLevel.MEDIUM)]).suppressed == "duplicate"


def test_an_escalation_is_shown_but_the_identical_sentence_is_not_spoken_twice_in_a_row():
    """A higher level passes the threat cooldown, yet "Зросла загроза в Київській області" would be the same words."""
    policy, clock = _policy()
    prefs = NotificationPrefs(voice=True)
    first = _threat(policy, [(KYIV, RiskLevel.MEDIUM)], prefs)
    clock.advance(10)
    second = _threat(policy, [(KYIV, RiskLevel.HIGH)], prefs)
    assert first.voice_text and second.announce and "Високий рівень" in second.text    # still shown...
    assert second.voice_text is None                                                    # ...but not spoken again
    clock.advance(nc.VOICE_REPEAT.total_seconds() + 1)
    third = _threat(policy, [(KYIV, RiskLevel.CRITICAL)], prefs)
    assert third.announce and third.voice_text                                          # spoken again after the window


# ------------------------------------------------------------------ critical

def test_only_an_alert_can_be_critical_and_only_when_ready():
    policy, _ = _policy()
    assert _alert(policy, [KYIV], NotificationPrefs(critical_ready=False)).critical is False
    d = _alert(policy, [LVIV], NotificationPrefs(critical_ready=True))
    assert d.critical and d.notification_id == nc.NOTIFICATION_ID_CRITICAL
    assert _threat(policy, [(ODESA, RiskLevel.HIGH)], NotificationPrefs(critical_ready=True)).critical is False


# ------------------------------------------------------------------ catch-up after a gap

def test_catch_up_is_stated_and_is_still_one_notification():
    policy, _ = _policy()
    d = _alert(policy, [KYIV], catch_up=True)
    assert d.catch_up and d.text.endswith(nc.CATCH_UP_SUFFIX) and d.text.startswith("Київська область")


def test_an_alert_announced_before_the_gap_is_not_announced_again_after_it():
    policy, clock = _policy()
    _alert(policy, [KYIV])
    clock.advance(40)                                                       # reconnect re-reports the same alert
    assert _alert(policy, [KYIV], catch_up=True).suppressed == "duplicate"


def test_forget_clears_all_memory():
    policy, _ = _policy()
    _alert(policy, [KYIV])
    policy.forget()
    assert _alert(policy, [KYIV]).announce


# ------------------------------------------------------------------ Ukrainian wording

def test_every_oblast_has_a_correct_locative_form():
    for region in Region:
        phrase = nc.locative(region)
        assert phrase and "область" not in phrase.replace("області", "")        # never the nominative "область"
        if region.value.endswith("область"):
            assert phrase.endswith("ій області"), phrase
    assert nc.locative(Region.KYIV_CITY) == "місті Київ"
    assert nc.locative(Region.SEVASTOPOL) == "місті Севастополь"
    assert nc.locative(Region.CRIMEA) == "Автономній Республіці Крим"
    assert nc.locative("Невідомий регіон") == "Невідомий регіон"                # never mangles what it does not know


def test_threat_wording():
    assert nc.threat_voice_text([KYIV]) == "Увага! Зросла загроза в Київській області."


# ------------------------------------------------------------------ options + settings

def test_options_fall_back_to_defaults_for_anything_unknown():
    assert opts.valid_sound("bogus") == opts.DEFAULT_SOUND and opts.valid_sound(None) == opts.DEFAULT_SOUND
    assert opts.valid_vibration(7) == opts.DEFAULT_VIBRATION
    assert set(dict(opts.SOUNDS)) == {"default", "alarm", "ringtone", "none"}
    for key, (label, pattern) in opts.VIBRATION_PATTERNS.items():
        assert label and pattern[0] == 0 and all(isinstance(x, int) and x > 0 for x in pattern[1:])


def test_new_settings_default_to_nothing_unexpected_and_round_trip():
    s = AppSettings()
    assert (s.notification_sound, s.vibration_pattern, s.voice_announcements_enabled, s.critical_alerts_silent_mode) \
        == ("default", "standard", False, False)
    custom = AppSettings(notification_sound="alarm", vibration_pattern="long", voice_announcements_enabled=True)
    back = AppSettings.from_dict(custom.to_dict())
    assert (back.notification_sound, back.vibration_pattern, back.voice_announcements_enabled) == ("alarm", "long", True)
    old = AppSettings.from_dict({"notifications_enabled": True, "vibration_enabled": False})    # saved by an older build
    assert old.notification_sound == "default" and old.voice_announcements_enabled is False and old.vibration_enabled is False
    broken = AppSettings.from_dict({"notification_sound": 5, "vibration_pattern": [], "voice_announcements_enabled": "yes"})
    assert (broken.notification_sound, broken.vibration_pattern, broken.voice_announcements_enabled) == ("default", "standard", False)


def test_prefs_are_built_from_settings_with_validation():
    prefs = NotificationPrefs.from_settings(AppSettings(notification_sound="alarm", voice_announcements_enabled=True), True)
    assert prefs.sound == "alarm" and prefs.voice and prefs.critical_ready and prefs.enabled
