"""What the phone does with successive GET /threats/active snapshots: events are per target, never per snapshot."""
from app.services.server_client import ServerClient


def _target(i, **extra):
    return {"id": f"t{i}", "type": "shahed", "origin": "A", "destination": f"D{i}", "is_active": True,
            "last_seen_at": "2026-12-15T10:00:00", "origin_lat": 50.0 + i, "origin_lon": 30.0,
            "destination_lat": 50.5 + i, "destination_lon": 31.0, "group_count": 1, **extra}


def _client():
    events = []
    client = ServerClient.__new__(ServerClient)
    client._known_threats = {}
    client._on_threat_event = lambda kind, payload: events.append((kind, payload["id"]))
    return client, events


def test_two_targets_one_missing_from_the_next_snapshot_only_that_one_is_destroyed():
    client, events = _client()
    client._diff_and_emit_threats([_target(1), _target(2)])
    assert events == [("threat_new", "t1"), ("threat_new", "t2")]
    events.clear()
    client._diff_and_emit_threats([_target(2)])
    assert events == [("threat_destroyed", "t1")] and set(client._known_threats) == {"t2"}
    events.clear()
    client._diff_and_emit_threats([_target(2)])                         # nothing changed: nothing is emitted again
    assert events == []


def test_three_targets_and_a_new_one_after_a_partial_destruction():
    client, events = _client()
    client._diff_and_emit_threats([_target(1), _target(2), _target(3)])
    events.clear()
    client._diff_and_emit_threats([_target(1), _target(3)])
    client._diff_and_emit_threats([_target(1), _target(3), _target(4)])
    assert events == [("threat_destroyed", "t2"), ("threat_new", "t4")]


def test_a_group_losing_one_member_is_an_update_not_a_destruction():
    client, events = _client()
    client._diff_and_emit_threats([_target(1, group_count=2), _target(2)])
    events.clear()
    client._diff_and_emit_threats([_target(1, group_count=1), _target(2)])
    assert events == [("threat_updated", "t1")]


def test_a_failed_or_malformed_poll_changes_nothing():
    client, events = _client()
    client._diff_and_emit_threats([_target(1), _target(2)])
    events.clear()
    for bad in (None, {"detail": "error"}, "oops"):
        client._diff_and_emit_threats(bad)
    assert events == [] and set(client._known_threats) == {"t1", "t2"}
