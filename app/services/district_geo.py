"""Districts (raions) as geographic units: catalogue, point lookup and distances.

Data actually available (verified, see ``docs/ORANGE_WARNINGS.md``)
-------------------------------------------------------------------
* ``app.data.oblast_districts.DISTRICT_RINGS``: 136 post-2020 raion polygons for 25 oblasts (slawomirmatuszak/
  ukrainian_geodata, CC BY 4.0), SIMPLIFIED (Douglas-Peucker 0.6 viewBox units, roughly 1-2 km): good for "which
  district is this settlement in" away from a border, not survey-grade at a border.
* Kyiv City and Sevastopol have NO raion polygons. Each is treated as a single unit of its own whose geometry is
  its oblast-level outline from ``REGION_RINGS`` (the city IS the district). Nothing is invented for them.
* Settlements (``ua_label_settlements.tsv.gz``) carry coordinates but NO raion code, so a settlement is placed in a
  district by testing its coordinates against the polygons, never by name.

Everything here is geometry in the map's viewBox space with distances converted to kilometres through lat/lon
(haversine); it knows nothing about threats, notifications or the UI.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from app.data.oblast_districts import DISTRICT_RINGS
from app.models.alert_models import Region
from app.ukraine_geo import REGION_RINGS, _point_in_ring, bearing_and_distance_km, unproject_to_lat_lon

Point = tuple[float, float]
Rings = list[list[Point]]

#: Regions that are a single unit (no raions): the unit is the whole outline.
CITY_UNITS: tuple[Region, ...] = (Region.KYIV_CITY, Region.SEVASTOPOL)


@dataclass(frozen=True, slots=True)
class DistrictRef:
    """One district-level unit: a raion of an oblast, or Kyiv City / Sevastopol as a whole."""

    region: Region
    name: str

    @property
    def key(self) -> str:
        """Stable storage key, ``"<oblast>|<district>"``."""
        return f"{self.region.value}|{self.name}"

    @property
    def is_city_unit(self) -> bool:
        return self.region in CITY_UNITS

    @property
    def label_uk(self) -> str:
        return self.name if self.is_city_unit else f"{self.name} ({self.region.value})"


def all_districts() -> list[DistrictRef]:
    """Every selectable unit: all raions (136) plus Kyiv City and Sevastopol, sorted by oblast then name."""
    units = [DistrictRef(region, name) for region, districts in DISTRICT_RINGS.items() for name in districts]
    units.extend(DistrictRef(region, region.value) for region in CITY_UNITS)
    return sorted(units, key=lambda u: (u.region.value, u.name))


@lru_cache(maxsize=1)
def _by_key() -> dict[str, DistrictRef]:
    return {unit.key: unit for unit in all_districts()}


def district_from_key(key: object) -> Optional[DistrictRef]:
    """The unit stored under ``key``, or ``None`` for anything that is not exactly a known unit."""
    return _by_key().get(key) if isinstance(key, str) else None


def districts_of(region: Region) -> list[DistrictRef]:
    return [u for u in all_districts() if u.region == region]


def rings_of(unit: DistrictRef) -> Rings:
    """The outline of ``unit`` in viewBox units."""
    if unit.is_city_unit:
        return REGION_RINGS.get(unit.region, [])
    return DISTRICT_RINGS.get(unit.region, {}).get(unit.name, [])


def region_rings(region: Region) -> Rings:
    return REGION_RINGS.get(region, [])


# --------------------------------------------------------------------------------------------- geometry

def _km_between(a: Point, b: Point) -> float:
    return bearing_and_distance_km(unproject_to_lat_lon(a), unproject_to_lat_lon(b))[1]


def _bbox(rings: Rings) -> tuple[float, float, float, float]:
    xs = [p[0] for ring in rings for p in ring]
    ys = [p[1] for ring in rings for p in ring]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, 0.0, 0.0)


@lru_cache(maxsize=1)
def _km_per_unit() -> float:
    """Kilometres per viewBox unit near the middle of Ukraine (only used to skip far-away polygons cheaply)."""
    return _km_between((380.0, 250.0), (381.0, 250.0))


def _nearest_on_segment(p: Point, a: Point, b: Point) -> Point:
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == 0.0 and dy == 0.0:
        return a
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)))
    return (a[0] + t * dx, a[1] + t * dy)


def inside(point: Point, rings: Rings) -> bool:
    return any(_point_in_ring(point, ring) for ring in rings if len(ring) >= 3)


def distance_to_rings_km(point: Point, rings: Rings, limit_km: float = math.inf) -> float:
    """0 if ``point`` is inside, else the distance (km) to the nearest outline edge.

    ``limit_km`` is an early-out: if the outline's bounding box alone is farther than that, ``inf`` is returned
    without scanning the edges (the exact value is then irrelevant to the caller).
    """
    if not rings:
        return math.inf
    if inside(point, rings):
        return 0.0
    min_x, min_y, max_x, max_y = _bbox(rings)
    gap = math.hypot(max(min_x - point[0], 0.0, point[0] - max_x), max(min_y - point[1], 0.0, point[1] - max_y))
    if gap * _km_per_unit() * 0.8 > limit_km:      # 0.8: the km/unit scale varies ~10 % across the country
        return math.inf
    best = math.inf
    best_point = point
    for ring in rings:
        previous = ring[-1]
        for current in ring:
            q = _nearest_on_segment(point, previous, current)
            d = math.hypot(point[0] - q[0], point[1] - q[1])
            if d < best:
                best, best_point = d, q
            previous = current
    return _km_between(point, best_point)


def geodesic_distance_km(point: Point, rings: Rings) -> float:
    """0 if inside, else kilometres from ``point`` to the nearest point of the outline, chosen in a local frame.

    Unlike :func:`distance_to_rings_km` (nearest edge picked in map units, whose east-west scale is fixed at the
    country's mean latitude), the nearest point is found in kilometres centred on ``point``; the result is the
    great-circle distance to it. Accuracy is limited by the outlines themselves (simplified by about 1-2 km).
    """
    if not rings:
        return math.inf
    if inside(point, rings):
        return 0.0
    lat0, lon0 = unproject_to_lat_lon(point)
    k = math.cos(math.radians(lat0))

    def local(p: Point) -> Point:
        lat, lon = unproject_to_lat_lon(p)
        return (lon - lon0) * k, lat - lat0

    best, nearest = math.inf, (0.0, 0.0)
    for ring in rings:
        previous = local(ring[-1])
        for vertex in ring:
            current = local(vertex)
            q = _nearest_on_segment((0.0, 0.0), previous, current)
            d = math.hypot(*q)
            if d < best:
                best, nearest = d, q
            previous = current
    return bearing_and_distance_km((lat0, lon0), (lat0 + nearest[1], lon0 + nearest[0] / k))[1]


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(p1: Point, p2: Point, q1: Point, q2: Point) -> bool:
    d1, d2 = _orientation(q1, q2, p1), _orientation(q1, q2, p2)
    d3, d4 = _orientation(p1, p2, q1), _orientation(p1, p2, q2)
    return (d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0)


def segment_distance_to_rings_km(a: Point, b: Point, rings: Rings, limit_km: float = math.inf) -> float:
    """0 if the segment a-b starts/ends inside or crosses the outline, else its closest approach (km).

    ``limit_km`` is an early-out hint: a result larger than it only means "farther than the limit" (it may be ``inf``
    or the exact distance), so callers compare against the limit and never rely on the value beyond it.

    A SEGMENT is only ever the straight line between two places a report itself named (origin and target); it is
    not a predicted flight path.
    """
    if not rings:
        return math.inf
    if inside(a, rings) or inside(b, rings):
        return 0.0
    min_x, min_y, max_x, max_y = _bbox(rings)
    gap = math.hypot(max(min_x - max(a[0], b[0]), min(a[0], b[0]) - max_x, 0.0),
                     max(min_y - max(a[1], b[1]), min(a[1], b[1]) - max_y, 0.0))
    if gap * _km_per_unit() * 0.8 > limit_km:     # the segment's box is too far from the outline to matter
        return math.inf
    for ring in rings:
        previous = ring[-1]
        for current in ring:
            if _segments_intersect(a, b, previous, current):
                return 0.0
            previous = current
    best = min(distance_to_rings_km(a, rings, limit_km), distance_to_rings_km(b, rings, limit_km))
    for ring in rings:
        for vertex in ring:
            q = _nearest_on_segment(vertex, a, b)
            if math.hypot(vertex[0] - q[0], vertex[1] - q[1]) * _km_per_unit() * 1.2 < best:
                best = min(best, _km_between(vertex, q))
    return best


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a map point is: its oblast, its district, and how sure the district is."""

    region: Optional[Region]
    district: Optional[DistrictRef]
    #: Distance from the point to the nearest edge of its district (km); small = near a border = less certain.
    margin_km: float

    @property
    def near_border(self) -> bool:
        return self.district is not None and self.margin_km < BORDER_UNCERTAINTY_KM


#: The district outlines are simplified by roughly this much, so a point closer than this to a district edge could
#: belong to the neighbour: such a placement is reported as ``near_border`` and callers treat it as uncertain.
BORDER_UNCERTAINTY_KM = 3.0


def locate(point: Point) -> Placement:
    """The oblast and district containing ``point`` (viewBox units). Never guesses: no polygon, no district."""
    from app.ukraine_geo import region_at_point

    # Kyiv City's outline lies INSIDE Kyiv Oblast's polygon, so the generic oblast lookup would call a point in the
    # city "Kyiv Oblast". The city units are therefore tested first (the shared ``region_at_point`` is untouched).
    for city in CITY_UNITS:
        if inside(point, REGION_RINGS.get(city, [])):
            unit = DistrictRef(city, city.value)
            return Placement(city, unit, _edge_distance(point, rings_of(unit)))
    region = region_at_point(point)
    if region is None:
        return Placement(None, None, math.inf)
    for name, rings in DISTRICT_RINGS.get(region, {}).items():
        if inside(point, rings):
            return Placement(region, DistrictRef(region, name), _edge_distance(point, rings))
    return Placement(region, None, math.inf)


def _edge_distance(point: Point, rings: Rings) -> float:
    """Distance (km) from an INSIDE point to the nearest edge of ``rings``."""
    best, best_point = math.inf, point
    for ring in rings:
        previous = ring[-1]
        for current in ring:
            q = _nearest_on_segment(point, previous, current)
            d = math.hypot(point[0] - q[0], point[1] - q[1])
            if d < best:
                best, best_point = d, q
            previous = current
    return _km_between(point, best_point) if best < math.inf else math.inf
