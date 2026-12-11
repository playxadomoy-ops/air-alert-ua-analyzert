"""Choose and place Ukrainian settlement labels for the movement map. Pure functions, no Flet.

The point of this module: when a UAV route is shown, the user should read which settlements it passes near without
zooming in excessively. Two mechanisms do that:

1. **Route labels** (:func:`corridor_settlements`): for every displayed route, the settlements within a few km of the
   route line are offered for labelling whatever the zoom, spread along the route and preferring cities and towns.
   The route's own origin/destination names are always drawn. The other route settlements are placed in priority
   order wherever there is free space, so a short route shows all of them, and a long route on a small screen shows
   the most important ones and gains the rest as the user zooms in. They are never drawn on top of each other.
2. **Background labels** (:func:`select_labels`): other settlements fill the free space, with density controlled by
   zoom so the map never turns into clutter: cities always, towns and curated places from a mid zoom, ordinary villages
   only when zoomed in. Labels are placed greedily by priority and never overlap each other, a movement icon, or an
   already placed label; at most ``max_labels`` are drawn per view.

Nothing is invented: names and coordinates come from the bundled dataset (``app.data.map_data``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from app.data.map_data import Settlement, SettlementIndex
from app.ui.components.label_layout import estimate_text_width

#: Route corridor: settlements this close to a route line count as "passed near".
CORRIDOR_KM = 6.0
#: At most this many settlements are labelled per route, at least this far apart along it.
CORRIDOR_LIMIT = 10
CORRIDOR_MIN_GAP_KM = 10.0

#: Zoom-dependent density: a category is eligible when the view is at least this fine (km per pixel).
TOWN_MAX_KM_PER_PX = 1.5
CURATED_VILLAGE_MAX_KM_PER_PX = 1.5
VILLAGE_MAX_KM_PER_PX = 0.45
DEFAULT_MAX_LABELS = 60

LABEL_PAD_X = 4.0
LABEL_PAD_Y = 2.0
DOT_GAP = 5.0


@dataclass(frozen=True, slots=True)
class Rect:
    left: float
    top: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.left + self.width

    @property
    def bottom(self) -> float:
        return self.top + self.height

    def intersects(self, other: "Rect") -> bool:
        return not (self.right <= other.left or other.right <= self.left
                    or self.bottom <= other.top or other.bottom <= self.top)


@dataclass(frozen=True, slots=True)
class ForcedLabel:
    """A label that must be drawn (route endpoint / settlement on a route). ``x``/``y`` are pixel coordinates."""
    text: str
    x: float
    y: float
    kind: str  # "endpoint" (always drawn) | "route" (drawn where there is free space)


@dataclass(frozen=True, slots=True)
class PlacedLabel:
    text: str
    x: float          # the settlement's dot, in pixels
    y: float
    rect: Rect        # where the text box goes
    kind: str         # "endpoint" | "route" | "city" | "town" | "village"


def _eligible(settlement: Settlement, km_per_pixel: float) -> bool:
    if settlement.category == "M":
        return True
    if settlement.category == "X":
        return km_per_pixel <= TOWN_MAX_KM_PER_PX
    if settlement.rank < 999:
        return km_per_pixel <= CURATED_VILLAGE_MAX_KM_PER_PX
    return km_per_pixel <= VILLAGE_MAX_KM_PER_PX


_KIND = {"M": "city", "X": "town", "C": "village"}


def _candidate_rects(x: float, y: float, w: float, h: float, obstacles: Sequence[Rect] = ()) -> list[Rect]:
    """Where a label may go relative to its dot: right, left, above, below (in that order of preference).

    When the dot sits under an obstacle (a movement icon), each direction's gap grows just enough to clear that
    obstacle's nearest edge, so the label ends up right next to the icon instead of on top of it.
    """
    right = left = above = below = DOT_GAP
    for r in obstacles:
        if r.left <= x <= r.right and r.top <= y <= r.bottom:
            right = max(right, r.right - x + 2.0)
            left = max(left, x - r.left + 2.0)
            above = max(above, y - r.top + 2.0)
            below = max(below, r.bottom - y + 2.0)
    return [
        Rect(x + right, y - h / 2, w, h),
        Rect(x - left - w, y - h / 2, w, h),
        Rect(x - w / 2, y - above - h, w, h),
        Rect(x - w / 2, y + below, w, h),
    ]


def _inside(rect: Rect, width: float, height: float, origin: tuple[float, float] = (0.0, 0.0)) -> bool:
    """``rect`` lies within the ``width`` x ``height`` area whose top-left corner is ``origin`` (1 px inset)."""
    ox, oy = origin
    return (rect.left >= ox + 1 and rect.top >= oy + 1
            and rect.right <= ox + width - 1 and rect.bottom <= oy + height - 1)


def prepare_candidates(
    candidates: Sequence[tuple[Settlement, float, float]], km_per_pixel: float
) -> list[tuple[Settlement, float, float]]:
    """Keep the settlements eligible at this zoom and sort them by importance, once.

    The result depends only on the view, so the map caches it and passes it to :func:`select_labels` with
    ``prepared=True`` instead of repeating the filter and sort (~30k settlements) every time a threat moves.
    """
    return sorted((c for c in candidates if _eligible(c[0], km_per_pixel)), key=lambda c: c[0].sort_key)


def select_labels(
    candidates: Sequence[tuple[Settlement, float, float]],
    km_per_pixel: float,
    width: float,
    height: float,
    font: float,
    forced: Sequence[ForcedLabel] = (),
    obstacles: Sequence[Rect] = (),
    max_labels: int = DEFAULT_MAX_LABELS,
    prepared: bool = False,
    origin: tuple[float, float] = (0.0, 0.0),
) -> list[PlacedLabel]:
    """Place ``forced`` labels first, then as many eligible ``candidates`` as fit without overlap.

    Labels are kept inside the ``width`` x ``height`` area whose top-left corner is ``origin`` (default: the pixel
    origin). The map passes its visible window here, so labels stay fully readable even though more is drawn around it.

    ``candidates`` are ``(settlement, pixel_x, pixel_y)`` for settlements already projected into the view.
    With ``prepared=True`` they were already filtered and sorted by :func:`prepare_candidates` (same result, faster).
    """
    taken: list[Rect] = list(obstacles)
    placed: list[PlacedLabel] = []
    h = font + 2 * LABEL_PAD_Y
    seen_forced: set[str] = set()

    for item in forced:
        key = item.text.casefold()
        if key in seen_forced:
            continue
        seen_forced.add(key)
        w = estimate_text_width(item.text, font) + 2 * LABEL_PAD_X
        options = _candidate_rects(item.x, item.y, w, h, obstacles)
        chosen = next((r for r in options if _inside(r, width, height, origin) and not any(r.intersects(t) for t in taken)), None)
        if chosen is None:
            if item.kind != "endpoint":
                continue  # a route label that has no free spot is left out (it appears when zoomed in)
            # an endpoint is always drawn: take the first spot that stays on the map
            chosen = next((r for r in options if _inside(r, width, height, origin)), options[0])
        taken.append(chosen)
        placed.append(PlacedLabel(item.text, item.x, item.y, chosen, item.kind))

    ordered = candidates if prepared else sorted(
        (c for c in candidates if _eligible(c[0], km_per_pixel)),
        key=lambda c: c[0].sort_key,
    )
    for settlement, x, y in ordered:
        if len(placed) >= max_labels:
            break
        if not (origin[0] <= x <= origin[0] + width and origin[1] <= y <= origin[1] + height):
            continue
        if settlement.name.casefold() in seen_forced:
            continue
        w = estimate_text_width(settlement.name, font) + 2 * LABEL_PAD_X
        for rect in _candidate_rects(x, y, w, h, obstacles):
            if _inside(rect, width, height, origin) and not any(rect.intersects(t) for t in taken):
                taken.append(rect)
                placed.append(PlacedLabel(settlement.name, x, y, rect, _KIND.get(settlement.category, "village")))
                break
    return placed


# --- Route corridor ---------------------------------------------------------

def _local_km(lat0: float, lat: float, lon: float, lat_ref: float, lon_ref: float) -> tuple[float, float]:
    return ((lon - lon_ref) * 111.320 * math.cos(math.radians(lat0)), (lat - lat_ref) * 110.574)


def corridor_settlements(
    index: SettlementIndex,
    start: tuple[float, float],
    end: tuple[float, float],
    max_km: float = CORRIDOR_KM,
    limit: int = CORRIDOR_LIMIT,
    min_gap_km: float = CORRIDOR_MIN_GAP_KM,
) -> list[Settlement]:
    """Settlements within ``max_km`` of the segment ``start -> end`` (lat, lon), best ``limit`` of them spread along it.

    Priority is the same as for labels (curated, city, town, village). A settlement is skipped when a better one is
    already chosen closer than ``min_gap_km`` along the route, so the labels are spread out rather than bunched. The
    result is ordered from start to end.
    """
    lat_pad = max_km / 110.0 + 0.01
    lon_pad = max_km / (111.0 * max(0.2, math.cos(math.radians((start[0] + end[0]) / 2)))) + 0.01
    near = index.in_bounds(min(start[0], end[0]) - lat_pad, max(start[0], end[0]) + lat_pad,
                           min(start[1], end[1]) - lon_pad, max(start[1], end[1]) + lon_pad)
    lat0 = (start[0] + end[0]) / 2
    ax, ay = 0.0, 0.0
    bx, by = _local_km(lat0, end[0], end[1], start[0], start[1])
    seg_len2 = bx * bx + by * by
    seg_len = math.sqrt(seg_len2)
    found: list[tuple[Settlement, float]] = []
    for s in near:
        px, py = _local_km(lat0, s.lat, s.lon, start[0], start[1])
        t = 0.0 if seg_len2 == 0 else max(0.0, min(1.0, ((px - ax) * bx + (py - ay) * by) / seg_len2))
        dist = math.hypot(px - (ax + t * bx), py - (ay + t * by))
        if dist <= max_km:
            found.append((s, t * seg_len))
    found.sort(key=lambda it: it[0].sort_key)
    chosen: list[tuple[Settlement, float]] = []
    for s, along in found:
        if len(chosen) >= limit:
            break
        if all(abs(along - other) >= min_gap_km for _, other in chosen):
            chosen.append((s, along))
    chosen.sort(key=lambda it: it[1])
    return [s for s, _ in chosen]


def leader_end(label: PlacedLabel) -> Optional[tuple[float, float]]:
    """Where a thin leader line from the dot should end on the label box, or ``None`` if the label is close enough
    to its dot not to need one (it is when the dot was under a movement icon and the label had to move aside)."""
    r = label.rect
    ex = max(r.left, min(label.x, r.right))
    ey = max(r.top, min(label.y, r.bottom))
    return (ex, ey) if math.hypot(ex - label.x, ey - label.y) > DOT_GAP + 6.0 else None
