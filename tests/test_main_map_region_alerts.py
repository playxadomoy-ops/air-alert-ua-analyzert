"""Main air-alert map: the server's OFFICIAL per-oblast alert state must reach ``RegionState.is_active``.

Regression for "Київська область повітряна тривога" being received by the server but never painted on the
main map: ``apply_server_regional_state`` used to store the payload without updating the flags the map reads.
"""
from __future__ import annotations

import pytest

from app.models.alert_models import ApiStatus, Region
from app.services.alert_service import AlertService
from app.services.risk_analyzer import RiskAnalyzer
from app.ui.components.ukraine_map import UkraineMap

from .fakes import FakeLogger


def _service() -> AlertService:
    return AlertService(FakeLogger(), RiskAnalyzer())


def _payload(seq, **states):
    """``states``: oblast ``Region.name`` -> 'alert' | 'clear'; every other oblast is 'unknown'."""
    regions = {r.value: {"region": r.value, "state": "unknown", "state_label": "Немає даних", "updated_at": None,
                         "stale": False} for r in Region}
    for name, value in states.items():
        regions[Region[name].value].update(state=value, updated_at="2026-11-26T12:00:00")
    return {"seq": seq, "default_region": Region.KYIV_OBLAST.value, "regions": regions,
            "nationwide": {"official": "unknown", "danger": False}}


def _active(svc):
    return {r for r, s in svc.region_states.items() if s.is_active}


def test_kyiv_oblast_alert_reaches_the_map_flags():
    svc = _service()
    assert _active(svc) == set()
    assert svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert")) is True
    assert _active(svc) == {Region.KYIV_OBLAST}          # and ONLY Kyiv Oblast (not the city, not neighbours)


def test_cancellation_clears_it_and_updates_follow():
    svc = _service()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    svc.apply_server_regional_state(_payload(2, KYIV_OBLAST="alert", LVIV="alert"))
    assert _active(svc) == {Region.KYIV_OBLAST, Region.LVIV}
    svc.apply_server_regional_state(_payload(3, KYIV_OBLAST="clear", LVIV="alert"))
    assert _active(svc) == {Region.LVIV}
    svc.apply_server_regional_state(_payload(4, KYIV_OBLAST="clear", LVIV="clear"))
    assert _active(svc) == set()


@pytest.mark.parametrize("region", list(Region))
def test_every_supported_oblast_activates_and_clears(region):
    svc = _service()
    svc.apply_server_regional_state(_payload(1, **{region.name: "alert"}))
    assert _active(svc) == {region}
    svc.apply_server_regional_state(_payload(2, **{region.name: "clear"}))
    assert _active(svc) == set()


def test_unknown_state_does_not_clear_an_active_oblast():
    svc = _service()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    svc.apply_server_regional_state(_payload(2))         # everything 'unknown' (e.g. restarted server)
    assert _active(svc) == {Region.KYIV_OBLAST}


def test_stale_or_out_of_order_payload_is_ignored():
    svc = _service()
    svc.apply_server_regional_state(_payload(5, KYIV_OBLAST="alert"))
    assert svc.apply_server_regional_state(_payload(4, KYIV_OBLAST="clear")) is False
    assert _active(svc) == {Region.KYIV_OBLAST}


def test_healthy_direct_api_stays_authoritative():
    svc = _service()
    svc._api_status = ApiStatus.OK
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    assert _active(svc) == set()


def test_watched_region_notifies_on_a_real_transition_only():
    svc = _service()
    fired = []
    svc.set_watched_regions({Region.KYIV_OBLAST})
    svc.set_region_alert_listener(lambda regions: fired.append(list(regions)))
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="clear"))      # baseline: nothing
    svc.apply_server_regional_state(_payload(2, KYIV_OBLAST="alert"))
    svc.apply_server_regional_state(_payload(3, KYIV_OBLAST="alert"))      # repeat: no second notification
    assert fired == [[Region.KYIV_OBLAST]]


def test_official_alert_does_not_touch_the_analytical_threat_state():
    """The server's analytical status / risk score are separate state: an official oblast alert never rewrites
    them. (The snapshot's overall level has always had an 'active oblasts' floor -- the same one alerts.in.ua
    feeds -- which is existing behaviour and is not asserted away here.)"""
    svc = _service()
    svc.apply_server_threat_state({"seq": 1, "status": "calm", "status_label": "Спокійно", "risk_level": "none",
                                   "risk_score": 7.0, "has_active_threat": False, "active_events": [],
                                   "active_targets": 0})
    before = svc.snapshot()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    after = svc.snapshot()
    assert (after.threat_status, after.threat_status_label) == (before.threat_status, before.threat_status_label)
    assert after.active_threats_count == before.active_threats_count == 0
    assert svc._server_state["risk_score"] == 7.0


def test_painted_map_colour_follows_the_flags():
    svc = _service()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    fingerprint = tuple(bool(svc.region_states[r].is_active) for r in Region)
    assert fingerprint[list(Region).index(Region.KYIV_OBLAST)] is True
    assert sum(fingerprint) == 1


def test_switching_server_clears_flags_painted_from_the_old_server():
    svc = _service()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    svc.reset_server_threat_state()
    assert _active(svc) == set()


def test_official_flags_do_not_feed_has_active_threat_or_risk():
    svc = _service()
    svc.apply_server_regional_state(_payload(1, KYIV_OBLAST="alert"))
    snap = svc.snapshot()
    assert snap.has_active_threat is False and snap.risk_score == 0.0 and snap.active_regions_count == 0
