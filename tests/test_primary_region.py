"""Primary oblast vs. selected (notification) oblasts.

Kyiv Oblast = primary, Cherkasy Oblast = an additional selected oblast, unless a test says otherwise.
Uses the real AlertService / SettingsView / OverviewView; only the server payload is supplied by the test.
"""
from __future__ import annotations

from app.models.alert_models import Region, RiskLevel
from app.models.settings_models import AppSettings
from app.services.alert_service import AlertService
from app.services.region_selection import Outcome, decide_selection_change
from app.services.risk_analyzer import RiskAnalyzer
from app.ui.views.overview_view import OverviewView

from .fakes import FakeLogger
from .test_regional_selection import CHERNIHIV, KYIV, ODESA, _form

CHERKASY = Region.CHERKASY.value
KYIV_R, CHERKASY_R, ODESA_R = Region(KYIV), Region(CHERKASY), Region(ODESA)


def _service(primary=KYIV, watched=(KYIV, CHERKASY)) -> AlertService:
    svc = AlertService(FakeLogger(), RiskAnalyzer())
    svc.set_selected_region(primary)
    svc.set_watched_regions({Region(v) for v in watched})
    return svc


def _state(seq, national=0.0, **regional):
    """A server threat_state. ``regional`` maps an oblast key (KYIV/CHERKASY/ODESA) to its score."""
    names = {"KYIV": KYIV, "CHERKASY": CHERKASY, "ODESA": ODESA}
    risk = {r.value: {"risk_score": 0.0, "risk_level": "none", "active_events": 0} for r in Region}
    for key, score in regional.items():
        risk[names[key]] = {"risk_score": score, "risk_level": "x", "active_events": 1 if score else 0}
    return {"seq": seq, "status": "active", "status_label": "x", "risk_level": "low", "risk_score": national,
            "has_active_threat": national > 0, "active_events": [], "active_targets": 0, "regional_risk": risk}


# ------------------------------------------------------------------ Home risk follows ONLY the primary oblast

def test_shahed_in_the_primary_oblast_updates_the_home_percentage():
    svc, overview = _service(), OverviewView()
    svc.apply_server_threat_state(_state(1, national=28, KYIV=28))
    overview.update_snapshot(svc.snapshot())
    assert overview.threat_card._risk_percent_text.value == "28%"
    assert svc.snapshot().risk_scope == "region" and svc.snapshot().risk_region == KYIV


def test_threat_only_in_a_secondary_oblast_never_changes_the_primary_percentage():
    svc, overview = _service(), OverviewView()
    svc.apply_server_threat_state(_state(1, national=0))
    overview.update_snapshot(svc.snapshot())
    assert overview.threat_card._risk_percent_text.value == "0%"
    svc.apply_server_threat_state(_state(2, national=60, CHERKASY=60))        # big national + Cherkasy risk
    overview.update_snapshot(svc.snapshot())
    assert svc.snapshot().risk_score == 0 and svc.snapshot().overall_risk is RiskLevel.NONE
    assert overview.threat_card._risk_percent_text.value == "0%"


def test_route_from_secondary_into_the_primary_is_reflected_because_the_server_attributed_it_to_the_primary():
    svc = _service()
    svc.apply_server_threat_state(_state(1, national=28, KYIV=28, CHERKASY=28))
    assert svc.snapshot().risk_score == 28


def test_secondary_risk_is_never_added_to_or_mixed_with_the_primary():
    svc = _service()
    svc.apply_server_threat_state(_state(1, national=60, KYIV=20, CHERKASY=60))
    assert svc.snapshot().risk_score == 20                                     # not 80, not max(20, 60)


def test_primary_risk_updates_and_falls_back_with_the_server_data():
    svc = _service()
    svc.apply_server_threat_state(_state(1, KYIV=45))
    assert svc.snapshot().risk_score == 45
    svc.apply_server_threat_state(_state(2, KYIV=0))
    assert svc.snapshot().risk_score == 0


def test_changing_the_primary_switches_the_home_risk_to_that_oblasts_data():
    svc = _service()
    svc.apply_server_threat_state(_state(1, national=50, KYIV=10, CHERKASY=50))
    assert svc.snapshot().risk_score == 10
    svc.set_selected_region(CHERKASY)
    assert svc.snapshot().risk_score == 50 and svc.snapshot().risk_region == CHERKASY
    assert svc._watched_regions == {KYIV_R, CHERKASY_R}                       # nothing was removed


def test_official_alerts_of_other_oblasts_do_not_raise_the_primary_percentage():
    svc = _service()
    svc.set_region_active(ODESA_R, True)
    svc.apply_server_threat_state(_state(1))
    assert svc.snapshot().risk_score == 0
    svc.set_region_active(KYIV_R, True)
    assert svc.snapshot().risk_score > 0                                       # the primary's own alert counts


def test_an_older_server_without_regional_risk_keeps_the_national_behaviour():
    svc = _service()
    state = _state(1, national=33)
    del state["regional_risk"]
    svc.apply_server_threat_state(state)
    assert svc.snapshot().risk_score == 33 and svc.snapshot().risk_scope == "national"


# ------------------------------------------------------------------ notifications: every selected oblast, independently

def _notifying(primary=KYIV, watched=(KYIV, CHERKASY)):
    svc, got = _service(primary, watched), []
    svc.set_region_threat_listener(got.append)
    svc.apply_server_threat_state(_state(1))                                   # baseline: never notifies
    assert got == []
    return svc, got


def test_threat_only_in_cherkasy_notifies_even_though_it_is_not_primary():
    svc, got = _notifying()
    svc.apply_server_threat_state(_state(2, national=28, CHERKASY=28))
    assert [[r for r, _ in batch] for batch in got] == [[CHERKASY_R]]
    assert svc.snapshot().risk_score == 0                                      # ...and Kyiv's risk did not move


def test_both_selected_oblasts_notify_independently():
    svc, got = _notifying()
    svc.apply_server_threat_state(_state(2, KYIV=28))
    svc.apply_server_threat_state(_state(3, KYIV=28, CHERKASY=45))
    assert [[r for r, _ in batch] for batch in got] == [[KYIV_R], [CHERKASY_R]]


def test_unselected_oblasts_never_notify():
    svc, got = _notifying()
    svc.apply_server_threat_state(_state(2, ODESA=80))
    assert got == []


def test_notifications_do_not_depend_on_which_oblast_is_primary():
    svc, got = _notifying(primary=CHERKASY)
    svc.apply_server_threat_state(_state(2, KYIV=28))
    assert [[r for r, _ in batch] for batch in got] == [[KYIV_R]]


def test_changing_the_primary_keeps_notifications_for_both_oblasts():
    svc, got = _notifying()
    svc.set_selected_region(CHERKASY)
    svc.apply_server_threat_state(_state(2, KYIV=28))
    svc.apply_server_threat_state(_state(3, KYIV=28, CHERKASY=28))
    assert [[r for r, _ in batch] for batch in got] == [[KYIV_R], [CHERKASY_R]]


def test_a_notification_fires_on_a_rise_not_on_every_update_or_on_the_baseline():
    svc = _service()
    got = []
    svc.set_region_threat_listener(got.append)
    svc.apply_server_threat_state(_state(1, CHERKASY=45))                      # first state = baseline only
    svc.apply_server_threat_state(_state(2, CHERKASY=45))
    svc.apply_server_threat_state(_state(3, CHERKASY=30))                      # fell
    assert got == []
    svc.apply_server_threat_state(_state(4, CHERKASY=60))                      # rose a level
    assert len(got) == 1


# ------------------------------------------------------------------ selection rules (pure policy)

def test_policy_accepts_changes_that_keep_the_primary():
    assert decide_selection_change({KYIV, CHERKASY}, KYIV, {KYIV}).outcome is Outcome.ACCEPT
    assert decide_selection_change({KYIV}, KYIV, {KYIV, ODESA}).outcome is Outcome.ACCEPT
    assert decide_selection_change(set(), "", {ODESA}).outcome is Outcome.ACCEPT          # primary never chosen


def test_policy_requires_a_choice_among_the_remaining_selected_oblasts():
    d = decide_selection_change({KYIV, CHERKASY, ODESA}, KYIV, {CHERKASY, ODESA})
    assert d.outcome is Outcome.CHOOSE_PRIMARY and d.candidates == sorted([CHERKASY, ODESA])


def test_policy_refuses_to_remove_the_only_selected_oblast_when_it_is_the_primary():
    assert decide_selection_change({KYIV}, KYIV, set()).outcome is Outcome.REJECT


# ------------------------------------------------------------------ Settings: the section and its behaviour

def _titles(form):
    out, stack = [], [form]
    while stack:
        c = stack.pop()
        if isinstance(getattr(c, "value", None), str):
            out.append(c.value)
        for attr in ("controls", "content"):
            sub = getattr(c, attr, None)
            stack.extend(sub if isinstance(sub, list) else [sub] if sub is not None else [])
    return out


def _wired_form():
    seen = {"primary": [], "regions": []}
    form = _form(seen["primary"].append)
    form._on_watched_regions_changed = lambda regions: seen["regions"].append({r.value for r in regions})
    return form, seen


def test_one_section_with_the_primary_button_at_its_top():
    form = _form()
    section = form._tab_bodies["regions"].controls[0]                            # the regions section, first on its screen
    assert "Області" in _titles(section)
    controls = section.content.controls                                          # [title, button row, ...]
    assert controls[0].value == "Області" and controls[1].controls[0] is form._primary_button
    assert "Вибрати головну область" == form._primary_button.text
    notifications = form._tab_bodies["notifications"]                             # the switches moved to their own section
    assert {"Сповіщення", "Вібрація", "Зміна рівня загрози"} <= set(_titles(notifications))   # existing switches kept


def test_primary_must_be_chosen_from_the_selected_oblasts():
    form, seen = _wired_form()
    form.set_settings(AppSettings(watched_regions=[KYIV, CHERKASY]))
    form.choose_primary(ODESA)                                                   # not selected -> refused
    assert seen["primary"] == [] and form.primary_region == ""
    form.choose_primary(CHERKASY)
    assert seen["primary"] == [CHERKASY]


def test_button_with_nothing_selected_asks_to_select_first_instead_of_assigning():
    form, seen = _wired_form()
    form.set_settings(AppSettings(watched_regions=[]))
    form._handle_choose_primary()
    assert form._primary_hint.visible and seen["primary"] == [] and form._open_dialog_ref is None


def test_changing_the_primary_does_not_remove_any_selected_oblast():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV, CHERKASY]))
    form.choose_primary(CHERKASY)
    assert form._build_settings_from_form().watched_regions == sorted([KYIV, CHERKASY])
    assert seen["regions"] == []                                                 # the list was not even touched


def test_removing_the_primary_requires_choosing_another_selected_oblast():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV, CHERKASY, ODESA]))
    assert form.request_selection([CHERKASY, ODESA]) is False
    assert form._pending_primary_choice[0] == sorted([CHERKASY, ODESA])
    assert form._open_dialog_ref is not None and form._open_dialog_ref.modal is True
    assert form.primary_region == KYIV and seen == {"primary": [], "regions": []}   # nothing applied yet
    assert form._region_checkboxes[KYIV_R].value is True                             # the checkbox was put back
    form.resolve_primary_choice(ODESA)
    assert form.primary_region == ODESA and seen["primary"] == [ODESA]
    assert seen["regions"] == [{CHERKASY, ODESA}]
    assert KYIV_R in form._region_checkboxes and form._region_checkboxes[KYIV_R].value is False


def test_an_unselected_or_unrelated_oblast_can_never_become_primary_through_the_removal_dialog():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV, CHERKASY]))
    form.request_selection([CHERKASY])
    form.resolve_primary_choice(CHERNIHIV)                                       # not a candidate -> ignored
    assert form.primary_region == KYIV and seen == {"primary": [], "regions": []}


def test_cancelling_the_removal_keeps_everything_as_it_was():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV, CHERKASY]))
    form.request_selection([CHERKASY])
    form.cancel_primary_choice()
    assert form.primary_region == KYIV and form._current_watched_regions == [KYIV, CHERKASY]
    assert seen == {"primary": [], "regions": []}


def test_the_only_selected_oblast_cannot_be_removed_while_it_is_primary():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV]))
    assert form.request_selection([]) is False
    assert form._current_watched_regions == [KYIV] and form._pending_primary_choice is None
    assert form._primary_hint.visible and seen == {"primary": [], "regions": []}


def test_clear_all_keeps_the_primary_selected():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=CHERKASY, watched_regions=[KYIV, CHERKASY, ODESA]))
    form._handle_clear_all(None)
    assert seen["regions"] == [{CHERKASY}] and form.primary_region == CHERKASY


def test_selecting_more_oblasts_is_applied_at_once():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV]))
    assert form.request_selection([KYIV, CHERKASY]) is True
    assert seen["regions"] == [{KYIV, CHERKASY}]


def test_primary_and_selected_oblasts_are_separate_saved_values_and_notification_prefs_survive():
    form, _ = _wired_form()
    form.set_settings(AppSettings(selected_region=CHERKASY, watched_regions=[KYIV, CHERKASY],
                                  notifications_enabled=True, vibration_enabled=False,
                                  risk_change_alerts_enabled=False))
    built = form._build_settings_from_form()
    assert (built.selected_region, built.watched_regions) == (CHERKASY, [KYIV, CHERKASY])
    assert (built.notifications_enabled, built.vibration_enabled, built.risk_change_alerts_enabled) == (True, False, False)


def test_primary_dialog_lists_only_selected_oblasts_and_returns_the_choice():
    form, seen = _wired_form()
    form.set_settings(AppSettings(selected_region=KYIV, watched_regions=[KYIV, CHERKASY]))
    form._handle_choose_primary()
    dialog = form._open_dialog_ref
    group = dialog.data["group"]
    assert [r.value for r in group.content.controls] == sorted([KYIV, CHERKASY])
    group.value = CHERKASY
    dialog.data["choose"]()
    assert seen["primary"] == [CHERKASY] and form.primary_region == CHERKASY
