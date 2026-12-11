"""Turn a server threat event into (at most) one row of the Overview message feed.

The phone learns about threats by diffing ``GET /threats/active`` (see ``ServerClient``), so the feed is
built from those events. Kept as a pure function so the rules -- what is shown, and the key that stops
the same message appearing twice -- can be tested without the UI.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.models.channel_models import ChannelMessage

#: Events that announce a message about a target still in flight.
_LIVE_EVENTS = ("threat_new", "threat_updated")
#: A target taken off the map gets a row only for an EXPLICIT outcome (a ``status_label`` such as "Збито").
#: A target that merely aged out (``threat_expired``) is not news and never gets one.
_DESTROYED_EVENT = "threat_destroyed"


def _received_at(payload: dict) -> datetime:
    try:
        return datetime.fromisoformat(payload["last_seen_at"])
    except (KeyError, TypeError, ValueError):
        return datetime.now()


def _headline(payload: dict) -> str:
    """"Шахед: Вороньків → Проців" -- the object type and the route, from the server's own summary."""
    type_label = payload.get("type_label") or ""
    description = payload.get("description")
    if not description:
        origin, destination = payload.get("origin"), payload.get("destination")
        description = f"{origin} → {destination}" if origin and destination else (destination or origin or "")
    return f"{type_label}: {description}" if type_label and description else (description or type_label)


def feed_entry_for_event(event_type: str, payload: dict) -> Optional[tuple[str, ChannelMessage]]:
    """Return ``(dedup_key, message)`` for the feed, or ``None`` if the event gets no row.

    The key identifies the *message* (target id + when it was last updated + its text), so a replay of the
    same server state -- a reconnect re-announcing every active target, a repeated poll -- is recognised
    and skipped, while a genuinely new message about the same target (new text/time) is a new row.
    """
    target_id = payload.get("id")
    if not target_id:
        return None
    channel = f"сервер · {payload.get('channel') or 'сервер'}"
    text = (payload.get("text") or "").strip()

    if event_type in _LIVE_EVENTS:
        headline = _headline(payload)
        body = headline if not text or text == headline else f"{headline}\n{text}"
        key = f"{target_id}|{payload.get('last_seen_at')}|{text}"
        return key, ChannelMessage(channel_username=channel, text=body, received_at=_received_at(payload))

    if event_type == _DESTROYED_EVENT and payload.get("status_label"):
        key = f"{target_id}|removed|{payload['status_label']}"
        return key, ChannelMessage(channel_username=channel, text=_headline(payload), received_at=datetime.now())

    return None
