"""User preferences of the optional ORANGE early-warning level ("Помаранчевий рівень — загроза наближається").

Orange is an INFORMATIONAL early warning, not an official air-raid alert. Everything here is separate from the
official alert settings: nothing in this module can switch off, delay or change a red alert or any other mandatory
safety notification (those never read these preferences).

Validation follows ``UiPrefs``: every stored field is checked on its own; a wrong type or an unknown district falls
back to that field's default and never raises or affects the other fields.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any

from app.services.district_geo import district_from_key


def _flag(value: Any, default: bool) -> bool:
    """``value`` if it is a real bool, else ``default`` (a stored ``"yes"`` or ``1`` is damage, not a choice)."""
    return value if isinstance(value, bool) else default


#: User-selectable reaction distances (km). 0 = "standard": the built-in radii and rules, unchanged.
DISTANCE_CHOICES_KM: tuple[int, ...] = (10, 20, 30, 50, 75, 100)


def _distance(value: Any) -> int:
    return value if type(value) is int and value in DISTANCE_CHOICES_KM else 0


@dataclass(frozen=True, slots=True)
class OrangePrefs:
    """Persisted Orange-warning preferences. Immutable: change one with :func:`dataclasses.replace`."""

    #: Master switch of the whole Orange level. OFF by default: it is opt-in.
    enabled: bool = False
    #: "Threat detected nearby" (near the selected district, or near the selected oblast).
    nearby: bool = True
    #: "Threat moving toward the selected district" (only with a route that supports it).
    toward_district: bool = True
    #: "Threat moving toward the selected oblast" (only with a route that supports it).
    toward_oblast: bool = True
    #: Delivery: an on-screen notification (and the Home banner).
    push: bool = True
    #: Delivery: a spoken announcement. Needs a speech engine this build does not bundle (see docs).
    voice: bool = False
    #: Delivery: a sound/vibration cue.
    sound: bool = True
    #: ``DistrictRef.key`` of the user's district, or ``""`` (none chosen: only oblast-level warnings).
    district_key: str = ""
    #: Further districts to be warned about (``DistrictRef.key``). Oblasts are NOT stored here: they are the one
    #: shared selection ``AppSettings.watched_regions``.
    district_keys: tuple[str, ...] = ()
    #: Reaction distance to the selected district / oblast BOUNDARY, one of ``DISTANCE_CHOICES_KM``; 0 = standard.
    distance_km: int = 0

    @property
    def all_district_keys(self) -> tuple[str, ...]:
        """Every selected district: the user's own first, then the others, without duplicates."""
        return tuple(dict.fromkeys(k for k in (self.district_key, *self.district_keys) if k))

    @property
    def is_default(self) -> bool:
        return self == OrangePrefs()

    @property
    def active_kinds(self) -> tuple[str, ...]:
        """Which warning types are on (empty when Orange is off)."""
        if not self.enabled:
            return ()
        return tuple(name for name, on in (("nearby", self.nearby), ("toward_district", self.toward_district),
                                           ("toward_oblast", self.toward_oblast)) if on)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @staticmethod
    def from_dict(data: Any) -> "OrangePrefs":
        """Rebuild from stored data, replacing each invalid field (or the whole blob) with its default."""
        if not isinstance(data, dict):
            return OrangePrefs()
        d = OrangePrefs()
        key = data.get("district_key", "")
        stored = data.get("district_keys")          # absent in settings saved by an older build
        keys = tuple(dict.fromkeys(k for k in stored if district_from_key(k) is not None)) \
            if isinstance(stored, (list, tuple)) else ()
        return OrangePrefs(
            enabled=_flag(data.get("enabled"), d.enabled),
            nearby=_flag(data.get("nearby"), d.nearby),
            toward_district=_flag(data.get("toward_district"), d.toward_district),
            toward_oblast=_flag(data.get("toward_oblast"), d.toward_oblast),
            push=_flag(data.get("push"), d.push),
            voice=_flag(data.get("voice"), d.voice),
            sound=_flag(data.get("sound"), d.sound),
            district_key=key if district_from_key(key) is not None else "",
            district_keys=keys,
            distance_km=_distance(data.get("distance_km")),
        )
