"""Android consumption of the server-provided threat state (status + risk level).

AlertService is the real class; ServerClient is exercised against the programmable fake server.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.alert_models import RiskLevel, ThreatSnapshot
from app.services.alert_service import AlertService, _SERVER_STATE_STALE_SECONDS
from app.services.risk_analyzer import RiskAnalyzer

from .fakes import SID, FakeLogger, FakeServer, wait_until
from .test_client import Rig, gw_url


def _service() -> AlertService:
    return AlertService(FakeLogger(), RiskAnalyzer())


def _state(seq=1, status="elevated", level="medium", score=44.6, active=True, label="Підвищена загроза"):
    return {"seq": seq, "status": status, "status_label": label, "risk_level": level, "risk_score": score,
            "has_active_threat": active, "active_events": [], "active_targets": 0}


def test_without_server_state_the_snapshot_is_unchanged():
    snap = _service().snapshot()
    assert isinstance(snap, ThreatSnapshot)
    assert (snap.threat_status, snap.threat_status_label) == ("", "")
    assert snap.overall_risk == RiskLevel.NONE and snap.has_active_threat is False


def test_server_state_drives_status_level_and_active_flag():
    svc = _service()
    notified = []
    svc.set_listener(lambda snap, regions: notified.append(snap))
    assert svc.apply_server_threat_state(_state(score=59.5, status="critical", label="Критична загроза")) is True
    snap = svc.snapshot()
    assert snap.threat_status == "critical" and snap.threat_status_label == "Критична загроза"
    assert snap.risk_score == pytest.approx(59.5) and snap.overall_risk == RiskAnalyzer.score_to_level(59.5)
    assert snap.has_active_threat is True
    assert notified, "the UI listener must be told"


def test_status_and_level_are_independent_on_the_device_too():
    svc = _service()
    svc.apply_server_threat_state(_state(status="elevated", score=44.6))
    a = svc.snapshot()
    svc.apply_server_threat_state(_state(seq=2, status="elevated", score=80.0))
    b = svc.snapshot()
    assert a.threat_status == b.threat_status == "elevated" and a.overall_risk != b.overall_risk


def test_all_clear_clears_the_active_flag_and_level():
    svc = _service()
    svc.apply_server_threat_state(_state(score=59.5, status="critical"))
    svc.apply_server_threat_state(_state(seq=2, status="all_clear", label="Відбій", score=0.0, active=False))
    snap = svc.snapshot()
    assert snap.has_active_threat is False and snap.overall_risk == RiskLevel.NONE
    assert snap.threat_status == "all_clear" and snap.threat_status_label == "Відбій"


def test_stale_or_cached_state_never_overwrites_a_newer_one():
    svc = _service()
    assert svc.apply_server_threat_state(_state(seq=10, score=60.0)) is True
    assert svc.apply_server_threat_state(_state(seq=9, score=0.0, active=False, status="none")) is False
    assert svc.apply_server_threat_state(_state(seq=10, score=0.0)) is False     # same seq: a repeat
    assert svc.snapshot().risk_score == pytest.approx(60.0)


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"seq": 1}, {"seq": "a", "risk_score": 1, "status": "x"},
                                 {"seq": 1, "risk_score": 500, "status": "x"}, {"seq": 1, "risk_score": -1, "status": "x"}])
def test_malformed_state_is_ignored(bad):
    svc = _service()
    assert svc.apply_server_threat_state(bad) is False
    assert svc.snapshot().threat_status == ""


def test_outdated_server_state_is_labelled_not_presented_as_current():
    svc = _service()
    svc.apply_server_threat_state(_state(score=59.5, status="critical"))
    svc._server_state_received_at = datetime.now() - timedelta(seconds=_SERVER_STATE_STALE_SECONDS + 5)
    snap = svc.snapshot()
    assert snap.threat_status == "stale" and "застаріл" in snap.threat_status_label
    assert snap.risk_score == pytest.approx(59.5)          # never silently turned into "all clear"


def test_official_alert_source_still_combines_with_server_state():
    svc = _service()
    svc.apply_server_threat_state(_state(score=10.0, status="potential", label="Потенційна загроза"))
    assert svc.snapshot().risk_score == pytest.approx(10.0)


# ------------------------------------------------------------------ ServerClient polling

@pytest.fixture()
def srv():
    s = FakeServer(gateway_style=True).start()
    yield s
    s.stop()


@pytest.mark.asyncio
async def test_client_polls_threat_state_and_delivers_it(srv):
    srv.threat_state = _state(seq=5, status="critical", score=59.5)
    got: list[dict] = []
    async with Rig(gateway_url=gw_url(srv)) as r:
        r.client.set_threat_state_listener(got.append)
        await r.until("waiting_approval")
        srv.approve_all()
        await r.until("connected")
        assert await wait_until(lambda: len(got) >= 1, 5.0)
    assert got[0]["status"] == "critical" and got[0]["seq"] == 5


@pytest.mark.asyncio
async def test_old_server_without_the_endpoint_is_tolerated_and_not_asked_again(srv):
    srv.threat_state = None                                    # 404, like a server that predates the feature
    got: list[dict] = []
    async with Rig(gateway_url=gw_url(srv)) as r:
        r.client.set_threat_state_listener(got.append)
        await r.until("waiting_approval")
        srv.approve_all()
        await r.until("connected")                             # still connects: the 404 is not an error
        await wait_until(lambda: srv.threat_state_calls >= 1, 3.0)
        calls = srv.threat_state_calls
        await wait_until(lambda: False, 0.4)                   # several more poll cycles
        assert srv.threat_state_calls == calls == 1
    assert got == [] and "unreachable" not in r.statuses


# ------------------------------------------------------------------ step 7: sequence reset / rebase

def test_reset_server_threat_state_lets_a_different_server_start_from_a_lower_seq():
    svc = _service()
    svc.apply_server_threat_state(_state(seq=9_000_000_000_000, score=60.0, status="critical"))
    # the paired server changed: the new server's sequence is unrelated and much lower
    assert svc.apply_server_threat_state(_state(seq=5, score=10.0)) is False
    svc.reset_server_threat_state()
    assert svc.snapshot().threat_status == "" and svc.snapshot().risk_score == 0.0
    assert svc.apply_server_threat_state(_state(seq=5, score=10.0, status="potential", label="Потенційна загроза")) is True
    assert svc.snapshot().threat_status == "potential"


def test_reset_notifies_the_ui_and_clears_the_server_message_count():
    svc = _service()
    seen = []
    svc.set_listener(lambda snap, regions: seen.append(snap))
    svc.set_server_message_count(12)
    svc.apply_server_threat_state(_state(seq=3))
    svc.reset_server_threat_state()
    assert seen[-1].server_messages_processed is None and seen[-1].threat_status == ""


def test_a_run_of_rejected_states_rebases_the_sequence_but_a_reordering_does_not():
    svc = _service()
    svc.apply_server_threat_state(_state(seq=1000, score=50.0))
    for i in range(4):                                            # a few stale/re-ordered responses: ignored
        assert svc.apply_server_threat_state(_state(seq=900 + i, score=0.0, active=False, status="none")) is False
    assert svc.apply_server_threat_state(_state(seq=1001, score=51.0)) is True          # normal flow resets the run
    for i in range(4):
        assert svc.apply_server_threat_state(_state(seq=10 + i, score=5.0)) is False
    # the server's clock/data basis genuinely changed: five in a row -> newest adopted, never stuck forever
    assert svc.apply_server_threat_state(_state(seq=14, score=5.0, status="potential")) is True
    assert svc.snapshot().risk_score == pytest.approx(5.0)
    assert svc.apply_server_threat_state(_state(seq=15, score=6.0)) is True


@pytest.mark.asyncio
async def test_unpair_and_server_change_notify_the_listener(srv):
    srv.threat_state = _state(seq=5, status="critical", score=59.5)
    changed = []
    async with Rig(gateway_url=gw_url(srv)) as r:
        r.client.set_server_changed_listener(lambda: changed.append(1))
        got = []
        r.client.set_threat_state_listener(got.append)
        await r.until("waiting_approval")
        srv.approve_all()
        await r.until("connected")
        assert await wait_until(lambda: len(got) >= 1, 5.0)
        assert changed == []                                       # same server: nothing to reset
        r.client._server_id = "a-different-server"                  # the phone now talks to another server
        assert await wait_until(lambda: len(changed) >= 1, 5.0)
        await r.client.unpair()
        assert len(changed) >= 2                                   # unpair always resets


# ------------------------------------------------------------------ step 8: the two message counters

def test_server_and_device_counters_are_separate_fields():
    svc = _service()
    assert svc.snapshot().server_messages_processed is None and svc.snapshot().total_messages_analyzed == 0
    svc.set_server_message_count(321)
    snap = svc.snapshot()
    assert snap.server_messages_processed == 321 and snap.total_messages_analyzed == 0


@pytest.mark.parametrize("bad", [None, "5", -1, 3.5, True])
def test_invalid_server_message_count_is_ignored(bad):
    svc = _service()
    svc.set_server_message_count(bad)
    assert svc.snapshot().server_messages_processed is None


def _texts(control):
    out = []
    stack = [control]
    while stack:
        c = stack.pop()
        v = getattr(c, "value", None)
        if isinstance(v, str):
            out.append(v)
        for attr in ("content", "controls"):
            sub = getattr(c, attr, None)
            if sub is None:
                continue
            stack.extend(sub if isinstance(sub, list) else [sub])
    return out


def test_threat_card_labels_server_and_device_counts_distinctly():
    from app.ui.components.threat_card import ThreatCard

    svc = _service()
    card = ThreatCard()
    card.update_snapshot(svc.snapshot())
    assert not any("Повідомлень" in t for t in _texts(card))                  # nothing to claim: no counter at all
    svc.set_server_message_count(42)
    card.update_snapshot(svc.snapshot())
    meta = [t for t in _texts(card) if "Активних областей" in t][0]
    assert "Повідомлень сервера: 42" in meta and "пристрої" not in meta


def test_threat_card_shows_server_status_label_and_falls_back_to_plain_text():
    from app.ui.components.threat_card import ThreatCard

    svc = _service()
    card = ThreatCard()
    card.update_snapshot(svc.snapshot())
    assert "Чисто" in _texts(card)
    svc.apply_server_threat_state(_state(seq=1, status="critical", label="Критична загроза", score=59.5))
    card.update_snapshot(svc.snapshot())
    assert "Критична загроза" in _texts(card)
    svc.apply_server_threat_state(_state(seq=2, status="all_clear", label="Відбій", score=0.0, active=False))
    card.update_snapshot(svc.snapshot())
    assert "Відбій" in _texts(card)
    svc.apply_server_threat_state(_state(seq=3, status="none", label="Загрози немає", score=0.0, active=False))
    card.update_snapshot(svc.snapshot())
    assert "Чисто" in _texts(card)                                           # "none" keeps the original wording


def test_stats_panel_says_which_counter_it_shows():
    from app.ui.components.stats_panel import StatsPanel

    svc = _service()
    panel = StatsPanel()
    panel.update_snapshot(svc.snapshot())
    assert "Проаналізовано на пристрої" in _texts(panel)
    svc.set_server_message_count(7)
    panel.update_snapshot(svc.snapshot())
    texts = _texts(panel)
    assert "Повідомлень (сервер)" in texts and "7" in texts


# ------------------------------------------------------------------ REST shape from older servers

def test_row_shaped_threats_from_an_older_server_are_normalised():
    row = {"id": "x", "threat_type": "shahed", "origin_name": "Вороньків", "destination_name": "Проців",
           "origin_lat": 50.2148, "origin_lon": 30.9, "destination_lat": 50.2351, "destination_lon": 30.786,
           "channel_username": "@c", "raw_text": "t", "target_status": "explicit"}
    from app.services.server_client import ServerClient

    out = ServerClient._with_event_keys(row)
    assert (out["type"], out["origin"], out["destination"]) == ("shahed", "Вороньків", "Проців")
    assert out["origin_lat_lon"] == (50.2148, 30.9) and out["destination_lat_lon"] == (50.2351, 30.786)
    assert out["channel"] == "@c" and out["text"] == "t"
    new_shape = {"id": "y", "type": "missile", "origin": None, "destination": "Київ"}
    assert ServerClient._with_event_keys(new_shape) is new_shape              # event-shaped: untouched
    no_coords = ServerClient._with_event_keys({"id": "z", "threat_type": "shahed", "origin_lat": None})
    assert "origin_lat_lon" not in no_coords
