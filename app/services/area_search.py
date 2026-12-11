"""Search over oblasts and districts by (partial) Ukrainian name. No Flet."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.models.alert_models import Region
from app.services import district_geo as geo

_APOSTROPHES = str.maketrans({c: "'" for c in "’ʼ‘`´"})


@dataclass(frozen=True, slots=True)
class Area:
    """One search result: an oblast-level entry (``district is None``) or a raion."""

    region: Region
    district: Optional[geo.DistrictRef] = None

    @property
    def label_uk(self) -> str:
        if self.district is not None:
            return f"Район · {self.district.label_uk}"
        kind = "Місто" if self.region in geo.CITY_UNITS else "Область"
        return f"{kind} · {self.region.value}"


def raions() -> list[geo.DistrictRef]:
    """Selectable districts. Kyiv City and Sevastopol are left out: their oblast-level entry is the whole city."""
    return [u for u in geo.all_districts() if not u.is_city_unit]


def _normal(text: str) -> str:
    return " ".join(text.translate(_APOSTROPHES).casefold().split())


def search(query: str) -> list[Area]:
    """Entries whose own name contains every word of ``query``; oblasts first. Empty query: nothing."""
    words = _normal(query).split()
    if not words:
        return []

    def matches(name: str) -> bool:
        name = _normal(name)
        return all(word in name for word in words)

    found = [Area(r) for r in Region if matches(r.value)]
    return found + [Area(u.region, u) for u in raions() if matches(u.name)]
