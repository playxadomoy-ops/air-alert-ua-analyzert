"""Danger-level announcements: wording, full / partial cancellation, duplicates, TEST isolation, playback feedback.

Everything here is automated with fake Android effects. NO real audio was played and no device was involved.
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.models.alert_models import Region
from app.models.settings_models import AppSettings
from app.services import danger_levels as dl
from app.services import voice_feedback as vf
from app.services.android_notifier import VoiceState
from app.services.danger_levels import LevelTracker

from .test_notification_end_to_end import KYIV as _KYIV, CHERKASY as _CHERKASY, World

#: The sentence the voice test must speak (as specified for the app).
DEFAULT_VOICE_TEST_PHRASE = ("Увага! Це перевірка голосового сповіщення Air Alert Analyzer. "
                             "Якщо ви чуєте це повідомлення, голосова система працює.")

KYIV, CHERKASY = Region(_KYIV), Region(_CHERKASY)

# ---------------------------------------------------------------------------------------------- exact wording

def test_the_requested_sentences_are_exact():
    assert dl.RED_TEXT == "Увага! Червоний рівень небезпеки! Повітряна тривога! Негайно спустіться в укриття!"
    assert dl.YELLOW_TEXT == "Увага! Жовтий рівень небезпеки! Пройдіть до найближчого укриття!"
    assert dl.ORANGE_TEXT == "Увага! Помаранчевий рівень небезпеки! Повітряна ціль прямує у ваш район!"
    assert dl.ALL_CLEAR_TEXT == "Увага! Відбій усіх рівнів небезпеки. Загроза минула."
    assert dl.RED_OVER_YELLOW_STAYS_TEXT == ("Увага! Відбій червоного рівня небезпеки. Жовтий рівень небезпеки "
                                             "зберігається. Не виходьте з укриття!")


def test_orange_adds_destination_or_direction_only_when_given():
    assert dl.orange_text() == dl.ORANGE_TEXT
    assert dl.orange_text(destination="  ") == dl.ORANGE_TEXT
    assert dl.orange_text(destination="Бровари") == dl.ORANGE_TEXT + " Пункт призначення: Бровари."
    assert "Напрямок руху: північ." in dl.orange_text(direction="північ")


# ---------------------------------------------------------------------------------------------- the tracker

A, B = Region.KYIV_OBLAST, Region.CHERKASY


def _t(): return LevelTracker()


def test_first_observation_is_a_baseline_never_an_announcement():
    t = _t()
    assert t.observe({A}, {A}, False, (), {A}) is None
    assert t.observe({A}, {A}, False, (), {A}) is None


def test_full_cancellation_when_nothing_remains_and_clear_is_confirmed():
    t = _t(); t.observe({A}, {A}, False, (), {A})
    c = t.observe(set(), set(), False, {A}, {A})
    assert c.full and c.voice_text == dl.ALL_CLEAR_TEXT
    assert t.observe(set(), set(), False, {A}, {A}) is None            # the next polls are silent


def test_partial_cancellation_red_ends_yellow_remains():
    t = _t(); t.observe({A}, {A}, False, (), {A})
    c = t.observe(set(), {A}, False, {A}, {A})
    assert not c.full and c.voice_text == dl.RED_OVER_YELLOW_STAYS_TEXT
    assert t.observe(set(), {A}, False, {A}, {A}) is None              # no repeat while it stays that way
    full = t.observe(set(), set(), False, {A}, {A})                    # later yellow ends too
    assert full.full


def test_never_all_clear_while_any_level_remains():
    t = _t(); t.observe({A}, {A}, True, (), {A})
    for red, yellow, orange in (({A}, set(), False), (set(), {A}, False), (set(), set(), True)):
        c = t.observe(red, yellow, orange, {A}, {A})
        assert c is None or not c.full


def test_red_over_orange_and_yellow_over_orange_have_their_own_wording():
    t = _t(); t.observe({A}, set(), True, (), {A})
    assert t.observe(set(), set(), True, {A}, {A}).voice_text == dl.RED_OVER_ORANGE_STAYS_TEXT
    t = _t(); t.observe(set(), {A}, True, (), {A})
    assert t.observe(set(), set(), True, {A}, {A}).voice_text == dl.YELLOW_OVER_ORANGE_STAYS_TEXT


def test_another_oblast_still_in_red_means_no_cancellation_at_all():
    t = _t(); t.observe({A, B}, set(), False, (), {A, B})
    assert t.observe({B}, set(), False, {A}, {A, B}) is None


def test_unconfirmed_clear_is_never_an_all_clear():
    t = _t(); t.observe({A}, set(), False, (), {A})
    assert t.observe(set(), set(), False, set(), {A}) is None          # data missing / stale: say nothing
    assert t.observe(set(), set(), False, {A}, {A}).full               # and say it as soon as it is confirmed


def test_an_expiring_orange_warning_alone_is_not_an_all_clear():
    t = _t(); t.observe(set(), set(), True, (), {A})
    assert t.observe(set(), set(), False, {A}, {A}) is None


def test_all_clear_is_still_owed_after_red_ended_while_orange_stayed():
    t = _t(); t.observe({A}, set(), True, (), {A})
    assert not t.observe(set(), set(), True, {A}, {A}).full
    assert t.observe(set(), set(), False, {A}, {A}).full               # orange expired later: now it is safe to say


def test_a_changed_selection_is_a_new_baseline():
    t = _t(); t.observe({A}, set(), False, (), {A})
    assert t.observe(set(), set(), False, {B}, {B}) is None            # dropping an oblast is not a "clear"


# ------------------------------------------------------------------- the real AlertService + dispatcher pipeline

@pytest.fixture()
def v():
    w = World(settings=AppSettings(voice_announcements_enabled=True))
    w.observe = lambda orange=False: w.dispatcher.observe_service(w.service, orange, {KYIV, CHERKASY})
    w.regional(); w.threat(KYIV=0); w.observe()                        # baseline
    return w


def _cycle(w, **kw):
    w.seq += 1
    return w.regional(**kw), w.observe()


def test_red_then_partial_then_full_through_the_production_pipeline(v):
    v.regional(CHERKASY="alert"); v.observe()
    assert v.spoken == [dl.RED_TEXT]
    v.threat(CHERKASY=60); v.observe()                                 # risk now elevated -> YELLOW is active as well
    assert v.spoken == [dl.RED_TEXT]                                   # not repeated over an active RED
    v.advance(30); v.regional(CHERKASY="clear"); v.observe()           # official alert over, risk still elevated
    assert v.spoken[-1] == dl.RED_OVER_YELLOW_STAYS_TEXT
    v.advance(30); v.threat(CHERKASY=0); v.observe()                   # risk decays
    assert v.spoken[-1] == dl.ALL_CLEAR_TEXT
    assert v.spoken.count(dl.ALL_CLEAR_TEXT) == 1 and len(v.spoken) == 3


def test_repeated_polling_never_repeats_an_announcement(v):
    v.regional(CHERKASY="alert"); v.observe()
    for _ in range(6):
        v.regional(CHERKASY="alert"); v.observe()
    v.regional(CHERKASY="clear"); v.observe()
    for _ in range(6):
        v.regional(CHERKASY="clear"); v.observe()
    assert v.spoken == [dl.RED_TEXT, dl.ALL_CLEAR_TEXT]


def test_a_new_alert_right_after_a_spoken_all_clear_is_announced_again(v):
    v.regional(CHERKASY="alert"); v.observe()
    v.advance(10); v.regional(CHERKASY="clear"); v.observe()
    v.advance(10); v.regional(CHERKASY="alert"); v.observe()           # well inside the 120 s repeat cooldown
    assert v.spoken == [dl.RED_TEXT, dl.ALL_CLEAR_TEXT, dl.RED_TEXT]


def test_yellow_alone_is_announced_once_and_cancelled_once(v):
    v.threat(CHERKASY=60); v.observe()
    assert v.spoken == [dl.YELLOW_TEXT]
    v.advance(120); v.threat(CHERKASY=70); v.observe()                 # still yellow, only stronger
    assert v.spoken == [dl.YELLOW_TEXT]
    v.regional(CHERKASY="clear"); v.threat(CHERKASY=0); v.observe()
    assert v.spoken[-1] == dl.ALL_CLEAR_TEXT


def test_low_risk_keeps_its_old_wording_and_is_not_called_yellow(v):
    v.threat(CHERKASY=10); v.observe()
    assert v.spoken == ["Увага! Зросла загроза в Черкаській області."]


def test_cancellation_is_not_announced_when_the_server_state_is_unknown(v):
    v.regional(CHERKASY="alert"); v.observe()
    v.regional(CHERKASY="unknown"); v.observe()                        # data vanished: flag stays, nothing spoken
    assert v.spoken == [dl.RED_TEXT]


def test_cancellation_notification_is_posted_even_with_voice_off():
    w = World(settings=AppSettings(voice_announcements_enabled=False))
    w.regional(); w.threat(KYIV=0)
    obs = lambda: w.dispatcher.observe_service(w.service, False, {KYIV, CHERKASY})
    obs(); w.regional(CHERKASY="alert"); obs(); w.advance(30); w.regional(CHERKASY="clear"); obs()
    assert w.spoken == [] and w.posts[-1][0] == "Відбій усіх рівнів небезпеки"


# ---------------------------------------------------------------------------------------------- Orange wording

def test_orange_toward_district_uses_the_requested_sentence_and_only_stated_destinations():
    from tests.test_orange_warnings import OrangeEngine, mv, run
    plain = run(OrangeEngine(), [mv("a", "Пирятин", "Бориспіль")]).notices[0]
    assert plain.voice_uk == dl.ORANGE_TEXT and "Пункт призначення" not in plain.voice_uk   # none resolved: none invented
    named = run(OrangeEngine(), [mv("a", "Пирятин", "Бориспіль", destination_settlement="Бориспіль")]).notices[0]
    assert named.voice_uk == dl.ORANGE_TEXT + " Пункт призначення: Бориспіль."
    assert plain.text_uk == "Увага! Повітряна загроза рухається в бік вашого району."      # on-screen text unchanged


def test_other_orange_kinds_never_claim_the_target_heads_for_your_district():
    from tests.test_orange_warnings import OrangeEngine, mv, run
    nearby = run(OrangeEngine(), [mv("a", "Переяслав")]).notices[0]
    assert nearby.voice_uk == "" and "ваш район" not in (nearby.voice_uk or nearby.text_uk).replace("вашого району", "")


# ---------------------------------------------------------------------------------------------- TEST scenarios

def _rig(**settings):
    w = World(settings=AppSettings(voice_announcements_enabled=True, **settings))
    w.dispatcher._fx.speak = lambda text, critical: (w.spoken.append(text), True)[1]   # the engine accepted it
    return w, w.dispatcher


@pytest.mark.parametrize("scenario,phrase", [
    ("red", dl.RED_TEXT), ("yellow", dl.YELLOW_TEXT), ("orange", dl.ORANGE_TEXT),
    ("clear_all", dl.ALL_CLEAR_TEXT), ("clear_red", dl.RED_OVER_YELLOW_STAYS_TEXT)])
def test_each_test_scenario_speaks_the_production_sentence_marked_as_a_test(scenario, phrase):
    w, d = _rig()
    outcome, voice, spoken = d.test_alert([CHERKASY], scenario)
    assert outcome == "system" and voice == vf.PENDING
    assert w.posts[0][0].startswith("ТЕСТ") and "не справжня тривога" in w.posts[0][1]
    assert w.spoken == [f"Тест. Це не справжня тривога. {phrase}"] == [spoken]


def test_test_orange_includes_destination_only_when_entered():
    w, d = _rig()
    d.test_alert([CHERKASY], "orange", destination="Бровари", direction="північ")
    assert "Пункт призначення: Бровари." in w.spoken[-1] and "Напрямок руху: північ." in w.spoken[-1]
    d.test_alert([CHERKASY], "orange")
    assert w.spoken[-1].endswith(dl.ORANGE_TEXT)


def test_custom_message_is_shown_and_a_voice_test_speaks_it():
    w, d = _rig()
    d.test_alert([CHERKASY], "red", message="Навчання №5")
    assert "Навчання №5" in w.posts[0][1]
    outcome, voice, spoken = d.test_alert([], "voice", message="Перевірка звуку")
    assert outcome == "received" and spoken == "Тест. Це не справжня тривога. Перевірка звуку"
    d.test_alert([], "voice")
    assert w.spoken[-1].endswith("Якщо ви чуєте це повідомлення, голосова система працює.")


def test_tests_never_touch_the_real_state_or_deduplication():
    w, d = _rig()
    w.regional(); w.observe = lambda: d.observe_service(w.service, False, {KYIV, CHERKASY})
    before = (d.levels.red, d.levels.yellow, d.levels.orange, list(d.history), dict(d._policy._last_alert))
    for scenario in ("red", "yellow", "orange", "clear_all", "clear_red", "voice"):
        d.test_alert([CHERKASY], scenario)
    assert (d.levels.red, d.levels.yellow, d.levels.orange, list(d.history), dict(d._policy._last_alert)) == before
    assert not w.service.region_states[CHERKASY].is_active
    w.regional(CHERKASY="alert"); w.observe()                          # a real alert is NOT suppressed by the tests
    assert w.spoken[-1] == dl.RED_TEXT


def test_a_cancellation_test_is_never_spoken_during_a_real_alert():
    w, d = _rig()
    w.regional(); w.regional(CHERKASY="alert"); d.observe_service(w.service, False, {KYIV, CHERKASY})
    spoken_before = list(w.spoken)
    outcome, voice, _ = d.test_alert([CHERKASY], "clear_all")
    assert voice == vf.REAL_ALERT and w.spoken == spoken_before and outcome == "system"


def test_voice_disabled_unsupported_and_refused_are_reported_as_such():
    w = World(settings=AppSettings(voice_announcements_enabled=False))
    assert w.dispatcher.test_alert([CHERKASY], "red")[1] == vf.DISABLED and w.spoken == []
    assert w.dispatcher.test_alert([], "voice")[1] == vf.DISABLED
    w, d = _rig(); d._fx.speak = None
    assert d.test_alert([CHERKASY], "red")[1] == vf.UNSUPPORTED
    w, d = _rig(); d._fx.speak = lambda text, critical: False
    assert d.test_alert([CHERKASY], "red")[1] == vf.FAILED
    w, d = _rig(); d._fx.speak = lambda text, critical: 1 / 0
    assert d.test_alert([], "voice")[1] == vf.FAILED


# --------------------------------------------------- delivery is not playback: what the phone reports afterwards

class _N:
    def __init__(self, state, accepted_speaking=False, failed=False):
        self.voice_state, self._speaking, self.speech_failed = state, accepted_speaking, failed
        self.polls = 0

    def speaking(self):
        self.polls += 1
        return self._speaking


async def _no_sleep(_): return None


def _run(n, accepted=True): return asyncio.run(vf.await_playback(n, accepted, sleep=_no_sleep))


@pytest.mark.parametrize("state,expected", [
    (VoiceState.NEEDS_VOICE_DATA, vf.NO_VOICE), (VoiceState.ERROR, vf.INIT_FAILED),
    (VoiceState.SUSPENDED, vf.SUSPENDED), (VoiceState.UNSUPPORTED, vf.UNSUPPORTED)])
def test_engine_problems_are_reported_not_hidden(state, expected):
    assert _run(_N(state)) == expected


def test_playing_unconfirmed_and_failed_are_three_different_answers():
    assert _run(_N(VoiceState.READY, accepted_speaking=True)) == vf.PLAYING
    assert _run(_N(VoiceState.READY, accepted_speaking=False)) == vf.UNCONFIRMED      # accepted, but never confirmed
    assert _run(_N(VoiceState.READY), accepted=False) == vf.FAILED
    assert _run(_N(VoiceState.READY, accepted_speaking=True, failed=True)) == vf.FAILED


def test_the_engine_starting_for_a_while_is_waited_for_then_reported_unconfirmed():
    n = _N(VoiceState.STARTING)
    assert _run(n) == vf.UNCONFIRMED


def test_the_phone_acks_delivery_first_and_playback_later_without_blocking_polls():
    from app.services.server_client import ServerClient
    posts = []

    class Client:
        async def post(self, url, headers=None, json=None): posts.append(json)

    async def scenario(voice_factory):
        sc = ServerClient.__new__(ServerClient)
        sc.server_base_url, sc._logger = "http://s", SimpleNamespace(info=lambda *_: None)
        sc._on_test_alert = lambda test: ("received", True, voice_factory())

        async def fetch(client, url, headers): return {"test": {"id": "t1"}}
        sc._fetch_json = fetch
        await sc._poll_test_alert(Client(), {})
        delivered = list(posts)                       # what the server knows when the poll cycle returns
        task = getattr(sc, "_voice_follow_up", None)
        if task:
            await task
        return delivered

    delivered = asyncio.run(scenario(lambda: vf.await_playback(_N(VoiceState.READY, True), True, sleep=_no_sleep)))
    assert [p["voice"] for p in delivered] == ["pending"]          # delivery only: playback is NOT claimed yet
    assert [p["voice"] for p in posts] == ["pending", vf.PLAYING] and posts[0]["outcome"] == "received"
    posts.clear()
    asyncio.run(scenario(lambda: vf.UNSUPPORTED))
    assert [p["voice"] for p in posts] == [vf.UNSUPPORTED]         # an immediate answer is sent as one ack


# ------------------------------------------- the EXISTING phone voice button ("Прослухати голос"), through main()

def _boot_with_fake_android(monkeypatch, *, muted=False, speak_ok=True, state=VoiceState.READY, speaking=True):
    import main as app_main
    from app.services.android_notifier import AndroidNotifier
    from .test_interface_settings_and_wiring import _run_main

    class FakeAndroid(AndroidNotifier):
        spoken_texts, started = [], []
        available = property(lambda self: True)
        voice_state = property(lambda self: state)
        voice_requested = property(lambda self: True)

        def start_voice(self): self.started.append(True); return state
        def speak(self, text, critical=False):
            self.spoken_texts.append(text); self.speech_failed = not speak_ok
            return speak_ok
        def voice_muted(self, critical=False): return muted
        # Like Android: silent until something was handed over, then speaking. (A fake that is "speaking" from the
        # start makes the button's «already playing» guard refuse to speak at all.)
        def speaking(self): return bool(speaking and self.spoken_texts)

    FakeAndroid.spoken_texts, FakeAndroid.started = [], []
    monkeypatch.setattr(app_main, "AndroidNotifier", FakeAndroid)
    _, page, made, tasks, opened = _run_main()
    return FakeAndroid, made["SettingsView"], tasks, opened


def _snackbar_texts(opened):
    return [c.content.value for c in opened if hasattr(c, "content") and hasattr(c.content, "value")]


def test_pressing_the_existing_voice_button_speaks_and_reports_what_android_says(monkeypatch):
    Fake, settings_view, tasks, opened = _boot_with_fake_android(monkeypatch)
    settings_view._on_notification_action("preview_voice")
    assert Fake.spoken_texts == [DEFAULT_VOICE_TEST_PHRASE]
    assert any(t.startswith("Перевіряю голос…") for t in _snackbar_texts(opened))   # immediate feedback, never silence
    assert any("вимкнені" in t for t in _snackbar_texts(opened))        # the announcements switch is off by default
    fn, args, _ = tasks[-1]
    assert fn.__name__ == "_report_preview"
    asyncio.run(fn(*args))
    assert vf.MESSAGES_UK[vf.PLAYING] in _snackbar_texts(opened)


def test_the_voice_button_says_so_when_playback_failed_or_the_phone_is_muted(monkeypatch):
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch, speak_ok=False)
    view._on_notification_action("preview_voice")
    asyncio.run(tasks[-1][0](*tasks[-1][1]))
    assert vf.MESSAGES_UK[vf.FAILED] in _snackbar_texts(opened)
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch, muted=True)
    n_tasks = len(tasks)
    view._on_notification_action("preview_voice")
    assert any("Гучність сповіщень 0" in t for t in _snackbar_texts(opened))
    assert len(tasks) == n_tasks                                         # nothing claimed about playback


def test_the_voice_button_reports_a_missing_ukrainian_voice(monkeypatch):
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch, state=VoiceState.NEEDS_VOICE_DATA)
    view._on_notification_action("preview_voice")
    asyncio.run(tasks[-1][0](*tasks[-1][1]))
    assert vf.MESSAGES_UK[vf.NO_VOICE] in _snackbar_texts(opened)


def test_main_routes_a_server_test_into_the_real_dispatcher_and_follows_playback(monkeypatch):
    import main as app_main
    from app.services.server_client import ServerClient

    captured = []
    monkeypatch.setattr(ServerClient, "set_test_alert_listener", lambda self, fn: captured.append(fn))
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch)
    listener = captured[-1]
    # Voice is off by default: the test must say so, and only then speak once the user switches it on in Settings.
    assert listener({"id": "off", "regions": [CHERKASY.value], "scenario": "red"})[2] == vf.DISABLED
    view._on_notification_options_changed("default", "default", True)
    fn, args, _ = tasks[-1]
    asyncio.run(fn(*args))
    for scenario, phrase in (("red", dl.RED_TEXT), ("clear_red", dl.RED_OVER_YELLOW_STAYS_TEXT)):
        outcome, watched, voice = listener({"id": "x", "regions": [CHERKASY.value], "scenario": scenario})
        assert asyncio.iscoroutine(voice) and Fake.spoken_texts[-1].endswith(phrase)
        assert asyncio.run(voice) == vf.PLAYING                          # reported by the phone, after delivery
    outcome, watched, voice = listener({"id": "y", "regions": [], "scenario": "voice", "message": "Привіт"})
    assert outcome == "received" and Fake.spoken_texts[-1] == "Тест. Це не справжня тривога. Привіт"
    asyncio.run(voice)


def test_the_voice_button_speaks_even_when_the_announcements_switch_is_off(monkeypatch):
    """The test checks the phone's speech engine; it must not stay silent just because another switch is off."""
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch)
    view._on_notification_action("preview_voice")
    assert Fake.spoken_texts == [DEFAULT_VOICE_TEST_PHRASE]
    assert not any("Спочатку увімкніть" in t for t in _snackbar_texts(opened))


def test_main_fills_the_settings_footer_with_the_real_version(monkeypatch):
    from app.services import app_version
    Fake, view, tasks, opened = _boot_with_fake_android(monkeypatch)
    expected = app_version.current(None)
    assert expected is not None and view._version_label.value == expected.label
