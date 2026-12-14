"""Android: selected oblast, default Kyiv Oblast, official regional alert state display and persistence.

The phone only DISPLAYS what the server routes: there is no regional message parsing on the device. These tests
drive the real AlertService, AppSettings + LocalStorage, the settings form, the cards and the ServerClient.
"""
from __future__ import annotations

import asyncio
import dataclasses
from datetime import datetime, timedelta

import pytest

from app.models.alert_models import Region, RiskLevel
from app.models.settings_models import AppSettings
from app.services.alert_service import DEFAULT_SELECTED_REGION, AlertService, _SERVER_STATE_STALE_SECONDS
from app.services.risk_analyzer import RiskAnalyzer

from .fakes import FakeLogger, FakeServer, wait_until
from .test_client import Rig, gw_url

KYIV, CHERNIHIV, ODESA = Region.KYIV_OBLAST.value, Region.CHERNIHIV.value, Region.ODESA.value


def _service() -> AlertService:
    return AlertService(FakeLogger(), RiskAnalyzer())


def _entry(region, state=None, stale=False, updated="2026-01-01T12:00:00"):
    labels = {"alert": "Тривога", "clear": "Відбій", None: "Немає даних"}
    return {"region": region, "state": state or "unknown", "state_label": labels[state], "updated_at": updated if state else None,
            "age_seconds": 1.0 if state else None, "stale": stale, "source": "@c" if state else None, "scope": "regional" if state else None}


def _regions(seq=1, states=None, nation=None, default=KYIV):
    states = states or {}
    return {
        "seq": seq, "default_region": default,
        "regions": {r.value: _entry(r.value, *(states.get(r.value, (None,))[:1]), stale=(states.get(r.value, (None, False))[1:] or (False,))[0])
                    for r in Region},
        "nationwide": nation or {"official": "unknown", "official_label": "Немає даних", "danger": False},
    }


# ---------------------------------------------------------------- default and selection

def test_default_display_region_is_kyiv_oblast_with_no_selection_and_no_server_data():
    svc = _service()
    assert svc.selected_region is Region.KYIV_OBLAST is DEFAULT_SELECTED_REGION
    snap = svc.snapshot()
    assert snap.selected_region == KYIV and snap.region_alert_state == "" and snap.region_alert_label == ""


def test_server_stated_default_is_used_when_the_user_has_not_chosen():
    svc = _service()
    svc.apply_server_regional_state(_regions(default=CHERNIHIV))
    assert svc.snapshot().selected_region == CHERNIHIV
    svc.set_selected_region(ODESA)                                           # an explicit choice always wins
    assert svc.snapshot().selected_region == ODESA
    svc.set_selected_region("")                                              # cleared -> back to the default
    assert svc.snapshot().selected_region == CHERNIHIV


def test_invalid_selection_is_ignored_and_falls_back_to_the_default():
    svc = _service()
    svc.set_selected_region("Атлантида")
    svc.set_selected_region(None)
    assert svc.snapshot().selected_region == KYIV


def test_selected_oblast_shows_its_own_state_only():
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",), CHERNIHIV: ("clear",)}))
    snap = svc.snapshot()
    assert (snap.selected_region, snap.region_alert_state, snap.region_alert_label) == (KYIV, "alert", "Тривога")
    svc.set_selected_region(CHERNIHIV)
    snap = svc.snapshot()
    assert (snap.selected_region, snap.region_alert_state, snap.region_alert_label) == (CHERNIHIV, "clear", "Відбій")
    svc.set_selected_region(ODESA)
    assert svc.snapshot().region_alert_state == "unknown" and svc.snapshot().region_alert_label == "Немає даних"


def test_an_update_for_another_oblast_does_not_change_the_displayed_one():
    svc = _service()
    svc.apply_server_regional_state(_regions(seq=1, states={KYIV: ("alert",)}))
    before = svc.snapshot()
    svc.apply_server_regional_state(_regions(seq=2, states={KYIV: ("alert",), CHERNIHIV: ("clear",)}))
    after = svc.snapshot()
    assert (after.region_alert_state, after.region_alert_label) == (before.region_alert_state, before.region_alert_label)


# ---------------------------------------------------------------- separation of the three concepts

def test_official_alert_analytical_status_and_risk_level_stay_separate_on_the_device():
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    svc.apply_server_threat_state({"seq": 1, "status": "elevated", "status_label": "Підвищена загроза",
                                   "risk_level": "high", "risk_score": 59.5, "has_active_threat": True})
    snap = svc.snapshot()
    assert snap.region_alert_label == "Тривога"                                # official
    assert (snap.threat_status, snap.threat_status_label) == ("elevated", "Підвищена загроза")   # analytical status
    assert snap.overall_risk == RiskAnalyzer.score_to_level(59.5) and snap.risk_score == pytest.approx(59.5)  # level
    # an official all-clear changes only the official state
    svc.apply_server_regional_state(_regions(seq=2, states={KYIV: ("clear",)}))
    after = svc.snapshot()
    assert after.region_alert_label == "Відбій"
    assert (after.threat_status, after.has_active_threat, after.risk_score) == ("elevated", True, pytest.approx(59.5))
    # ...and an analytical all-clear changes only the analytical state
    svc.apply_server_threat_state({"seq": 2, "status": "all_clear", "status_label": "Відбій", "risk_level": "none",
                                   "risk_score": 0.0, "has_active_threat": False})
    assert svc.snapshot().region_alert_label == "Відбій" and svc.snapshot().threat_status == "all_clear"


def test_regional_state_does_not_leak_into_the_analytical_fields():
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}, nation={"official": "alert", "official_label": "Тривога", "danger": True}))
    snap = svc.snapshot()
    assert (snap.threat_status, snap.threat_status_label, snap.has_active_threat) == ("", "", False)
    assert snap.overall_risk == RiskLevel.NONE and snap.risk_score == 0.0


def test_nationwide_block_is_exposed_separately():
    svc = _service()
    svc.apply_server_regional_state(_regions(nation={"official": "alert", "official_label": "Тривога", "danger": True}))
    snap = svc.snapshot()
    assert snap.nationwide_alert_state == "alert" and snap.nationwide_danger is True


# ---------------------------------------------------------------- freshness, ordering, resets

def test_stale_state_is_flagged_but_never_cleared():
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert", True)}))          # the server judged it stale
    snap = svc.snapshot()
    assert snap.region_alert_stale is True and snap.region_alert_label == "Тривога"
    assert snap.region_alert_updated_at == datetime(2026, 1, 1, 12, 0, 0)               # timestamp kept for display


def test_not_hearing_from_the_server_for_a_while_also_flags_the_state_as_unreliable():
    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    assert svc.snapshot().region_alert_stale is False
    svc._regional_received_at = datetime.now() - timedelta(seconds=_SERVER_STATE_STALE_SECONDS + 5)
    snap = svc.snapshot()
    assert snap.region_alert_stale is True and snap.region_alert_label == "Тривога"


def test_older_regional_payloads_never_overwrite_newer_ones():
    svc = _service()
    assert svc.apply_server_regional_state(_regions(seq=10, states={KYIV: ("alert",)})) is True
    assert svc.apply_server_regional_state(_regions(seq=9, states={KYIV: ("clear",)})) is False
    assert svc.apply_server_regional_state(_regions(seq=10, states={KYIV: ("clear",)})) is False
    assert svc.snapshot().region_alert_label == "Тривога"
    for i in range(4):
        svc.apply_server_regional_state(_regions(seq=1 + i, states={KYIV: ("clear",)}))
    assert svc.apply_server_regional_state(_regions(seq=5, states={KYIV: ("clear",)})) is True   # basis changed: rebase
    assert svc.snapshot().region_alert_label == "Відбій"


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"seq": 1}, {"seq": "a", "regions": {}}, {"seq": 1, "regions": []}])
def test_malformed_regional_payloads_are_ignored(bad):
    svc = _service()
    assert svc.apply_server_regional_state(bad) is False
    assert svc.snapshot().region_alert_state == ""


def test_changing_server_clears_regional_state_and_its_sequence():
    svc = _service()
    svc.apply_server_regional_state(_regions(seq=9_000_000_000_000, states={KYIV: ("alert",)}))
    svc.reset_server_threat_state()
    assert svc.snapshot().region_alert_state == ""
    assert svc.apply_server_regional_state(_regions(seq=3, states={KYIV: ("clear",)})) is True       # a lower seq is fine now


def test_the_selection_survives_a_server_change():
    svc = _service()
    svc.set_selected_region(CHERNIHIV)
    svc.apply_server_regional_state(_regions(states={CHERNIHIV: ("alert",)}))
    svc.reset_server_threat_state()
    assert svc.snapshot().selected_region == CHERNIHIV                        # a user choice, not server state


def test_listener_is_notified_on_regional_updates_and_selection_changes():
    svc = _service()
    seen = []
    svc.set_listener(lambda snap, regions: seen.append(snap))
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    svc.set_selected_region(CHERNIHIV)
    assert [s.selected_region for s in seen] == [KYIV, CHERNIHIV]


# ---------------------------------------------------------------- persistence of the selection

class _FakeClientStorage:
    def __init__(self):
        self.data = {}

    async def contains_key_async(self, key):
        return key in self.data

    async def get_async(self, key):
        return self.data[key]

    async def set_async(self, key, value):
        self.data[key] = value


class _FakePage:
    def __init__(self, storage):
        self.client_storage = storage


def test_selected_region_is_persisted_and_restored_through_the_real_storage_layer():
    from app.storage.local_storage import LocalStorage

    store = _FakeClientStorage()

    async def run():
        first = LocalStorage(_FakePage(store))
        saved = dataclasses.replace(AppSettings.default(), selected_region=CHERNIHIV)
        await first.save_settings(saved)
        restarted = LocalStorage(_FakePage(store))                           # a new "app launch" over the same storage
        return await restarted.load_settings()

    loaded = asyncio.run(run())
    assert loaded.selected_region == CHERNIHIV
    svc = _service()
    svc.set_selected_region(loaded.selected_region)                          # what main.py does at startup
    assert svc.snapshot().selected_region == CHERNIHIV


def test_settings_saved_by_an_older_app_version_load_with_kyiv_as_the_default():
    from app.storage.local_storage import LocalStorage

    store = _FakeClientStorage()
    store.data["settings"] = {"alerts_api_token": "t", "update_interval_seconds": 30, "watched_regions": [CHERNIHIV]}
    from app.config import STORAGE

    store.data[STORAGE.SETTINGS] = store.data.pop("settings")
    loaded = asyncio.run(LocalStorage(_FakePage(store)).load_settings())
    assert loaded.selected_region == "" and loaded.watched_regions == [CHERNIHIV]
    svc = _service()
    svc.set_selected_region(loaded.selected_region)
    assert svc.snapshot().selected_region == KYIV


def test_corrupt_selected_region_in_storage_is_treated_as_not_chosen():
    assert AppSettings.from_dict({"selected_region": "Атлантида"}).selected_region == ""
    assert AppSettings.from_dict({"selected_region": 5}).selected_region == ""
    assert AppSettings.from_dict(AppSettings(selected_region=ODESA).to_dict()).selected_region == ODESA


def test_selection_is_independent_of_the_watched_regions_selection():
    settings = AppSettings(watched_regions=[ODESA], selected_region=CHERNIHIV)
    assert AppSettings.from_dict(settings.to_dict()).watched_regions == [ODESA]
    changed = dataclasses.replace(settings, watched_regions=[])
    assert changed.selected_region == CHERNIHIV                              # main.py's replace() keeps it


# ---------------------------------------------------------------- settings form

def _form(on_changed=None):
    from app.ui.views.settings_view import SettingsView

    return SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_selected_region_changed=on_changed)


def test_settings_form_shows_kyiv_when_nothing_is_chosen_and_the_saved_choice_otherwise():
    form = _form()
    form.set_settings(AppSettings.default())
    assert form._primary_caption.value == "Головна область: Київська область (типово)"
    form.set_settings(AppSettings(selected_region=CHERNIHIV, watched_regions=[CHERNIHIV]))
    assert form._primary_caption.value == f"Головна область: {CHERNIHIV}"


def test_saving_the_form_does_not_reset_the_selected_oblast():
    form = _form()
    form.set_settings(AppSettings(selected_region=CHERNIHIV, watched_regions=[ODESA]))
    built = form._build_settings_from_form()
    assert built.selected_region == CHERNIHIV and built.watched_regions == [ODESA]
    form.set_settings(AppSettings.default())
    assert form._build_settings_from_form().selected_region == ""            # "not chosen" stays "not chosen"


def test_choosing_a_primary_reports_the_new_oblast():
    seen = []
    form = _form(seen.append)
    form.set_settings(AppSettings(watched_regions=[ODESA, KYIV]))
    form.choose_primary(ODESA)
    assert seen == [ODESA] and form._build_settings_from_form().selected_region == ODESA


def test_the_regions_and_notifications_section_replaces_the_three_old_ones():
    form = _form()
    titles = []

    def walk(c):
        for attr in ("controls", "content"):
            sub = getattr(c, attr, None)
            for item in (sub if isinstance(sub, list) else [sub] if sub is not None else []):
                if getattr(item, "value", None) and isinstance(item.value, str):
                    titles.append(item.value)
                walk(item)

    walk(form)
    assert {"Області", "Сповіщення"} <= set(titles)          # split into regions / notifications
    assert not {"Сервер", "Джерела даних", "Поведінка"} & set(titles)      # removed from the Settings screen
    assert not {"Моя область", "Сповіщення за областями"} & set(titles)


# ---------------------------------------------------------------- cards

def _texts(control, acc=None, only_visible=True):
    acc = [] if acc is None else acc
    if only_visible and getattr(control, "visible", True) is False:
        return acc
    value = getattr(control, "value", None)
    if isinstance(value, str) and value:
        acc.append(value)
    for attr in ("controls", "content"):
        sub = getattr(control, attr, None)
        for item in (sub if isinstance(sub, list) else [sub] if sub is not None else []):
            _texts(item, acc, only_visible)
    return acc


def test_region_card_shows_the_selected_oblast_and_its_official_state():
    from app.ui.components.region_alert_card import RegionAlertCard

    svc, card = _service(), RegionAlertCard()
    card.update_snapshot(svc.snapshot())
    assert "Немає даних" in _texts(card) and KYIV in _texts(card)
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",), CHERNIHIV: ("clear",)}))
    card.update_snapshot(svc.snapshot())
    assert "Тривога" in _texts(card) and "Відбій" not in _texts(card)
    svc.set_selected_region(CHERNIHIV)
    card.update_snapshot(svc.snapshot())
    assert CHERNIHIV in _texts(card) and "Відбій" in _texts(card) and "Тривога" not in _texts(card)


def test_region_card_shows_timestamp_stale_indicator_and_nationwide_danger():
    from app.ui.components.region_alert_card import RegionAlertCard

    svc, card = _service(), RegionAlertCard()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    card.update_snapshot(svc.snapshot())
    texts = _texts(card)
    assert any(t.startswith("Оновлено: 01.01 12:00:00") for t in texts)
    assert not any("застарі" in t for t in texts) and not any("по всій Україні" in t for t in texts)
    svc.apply_server_regional_state(_regions(seq=2, states={KYIV: ("alert", True)},
                                             nation={"official": "unknown", "official_label": "Немає даних", "danger": True}))
    card.update_snapshot(svc.snapshot())
    texts = _texts(card)
    assert "Тривога" in texts and any("Дані застарілі" in t for t in texts)
    assert "Загроза по всій Україні" in texts


def test_the_official_card_and_the_analytical_card_are_separate_components_with_separate_content():
    """The component still keeps official and analytical state apart; it is just no longer placed on Home."""
    from app.ui.components.region_alert_card import RegionAlertCard
    from app.ui.components.threat_card import ThreatCard
    from app.ui.views.overview_view import OverviewView

    svc = _service()
    svc.apply_server_regional_state(_regions(states={KYIV: ("alert",)}))
    svc.apply_server_threat_state({"seq": 1, "status": "critical", "status_label": "Критична загроза", "risk_level": "high",
                                   "risk_score": 59.5, "has_active_threat": True})
    overview = OverviewView()
    overview.update_snapshot(svc.snapshot())
    region_card = RegionAlertCard()
    region_card.update_snapshot(svc.snapshot())
    region_texts, threat_texts = _texts(region_card), _texts(overview.threat_card)
    assert isinstance(overview.threat_card, ThreatCard)
    assert not hasattr(overview, "region_alert_card")                      # removed from Home (UI only)
    assert "Офіційна тривога" not in _texts(overview)
    assert "Тривога" in region_texts and "Критична загроза" not in region_texts
    assert "Критична загроза" in threat_texts and "Тривога" not in threat_texts
    assert "Офіційна тривога" in region_texts
    snap = svc.snapshot()                                                  # the data itself is untouched
    assert snap.region_alert_state == "alert" and snap.selected_region == KYIV


# ---------------------------------------------------------------- ServerClient

@pytest.fixture()
def srv():
    s = FakeServer(gateway_style=True).start()
    yield s
    s.stop()


@pytest.mark.asyncio
async def test_client_polls_regional_state_and_delivers_it(srv):
    srv.regional_state = _regions(seq=7, states={KYIV: ("alert",)})
    got = []
    async with Rig(gateway_url=gw_url(srv)) as r:
        r.client.set_regional_state_listener(got.append)
        await r.until("waiting_approval")
        srv.approve_all()
        await r.until("connected")
        assert await wait_until(lambda: len(got) >= 1, 5.0)
    assert got[0]["seq"] == 7 and got[0]["regions"][KYIV]["state"] == "alert"


@pytest.mark.asyncio
async def test_older_server_without_the_regions_endpoint_is_tolerated_and_not_asked_again(srv):
    srv.regional_state = None
    got = []
    async with Rig(gateway_url=gw_url(srv)) as r:
        r.client.set_regional_state_listener(got.append)
        await r.until("waiting_approval")
        srv.approve_all()
        await r.until("connected")
        await wait_until(lambda: srv.regional_state_calls >= 1, 3.0)
        calls = srv.regional_state_calls
        await wait_until(lambda: False, 0.4)
        assert srv.regional_state_calls == calls == 1
    assert got == [] and "unreachable" not in r.statuses
