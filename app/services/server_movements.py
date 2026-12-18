"""Turns a server threat payload (``threat_*`` event or ``GET /threats/active`` item) into a ``ThreatMovement``.

Kept out of ``main.py`` so the conversion the map depends on can be tested directly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.ukraine_geo import project_lat_lon


def movement_from_server_payload(payload: dict) -> Optional[ThreatMovement]:
    """Build a ThreatMovement from a server threat_new/threat_updated payload.

    Never touches Telegram credentials -- the payload contains
    only already-processed threat data (see server/services/
    threat_engine.py's _threat_to_payload), the same shape
    regardless of which server user or channel it came from.
    """
    try:
        threat_type = ThreatType(payload.get("type", "unknown"))
    except ValueError:
        threat_type = ThreatType.UNKNOWN

    origin_lat_lon = payload.get("origin_lat_lon")
    destination_lat_lon = payload.get("destination_lat_lon")
    origin_point = project_lat_lon(*origin_lat_lon) if origin_lat_lon else None
    destination_point = project_lat_lon(*destination_lat_lon) if destination_lat_lon else None

    origin_region_value = payload.get("origin_region")
    destination_region_value = payload.get("destination_region")
    try:
        origin_region = Region(origin_region_value) if origin_region_value else None
    except ValueError:
        origin_region = None
    try:
        destination_region = Region(destination_region_value) if destination_region_value else None
    except ValueError:
        destination_region = None

    try:
        first_seen_at = datetime.fromisoformat(payload["first_seen_at"])
        received_at = datetime.fromisoformat(payload["last_seen_at"])
    except (KeyError, ValueError):
        return None

    return ThreatMovement(
        id=payload["id"],
        threat_type=threat_type,
        channel_username=payload.get("channel", "сервер"),
        received_at=received_at,
        text=payload.get("text", ""),
        first_seen_at=first_seen_at,
        origin_name=payload.get("origin"),
        destination_name=payload.get("destination"),
        origin_point=origin_point,
        destination_point=destination_point,
        origin_region=origin_region,
        destination_region=destination_region,
        origin_settlement=payload.get("origin"),
        destination_settlement=payload.get("destination"),
        group_count=int(payload.get("group_count") or 1),
        status_label=payload.get("status_label"),
        # Target-recognition detail (absent when talking to an older server).
        target_status=payload.get("target_status") or "not_stated",
        target_text=payload.get("target_text"),
        target_candidates=list(payload.get("target_candidates") or []),
        waypoints=list(payload.get("waypoints") or []),
        missile_class=str(payload.get("missile_class") or ""),
    )
