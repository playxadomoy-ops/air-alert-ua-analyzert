"""The Overview message feed built from server threat events.

Uses the real ``ServerClient`` snapshot diff, the real ``feed_entry_for_event`` rules and the real
``OverviewView`` (Flet controls, no page). Payloads have exactly the shape the server's
``GET /threats/active`` returns (``threat_row_to_payload``).
"""
from __future__ import annotations

from app.models.channel_models import ChannelMessage
from app.services.feed_events import feed_entry_for_event
from app.services.server_client import ServerClient
from app.ui.views.overview_view import OverviewView

from .fakes import FakeLogger, MemCredStore, MemPairStore


def _payload(text="Шахед з Воронькова на Проців", last_seen="2026-11-22T10:00:00", **extra):
    base = {
        "id": "8131e03c41bf4eed", "type": "shahed", "type_label": "Шахед", "channel": "@replay",
        "origin": "Вороньків", "destination": "Проців",
        "origin_lat_lon": [50.2148, 30.9000], "destination_lat_lon": [50.2351, 30.7859],
        "origin_region": None, "destination_region": None, "group_count": 1, "status_label": None,
        "is_active": True, "first_seen_at": "2026-11-22T10:00:00", "last_seen_at": last_seen,
        "text": text, "original_text": "Шахед з Воронькова на Проців", "description": "Вороньків → Проців",
    }
    base.update(extra)
    return base


class _Rig:
    """ServerClient diff -> feed rules -> OverviewView, wired the way main.py wires them."""

    def __init__(self):
        self.client = ServerClient(FakeLogger(), MemCredStore(), MemPairStore(None), discover=lambda: [])
        self.overview = OverviewView()
        self.events: list[tuple[str, dict]] = []
        self.client.set_threat_event_listener(self._on_event)

    def _on_event(self, event_type, payload):
        self.events.append((event_type, payload))
        entry = feed_entry_for_event(event_type, payload)
        if entry is not None:
            self.overview.add_message(entry[1], key=entry[0])

    def poll(self, *threats):
        self.client._diff_and_emit_threats(list(threats))

    @property
    def rows(self) -> int:
        return len(self.overview._messages_list.controls)

    def texts(self) -> list[str]:
        return [row.content.controls[1].value for row in self.overview._messages_list.controls]


def test_a_new_movement_message_appears_in_the_feed_with_type_and_route():
    rig = _Rig()
    rig.poll(_payload())
    assert [e[0] for e in rig.events] == ["threat_new"] and rig.rows == 1
    first_line = rig.texts()[0].splitlines()[0]
    assert first_line == "Шахед: Вороньків → Проців"
    assert "Шахед з Воронькова на Проців" in rig.texts()[0]            # the message itself is shown too
    assert rig.overview._messages_empty.visible is False


def test_polling_the_same_state_again_adds_nothing():
    rig = _Rig()
    rig.poll(_payload())
    rig.poll(_payload())
    rig.poll(_payload())
    assert rig.rows == 1


def test_a_reconnect_that_re_announces_every_target_does_not_duplicate_rows():
    rig = _Rig()
    rig.poll(_payload())
    rig.client._known_threats = {}                 # a fresh session: every active target is "new" again
    rig.poll(_payload())
    assert [e[0] for e in rig.events] == ["threat_new", "threat_new"] and rig.rows == 1


def test_a_follow_up_message_shows_its_own_text_as_a_second_row():
    rig = _Rig()
    rig.poll(_payload(text="Шахед з Воронькова", last_seen="2026-11-22T10:00:00", destination=None,
                      description="з Вороньків"))
    rig.poll(_payload(text="Шахед з Воронькова на Проців", last_seen="2026-11-22T10:02:00"))
    assert [e[0] for e in rig.events] == ["threat_new", "threat_updated"] and rig.rows == 2
    assert "Шахед з Воронькова на Проців" in rig.texts()[-1]


def test_the_row_uses_the_latest_text_not_the_original():
    key_and_message = feed_entry_for_event("threat_updated", _payload(text="Шахед змінив курс на Проців"))
    assert key_and_message is not None
    assert "Шахед змінив курс на Проців" in key_and_message[1].text


def test_a_target_that_disappears_without_an_outcome_label_adds_no_row():
    """The phone only sees /threats/active, so a removed target carries no outcome (destroyed vs expired)."""
    rig = _Rig()
    rig.poll(_payload())
    rig.poll()                                       # the target is gone from the active list
    assert [e[0] for e in rig.events] == ["threat_new", "threat_destroyed"]
    assert rig.rows == 1


def test_an_explicit_destroyed_outcome_adds_one_row_and_is_not_duplicated():
    rig = _Rig()
    rig.poll(_payload())
    destroyed = _payload(is_active=False, status_label="Збито", description="Вороньків → Проців (Збито)")
    rig._on_event("threat_destroyed", destroyed)
    rig._on_event("threat_destroyed", destroyed)     # replayed
    assert rig.rows == 2
    assert rig.texts()[-1] == "Шахед: Вороньків → Проців (Збито)"


def test_an_expired_target_never_adds_a_row():
    assert feed_entry_for_event("threat_expired", _payload(is_active=False, status_label="Збито")) is None
    assert feed_entry_for_event("threat_expired", _payload(is_active=False)) is None


def test_an_event_without_an_id_is_ignored():
    assert feed_entry_for_event("threat_new", {"text": "x"}) is None


def test_other_message_paths_are_unchanged_add_message_without_a_key_always_appends():
    overview = OverviewView()
    message = ChannelMessage(channel_username="@x", text="звичайне повідомлення")
    assert overview.add_message(message) is True and overview.add_message(message) is True
    assert len(overview._messages_list.controls) == 2


def test_the_feed_is_still_capped():
    overview = OverviewView()
    for i in range(45):
        overview.add_message(ChannelMessage(channel_username="@x", text=f"m{i}"), key=f"k{i}")
    assert len(overview._messages_list.controls) == 30
