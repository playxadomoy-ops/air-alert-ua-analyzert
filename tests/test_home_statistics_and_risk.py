"""Home screen: Statistics panel (replaces the Server row), live risk % in the green card, region selector in Settings.

Real AlertService / OverviewView / SettingsView / LocalStorage are used; nothing is mocked except the page storage.
"""
from __future__ import annotations

import asyncio
import dataclasses
import re
from datetime import datetime, timedelta

import flet as ft
import pytest

from app.models.alert_models import Region
from app.models.settings_models import AppSettings
from app.services.alert_service import AlertService
from app.services.risk_analyzer import RiskAnalyzer
from app.ui.components.statistics_panel import StatisticsPanel
from app.ui.components.threat_card import ThreatCard, format_risk_percent
from app.ui.views.overview_view import OverviewView

from .fakes import FakeLogger
from .test_regional_selection import CHERNIHIV, KYIV, ODESA, _FakeClientStorage, _FakePage, _regions


def _service() -> AlertService:
    return AlertService(FakeLogger(), RiskAnalyzer())


def _state(seq=1, score=44.6, active=True, targets=1, status="elevated", label="Підвищена загроза"):
    return {"seq": seq, "status": status, "status_label": label, "risk_level": "medium", "risk_score": score,
            "has_active_threat": active, "active_events": [], "active_targets": targets}


def _walk(control):
    stack, seen = [control], []
    while stack:
        c = stack.pop()
        seen.append(c)
        for attr in ("content", "controls"):
            sub = getattr(c, attr, None)
            if sub is not None:
                stack.extend(sub if isinstance(sub, list) else [sub])
    return seen


def _texts(control):
    return [c.value for c in _walk(control) if isinstance(c, ft.Text) and isinstance(c.value, str)]


def _percent_texts(control):
    return [t for t in _texts(control) if re.fullmatch(r"\d+%", t)]


# ------------------------------------------------------------------ Statistics panel

def test_server_panel_is_gone_and_statistics_panel_takes_its_place():
    overview = OverviewView()
    assert not hasattr(overview, "server_status_row")
    controls = overview.controls
    assert isinstance(controls[1], StatisticsPanel) and controls[1] is overview.statistics_panel  # index 1: official card removed from Home
    all_texts = _texts(overview)
    assert "сервер" not in all_texts and "Статистика" in all_texts


def test_statistics_panel_shows_real_active_threats_and_last_update():
    svc = _service()
    panel = StatisticsPanel()
    panel.update_snapshot(svc.snapshot())
    assert panel._threats_value.value == "0"
    svc.apply_server_threat_state(_state(seq=1, targets=3))
    snap = svc.snapshot()
    panel.update_snapshot(snap)
    assert panel._threats_value.value == "3"
    assert panel._updated_value.value == f"{snap.last_update:%H:%M:%S}"
    svc.apply_server_threat_state(_state(seq=2, targets=0, active=False, score=0.0))
    panel.update_snapshot(svc.snapshot())
    assert panel._threats_value.value == "0"


def test_statistics_values_are_not_hardcoded():
    svc = _service()
    panel = StatisticsPanel()
    svc.apply_server_threat_state(_state(seq=1, targets=7))
    snap = svc.snapshot()
    snap.last_update = datetime(2026, 5, 4, 3, 2, 1)
    panel.update_snapshot(snap)
    assert (panel._threats_value.value, panel._updated_value.value) == ("7", "03:02:01")


def test_active_threats_fall_back_to_local_events_without_server_data():
    assert _service().snapshot().active_threats_count == 0


def test_statistics_panel_expands_and_collapses_on_tap():
    panel = StatisticsPanel()
    assert panel.expanded is False and panel._details.visible is False
    panel._handle_tap(None)
    assert panel.expanded and panel._details.visible
    assert panel._chevron.name == ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED
    panel._handle_tap(None)
    assert not panel.expanded and not panel._details.visible
    assert panel._chevron.name == ft.Icons.CHEVRON_RIGHT_ROUNDED


def test_overview_feeds_the_statistics_panel_from_snapshots():
    svc = _service()
    overview = OverviewView()
    svc.apply_server_threat_state(_state(targets=2))
    overview.update_snapshot(svc.snapshot())
    assert overview.statistics_panel._threats_value.value == "2"


# ------------------------------------------------------------------ risk % inside the green card

def test_zero_risk_displays_0_percent_in_the_green_card():
    card = ThreatCard()
    card.update_snapshot(_service().snapshot())
    assert card._risk_percent_text.value == "0%"
    assert card._risk_percent_text in _walk(card._square)            # inside the coloured square
    assert card._square.bgcolor == "#22C55E"                          # green in the zero-risk state


def test_percentage_sits_above_the_risk_label_in_the_same_column():
    card = ThreatCard()
    column = next(c for c in _walk(card) if isinstance(c, ft.Column) and card._square in c.controls)
    assert column.controls[0] is card._square and column.controls[-1] is card._risk_label
    assert card._risk_label.value == "рівень ризику"


def test_percentage_follows_the_real_risk_score_and_updates():
    svc = _service()
    card = ThreatCard()
    card.update_snapshot(svc.snapshot())
    assert card._risk_percent_text.value == "0%"
    svc.apply_server_threat_state(_state(seq=1, score=59.5))
    card.update_snapshot(svc.snapshot())
    assert card._risk_percent_text.value == format_risk_percent(svc.snapshot().risk_score) == "60%"
    assert card._square.bgcolor != "#22C55E"                          # existing risk colour rules still apply
    svc.apply_server_threat_state(_state(seq=2, score=21.0))
    card.update_snapshot(svc.snapshot())
    assert card._risk_percent_text.value == "21%"
    svc.apply_server_threat_state(_state(seq=3, score=0.0, active=False, targets=0, status="all_clear", label="Відбій"))
    card.update_snapshot(svc.snapshot())
    assert card._risk_percent_text.value == "0%" and card._square.bgcolor == "#22C55E"


def test_listener_refresh_updates_the_percentage_without_reopening_the_screen():
    svc = _service()
    overview = OverviewView()
    svc.set_listener(lambda snap, regions: overview.update_snapshot(snap))   # what main.py's refresh does
    svc.apply_server_threat_state(_state(seq=1, score=77.0))
    assert overview.threat_card._risk_percent_text.value == "77%"
    svc.apply_server_threat_state(_state(seq=2, score=0.0, active=False, targets=0))
    assert overview.threat_card._risk_percent_text.value == "0%"


def test_risk_percentage_is_not_duplicated_elsewhere_on_home():
    svc = _service()
    overview = OverviewView()
    svc.apply_server_threat_state(_state(score=44.6))
    overview.update_snapshot(svc.snapshot())
    assert _percent_texts(overview) == ["45%"]
    assert not any("Рівень:" in t for t in _texts(overview.threat_card))


def test_risk_calculation_is_untouched():
    svc = _service()
    svc.apply_server_threat_state(_state(score=59.5))
    snap = svc.snapshot()
    assert snap.risk_score == pytest.approx(59.5)
    assert snap.overall_risk == RiskAnalyzer.score_to_level(59.5)


# ------------------------------------------------------------------ region selector lives in Settings only

def test_home_has_no_region_selector():
    overview = OverviewView()
    assert not [c for c in _walk(overview) if isinstance(c, (ft.Dropdown, ft.Checkbox))]


def _form(on_changed=None):
    from app.ui.views.settings_view import SettingsView

    return SettingsView(on_save=lambda s: None, on_reset=lambda: None, on_selected_region_changed=on_changed)


def test_settings_has_the_primary_button_and_no_dropdown_and_keeps_the_current_oblast():
    form = _form()
    # The OBLAST selector is a button, never a dropdown. (Sound / vibration pickers live in the notifications section.)
    assert not [c for c in _walk(form._tab_bodies["regions"]) if isinstance(c, ft.Dropdown)]
    assert form._primary_button.text == "Вибрати головну область"
    form.set_settings(AppSettings(selected_region=CHERNIHIV, watched_regions=[CHERNIHIV, KYIV]))
    assert form.primary_region == CHERNIHIV


def test_selection_changed_in_settings_persists_restores_and_drives_home():
    store = _FakeClientStorage()
    from app.storage.local_storage import LocalStorage

    chosen = []
    form = _form(chosen.append)
    form.set_settings(AppSettings(watched_regions=[KYIV, ODESA]))
    form.choose_primary(ODESA)
    assert chosen == [ODESA]

    async def run():
        first = LocalStorage(_FakePage(store))
        await first.save_settings(dataclasses.replace(
            AppSettings.default(), selected_region=chosen[-1], watched_regions=[KYIV, ODESA]))
        return await LocalStorage(_FakePage(store)).load_settings()      # "restart"

    loaded = asyncio.run(run())
    assert loaded.selected_region == ODESA and loaded.watched_regions == [KYIV, ODESA]
    svc = _service()
    svc.set_selected_region(loaded.selected_region)
    svc.apply_server_regional_state(_regions(states={ODESA: ("alert",)}))
    overview = OverviewView()
    overview.update_snapshot(svc.snapshot())
    from app.ui.components.region_alert_card import RegionAlertCard

    card = RegionAlertCard()                      # no longer on Home; the component still reads the saved region
    card.update_snapshot(svc.snapshot())
    texts = _texts(card)
    assert ODESA in texts and "Тривога" in texts
    restored_form = _form()
    restored_form.set_settings(loaded)
    assert restored_form.primary_region == ODESA


def test_default_selection_is_kyiv_until_the_user_changes_it():
    assert _service().snapshot().selected_region == KYIV
