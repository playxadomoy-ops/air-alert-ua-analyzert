import logging

from app.services.alert_service import AlertService
from app.services.notification_dispatcher import Region
from app.services.risk_analyzer import RiskAnalyzer

KYIV = next(r for r in Region if r.value == "Київська область")


def state(seq, score, stamp):
    return {"seq": seq, "status": "active", "risk_score": score,
            "regional_risk": {KYIV.value: {"risk_score": score, "last_report": stamp}}}


def test_new_report_at_same_level_is_raised_once():
    service = AlertService(logger=logging.getLogger("t"), risk_analyzer=RiskAnalyzer())
    service.set_watched_regions({KYIV})
    raised = []
    service.set_region_threat_listener(raised.append)
    service.apply_server_threat_state(state(1, 0, ""))
    service.apply_server_threat_state(state(2, 28, "2026-01-01T12:00:00"))
    service.apply_server_threat_state(state(3, 28, "2026-01-01T12:00:00"))   # destroyed report: no new stamp
    assert len(raised) == 1
    service.apply_server_threat_state(state(4, 38, "2026-01-01T12:20:00"))   # new target
    assert len(raised) == 2
