"""
Map for the "Рух загроз" (threat movement) tab.

Draws the same real Ukraine geometry as the main map (``app.ukraine_geo``),
but statically colored (this map does not show alert status) with an
overlay of the currently active :class:`ThreatMovement` entries:

  * If a movement has BOTH an origin and a destination explicitly stated
    in its source message, a dashed line + arrowhead is drawn between
    them and a threat-type icon sits at the midpoint, rotated to point
    along the direction of travel.
  * If only one place is known, the icon sits at that single point with
    no arrow/rotation (per spec: never draw an arrow, and never invent a
    direction, unless the direction is explicit) -- it's drawn pointing
    north (up) as a neutral default orientation.
  * If no place at all could be resolved from the message, nothing is
    drawn on the map for it (it still appears in the side list).

Rendering mirrors ``UkraineMap``'s approach: the base map, arrows, AND
(unlike the previous emoji-based version) the threat icons themselves
are all native ``flet.canvas`` shapes (``Path``/``Line``/``Circle``) --
small hand-drawn vector glyphs per threat category (UAV/Shahed, cruise
missile, ballistic missile, aircraft), not emoji text and not raster/SVG
image assets. This keeps the same "no Flutter SVG/image-decoding
dependency, no asset files" property ``UkraineMap`` already relies on
for Android reliability, while additionally allowing each icon to be
precisely rotated to its movement's bearing (computing a rotated polygon
in Python is trivial; rotating an emoji glyph or a static image is not,
in Flet 0.28.3). Since icons no longer are individual tappable widgets,
tapping one is resolved the same way region taps already are: hit-test
math against the tap's pixel position, tried against tracked icon
positions before falling back to region hit-testing (see
``_handle_map_tap_up``). Place-name pin labels stay real ``ft.Text``
controls layered in a ``ft.Stack`` on top, unchanged.

Two views
---------
The map normally shows the selected oblast(s) (``set_selected_regions``). A small
"two opposite arrows" button in the card header switches to a whole-Ukraine
overview (:meth:`set_overview`): the same movements, drawn on the full country at
twice the fit-to-width size inside a viewport that scrolls in both directions, so
the user can pan around it. The switch is display-only: it never touches
``_selected_regions`` (or the persisted notification regions / primary oblast), and
switching back recomputes the selected-region view from that unchanged selection,
so it comes back exactly as it was.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Optional, Union

import flet as ft
import flet.canvas as canvas

from app.data import map_data
from app.data.map_data import load_roads, load_settlements
from app.data.oblast_districts import DISTRICT_RINGS
from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.ui_prefs import UiPrefs
from app.ui.components.ukraine_map import _polygon_centroid, _ring_area
from app.ui.components.icon_sizing import (
    CRUISE_MULTIPLIER,
    SHAHED_MULTIPLIER,
    display_factor,
    map_icon_px,
    tap_radius_px,
)
from app.ui.components.label_layout import estimate_text_width, place_labels, scaled_icon_factor
from app.ui.components.map_gesture import MAX_GESTURE_SCALE, min_covering_factor, overscan_margin
from app.ui.components.map_projection import (
    TILE_SIZE,
    AffineProjection,
    MercatorProjection,
    clamp_center,
    lon_lat_to_world,
    max_zoom_steps,
    world_to_lon_lat,
)
from app.ui.components.settlement_labels import (
    LABEL_PAD_X,
    LABEL_PAD_Y,
    ForcedLabel,
    Rect,
    corridor_settlements,
    leader_end,
    prepare_candidates,
    select_labels,
)
from app.ui.components.tile_layer import (
    EOX_S2_CLOUDLESS_2016,
    TileSource,
    base_tile_zoom,
    probe_tile_url,
    tile_rect,
    visible_tiles,
)
from app.ui.components.ukraine_map import OnDistrictTapped, OnRegionTapped
from app.ui.icon_assets import icon_for_movement, missile_subtype
from app.ui.text_scale import scaled_size
from app.ui.theme import colors as theme
from app.ui.theme.colors import CARD_PADDING, PAGE_PADDING
from app.ukraine_geo import (
    REGION_RINGS,
    VIEWBOX_HEIGHT,
    VIEWBOX_WIDTH,
    district_at_point,
    region_at_point,
    regions_bounding_box,
    unproject_to_lat_lon,
)

OnMovementTapped = Callable[[ThreatMovement], None]

_MAP_ASPECT_RATIO = VIEWBOX_WIDTH / VIEWBOX_HEIGHT
_MIN_RENDER_WIDTH = 240.0
_MAX_RENDER_HEIGHT = 640.0
#: Extra breathing room around a cropped selection's bounding box (as a
#: fraction of its width/height) so the oblast's own border isn't drawn
#: flush against the card's edge.
_CROP_MARGIN_RATIO = 0.10
_TRANSPARENT = "#00000000"
_FRAME_BG = "#0B0F17"
#: Below this many doublings the map counts as "at its default zoom" (page scroll/swipe stay with the page).
_ZOOM_EPS = 0.05
#: One press of the +/- buttons is one doubling.
_BUTTON_ZOOM_STEP = 1.0
#: Pause after the fingers lift before the real redraw.
_COMMIT_DELAY_S = 0.15
#: Longer after a zoom: people lift and pinch again, and a redraw + viewer reset landing under that next pinch
#: makes it jump (Flutter keeps the scale it had when the pinch began).
_PINCH_COMMIT_DELAY_S = 0.35
#: Do not re-check an unreachable tile server more often than this unless the user asks.
_PROBE_MIN_INTERVAL_S = 20.0
#: A server that answered is not asked again on every tab switch / full-screen open.
_PROBE_OK_INTERVAL_S = 300.0
#: Routes whose nearby settlements are remembered (least recently used are dropped first).
_CORRIDOR_CACHE_SIZE = 256
_SETTLEMENT_FONT = 10.5
_MAX_FORCED_LABELS = 36
#: District (raion) names appear only when strongly zoomed in: at this map scale or finer (about 4x the default
#: full-screen phone view). Their opacity grows from the first value to the second as the zoom deepens.
DISTRICT_LABEL_MAX_KM_PER_PX = 1.0
DISTRICT_LABEL_FULL_KM_PER_PX = 0.6
_DISTRICT_LABEL_OPACITY = (0.55, 0.95)
_DISTRICT_LABEL_FONT = 10.0
#: Background settlement labels: about one per this many square pixels of map, within these limits. This is what
#: keeps a small phone map readable; route labels are extra and are never dropped by it.
_LABEL_AREA_PX2 = 7000.0
_MIN_BACKGROUND_LABELS = 8
_MAX_BACKGROUND_LABELS = 40
_LABEL_ATTRIBUTION = "Населені пункти: © OpenStreetMap contributors (ODbL), КАТОТТГ"
#: Compact credit kept visible in the map corner while OpenStreetMap-derived labels are shown (OSMF safe harbour:
#: a corner credit, with the full licence text one tap away behind the (i) button).
_OSM_SHORT = "© OpenStreetMap"
_OSM_COPYRIGHT_URL = "https://www.openstreetmap.org/copyright"
_ODBL_URL = "https://opendatacommons.org/licenses/odbl/1-0/"
_CREDITS_FONT = 8.0
_CREDITS_BUTTON = 24.0
#: Main roads: classes appear as the view gets finer (km per pixel).
_ROAD_SECONDARY_MAX_KM_PX = 3.0
_ROAD_OTHER_MAX_KM_PX = 1.2
_ROAD_COLOR = "#4A5878"
_ROAD_COLOR_MAJOR = "#7B8BB0"
#: kind -> (colour, weight, dot radius, font size)
_LABEL_STYLE: dict[str, tuple[str, ft.FontWeight, float, float]] = {
    "endpoint": ("#FFFFFF", ft.FontWeight.W_700, 3.4, 10.5),
    "route": ("#BAE6FD", ft.FontWeight.W_700, 3.2, 10.5),
    "city": ("#E5E9F2", ft.FontWeight.W_600, 3.0, 10.0),
    "town": ("#C3CBDB", ft.FontWeight.W_500, 2.4, 9.5),
    "village": ("#9AA5BD", ft.FontWeight.W_400, 1.8, 9.0),
}


class MapMode(str, Enum):
    """How the movement map is drawn."""

    MAP = "map"
    TACTICAL = "tactical"
    SATELLITE = "satellite"


MODE_LABELS = {MapMode.MAP: "Стандартна", MapMode.TACTICAL: "Тактична", MapMode.SATELLITE: "Супутник"}


def movements_signature(movements: list[ThreatMovement]) -> tuple:
    """Everything about the movements that the map draws. Two equal signatures draw identical pictures, so a redraw
    (label layout + a Flet update) for an unchanged list is skipped. Deliberately generous: any field that could
    reach the screen is included, so this can only ever err towards redrawing."""
    return tuple(
        (m.id, m.threat_type, m.origin_point, m.destination_point, tuple(m.position_history), m.group_count,
         m.missile_class, tuple(m.matched_keywords), m.origin_name, m.destination_name, m.origin_settlement,
         m.destination_settlement, m.target_status, m.status_label, m.destroyed_at)
        for m in movements
    )


def _eox_spans(source: TileSource, size: float) -> list[ft.TextSpan]:
    """The imagery credit exactly as the provider asks (name linked, provider linked, data years) plus an age note."""
    link = ft.TextStyle(decoration=ft.TextDecoration.UNDERLINE)
    return [
        ft.TextSpan("Архів 2016-17. "),
        ft.TextSpan("Sentinel-2 cloudless - https://s2maps.eu", url=source.attribution_url, style=link),
        ft.TextSpan(" by "),
        ft.TextSpan("EOX IT Services GmbH", url="https://eox.at", style=link),
        ft.TextSpan(" (Contains modified Copernicus Sentinel data 2016 & 2017)"),
    ]


def _credits_panel_lines(mode: "MapMode", source: TileSource) -> list[tuple[str, Optional[str]]]:
    """``(text, url)`` pieces for the expanded credits panel; only the data this mode actually draws."""
    out: list[tuple[str, Optional[str]]] = []
    if mode in (MapMode.MAP, MapMode.SATELLITE):
        out += [("Назви та розташування населених пунктів: ", None), ("© OpenStreetMap contributors", _OSM_COPYRIGHT_URL),
                (", ліцензія ", None), ("ODbL 1.0", _ODBL_URL),
                ("; назви за реєстром КАТОТТГ (Мінрозвитку України).\n", None)]
        if mode is MapMode.MAP:
            out += [("Головні дороги: Natural Earth (суспільне надбання).\n", None)]
    else:
        out += [("Тактична схема: власна геометрія кордонів областей; сторонніх картографічних даних не показано.\n", None)]
    if mode is MapMode.SATELLITE:
        out += [(f"{source.age_note} Це не поточна картина.\n", None),
                ("Sentinel-2 cloudless - https://s2maps.eu", source.attribution_url), (" by ", None),
                ("EOX IT Services GmbH", "https://eox.at"),
                (" (Contains modified Copernicus Sentinel data 2016 & 2017), ", None),
                ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"), (".\n", None)]
    return out


class _StaticPath(canvas.Path):
    """A ``canvas.Path`` that is JSON-encoded once, not on every ``update()`` of any ancestor.

    Root cause of the laggy map (measured, see tools/bench_map.py): in Flet 0.28.3 ``Path.before_update`` runs
    ``json.dumps`` over the path's elements and paint on EVERY update of any ancestor control, even when nothing
    changed, and only afterwards compares the result with what the client already has. The map's ~300 oblast /
    road / district paths hold tens of thousands of points, so each pinch-preview frame and each threat event
    re-encoded all of that geometry (~20 ms per frame on a desktop CPU; several times that on a phone).

    The map never mutates a path after creating it (a changed view builds new paths), so after the first encode
    the encode step is skipped. Do NOT reuse this class for a path whose ``elements``/``paint`` are edited later.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._encoded_once = False

    def before_update(self) -> None:
        if self._encoded_once:
            return
        fast = _fast_elements_json(self.elements)
        if fast is None:                       # an element type the fast encoder does not know: Flet's own encoder
            super().before_update()
        else:
            # Same two steps as ``canvas.Path.before_update``, but the (large) element list is serialised by a flat
            # string join instead of Flet's recursive enum-walking encoder. Output is byte-identical (see tests).
            super(canvas.Path, self).before_update()
            if self._get_attr("elements") != fast:
                self._set_attr("elements", fast)
            self._set_attr_json("paint", self.paint)
        self._encoded_once = True


_MOVETO, _LINETO, _CLOSE = canvas.Path.MoveTo, canvas.Path.LineTo, canvas.Path.Close


def _fast_elements_json(elements) -> Optional[str]:
    """JSON for a list of ``MoveTo`` / ``LineTo`` / ``Close`` exactly as Flet 0.28.3 encodes it, or ``None``.

    Measured (tools/bench_map.py): Flet's ``EmbedJsonEncoder`` walks every element dict recursively and was ~50-70 %
    of a zoom commit. Floats use ``repr`` like ``json.dumps``; non-finite values are refused (``None`` -> slow path).
    """
    parts: list[str] = []
    add = parts.append
    for e in elements:
        t = type(e)
        if t is _LINETO:
            x, y = e.x, e.y
            add('{"x":%r,"y":%r,"type":"lineto"}' % (x, y))
        elif t is _MOVETO:
            x, y = e.x, e.y
            add('{"x":%r,"y":%r,"type":"moveto"}' % (x, y))
        elif t is _CLOSE:
            add('{"type":"close"}')
        else:
            return None
        if t is not _CLOSE and (x != x or y != y or x in (_INF, -_INF) or y in (_INF, -_INF)
                                or type(x) not in (int, float) or type(y) not in (int, float)):
            return None
        if t is not _CLOSE and getattr(e, "relative", None) is not None:
            return None
    return "[" + ",".join(parts) + "]"


_INF = float("inf")


@dataclass
class _Gesture:
    """One uninterrupted pan/pinch: the viewer scale when it began and the map point (window px, untransformed)
    that is under the fingers."""

    start_scale: float
    ref: tuple[float, float]
    #: The viewer treats the gesture as a pinch from the first update whose scale is not exactly 1 (until then: a pan).
    scaling: bool = False


async def _default_tile_probe(url: str) -> bool:
    """True if ``url`` returns an image (a short GET with a timeout; any failure means unreachable)."""
    try:
        import httpx

        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as client:
            response = await client.get(url)
        return response.status_code == 200 and response.headers.get("content-type", "").startswith("image")
    except Exception:  # noqa: BLE001
        return False


def _ring_elements(
    rings: list[list[tuple[float, float]]], to_pixel: Callable[[tuple[float, float]], tuple[float, float]],
    width: float, height: float,
) -> list[canvas.Path.PathElement]:
    """Path elements for one region's rings under ``to_pixel``; rings entirely outside the window are skipped."""
    elements: list[canvas.Path.PathElement] = []
    for ring in rings:
        if not ring:
            continue
        pts = [to_pixel(p) for p in ring]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if max(xs) < -10 or min(xs) > width + 10 or max(ys) < -10 or min(ys) > height + 10:
            continue
        elements.append(canvas.Path.MoveTo(*pts[0]))
        elements.extend(canvas.Path.LineTo(x, y) for x, y in pts[1:])
        elements.append(canvas.Path.Close())
    return elements


#: Place-name label font size before the user's text-size preference is applied.
_PIN_LABEL_FONT = 10.0
_OVERVIEW_TOOLTIP_OFF = "Показати всю Україну"
_OVERVIEW_TOOLTIP_ON = "Повернутися до обраних областей"
_ARROW_COLOR = "#38BDF8"
_MAP_NEUTRAL_FILL = "#1C2333"
_MAP_STROKE_WIDTH = 1.0
_ARROW_STROKE_WIDTH = 2.5
_ARROWHEAD_LENGTH = 9.0
_ARROWHEAD_ANGLE = math.radians(24)  # slightly sharper/sleeker than a generic triangle

#: "Possible further direction" line beyond a movement's last confirmed
#: point -- a geometric extrapolation of the reported origin->destination
#: bearing, NOT a forecast/prediction of where a real target will
#: actually go. Rendered clearly differently from a confirmed movement
#: (faint, thin, tightly dashed, no solid arrowhead/icon at its tip) so
#: it can never be mistaken for reported data. Only ever drawn for a
#: movement that already has an explicit origin AND destination (see
#: ``_prediction_shapes``) -- never fabricated from a single point.
_PREDICTION_OPACITY = 0.32
_PREDICTION_STROKE_WIDTH = 1.4
_PREDICTION_DASH_PATTERN = [2, 5]
_PREDICTION_LENGTH_RATIO = 0.35  # extrapolate this fraction of the confirmed segment's own length

#: Faded trail connecting a continuation-matched movement's prior
#: reported points (see ThreatMovement.position_history) to its current
#: one -- progressively more transparent for older points, so the most
#: recent prior position reads as "just before now" and earlier ones
#: fade into the background instead of all looking equally significant.
_TRAIL_STROKE_WIDTH = 1.6
_TRAIL_MIN_OPACITY = 0.12
_TRAIL_MAX_OPACITY = 0.4

#: Historical note: this module used to give Kyiv Oblast/Cherkasy an
#: extra-tight crop margin (1.5% vs. the standard 10% below) for
#: permanent settlement dots/labels that have since been removed
#: entirely (see this module's changelog note near
#: _build_static_shapes). That tight margin turned out to be a real bug,
#: not just stale tuning: with almost no margin, a tap even a couple
#: pixels from the rendered card's edge falls outside Kyiv's own
#: (irregular, non-rectangular) polygon and into whichever neighboring
#: oblast's territory happens to poke into that corner/edge -- verified
#: this is exactly what caused "clicking near Kyiv Oblast's border opens
#: Chernihiv/Cherkasy/Zhytomyr/Vinnytsia instead". Every selection now
#: uses the same standard margin.
#: Internal raion ("district") boundary lines, drawn only inside a
#: settlement-special-case oblast -- same purple as that oblast's own
#: focused-mode outline, but thinner/unfilled so it reads as an interior
#: subdivision, not a second oblast border.
_DISTRICT_STROKE_COLOR = theme.REGION_WATCHED_STROKE
_DISTRICT_STROKE_WIDTH = 0.8

# --- Threat-type vector icons -------------------------------------------
# Small hand-drawn glyphs, one or more closed polygon "rings" per icon, in
# local unrotated coordinates centered at (0, 0) with the nose/front
# pointing along +x (angle 0). Rotating by a movement's bearing angle
# (same atan2(dy, dx) convention already used for the arrow in
# _arrow_shapes) aligns the nose with the direction of travel directly,
# no extra offset needed. Replaces the flat ThreatType.icon emoji
# entirely on this map -- see module docstring for why vector shapes
# were chosen over SVG/PNG image assets.

#: UAV / Shahed -- a delta/kite "flying wing" silhouette (Shahed-136 is
#: itself a delta-wing airframe), one ring.
_ICON_RING_UAV: list[tuple[float, float]] = [
    (13.0, 0.0), (-3.0, 8.5), (-8.0, 0.0), (-3.0, -8.5),
]

#: Cruise missile -- slim fuselage + nose cone + small tail fins, one ring.
_ICON_RING_CRUISE: list[tuple[float, float]] = [
    (13.0, 0.0), (5.0, 3.0), (-9.0, 3.0), (-9.0, 6.5),
    (-13.0, 0.0), (-9.0, -6.5), (-9.0, -3.0), (5.0, -3.0),
]

#: Ballistic missile -- same family as cruise but larger, blunter body and
#: bigger fins, so it reads as visibly more severe at a glance.
_ICON_RING_BALLISTIC: list[tuple[float, float]] = [
    (15.0, 0.0), (6.0, 4.5), (-9.0, 4.5), (-9.0, 10.0),
    (-15.0, 0.0), (-9.0, -10.0), (-9.0, -4.5), (6.0, -4.5),
]

#: Aircraft (carrier/bomber) -- three separate rings: fuselage, main
#: swept wings, small tailplane -- read together as a top-down plane
#: silhouette.
_ICON_RINGS_AIRCRAFT: list[list[tuple[float, float]]] = [
    [(14.0, 0.0), (2.0, 2.5), (-12.0, 1.5), (-12.0, -1.5), (2.0, -2.5)],  # fuselage
    [(3.0, 1.5), (0.0, 11.0), (-4.0, 1.5), (-4.0, -1.5), (0.0, -11.0), (3.0, -1.5)],  # wings
    [(-9.0, 0.8), (-12.0, 5.0), (-14.0, 0.8), (-14.0, -0.8), (-12.0, -5.0), (-9.0, -0.8)],  # tailplane
]

#: Keyword stems (already present verbatim in ThreatMovement.matched_keywords,
#: Local alias -- app.ui.icon_assets.missile_subtype is now the single
#: source of truth for this classification (shared by every threat-icon
#: call site, not just the map), imported above.
_missile_subtype = missile_subtype


def _icon_geometry(movement: ThreatMovement) -> tuple[str, list[list[tuple[float, float]]]]:
    """Return (fill_color, rings) for a movement's threat-type icon.

    ``rings`` is now used only for the (rare) fallback described in
    ``app.ui.icon_assets.icon_for_movement`` and for sizing math -- the
    actual on-screen glyph is the real PNG asset from ``assets/icons/``
    (see ``_build_icon_image_controls``), not this vector path.
    """
    if movement.threat_type in (ThreatType.SHAHED, ThreatType.UAV):
        return theme.THREAT_ICON_UAV, [_ICON_RING_UAV]
    if movement.threat_type is ThreatType.AIRCRAFT:
        return theme.THREAT_ICON_AIRCRAFT, _ICON_RINGS_AIRCRAFT
    if movement.threat_type is ThreatType.MISSILE:
        if _missile_subtype(movement) == "ballistic":
            return theme.THREAT_ICON_BALLISTIC, [_ICON_RING_BALLISTIC]
        return theme.THREAT_ICON_CRUISE, [_ICON_RING_CRUISE]
    # ThreatType.UNKNOWN -- threat-related but no specific weapon named.
    return theme.TEXT_MUTED, [_ICON_RING_UAV]


#: Fallback ring radius for a caller that passes no ``icon_px`` to ``_icon_shapes``; the real ring size comes from
#: ``icon_sizing.map_icon_px`` (hard-clamped).
_ICON_TRACK_RING_RADIUS = 17.0
#: Font size for the "×N" grouped-threat badge, before adaptive scaling.
_GROUP_BADGE_FONT_SIZE = 10.0
#: Default heading (pointing straight up/north) for a movement with only
#: one known point -- there is no real direction to rotate to, so this is
#: a neutral, non-invented orientation, never a guessed bearing.
_ICON_DEFAULT_ANGLE = -math.pi / 2
#: Tap radius around an icon: see ``icon_sizing.tap_radius_px`` (scales with the icon, never below finger size).


def _resolve_icon_overlaps(
    anchors: list[tuple[float, float]], min_separation: float, iterations: int = 3,
) -> list[tuple[float, float]]:
    """Nudge icon centers apart when two distinct movements' icons would
    otherwise overlap, via a few passes of simple pairwise separation.

    Purely a cosmetic rendering adjustment -- never changes any stored
    movement data, only where its icon is drawn. Bounded to a few
    relaxation passes over a small list (the number of simultaneously
    tracked movements is always small, capped by the existing time-based
    prune), so this stays cheap even though it's O(n^2) per pass.
    """
    positions = list(anchors)
    count = len(positions)
    for _ in range(iterations):
        moved = False
        for i in range(count):
            for j in range(i + 1, count):
                x1, y1 = positions[i]
                x2, y2 = positions[j]
                dx, dy = x2 - x1, y2 - y1
                dist = math.hypot(dx, dy)
                if dist < min_separation:
                    if dist < 1e-6:
                        dx, dy, dist = 1.0, 0.0, 1.0
                    push = (min_separation - dist) / 2
                    ux, uy = dx / dist, dy / dist
                    positions[i] = (x1 - ux * push, y1 - uy * push)
                    positions[j] = (x2 + ux * push, y2 + uy * push)
                    moved = True
        if not moved:
            break
    return positions


def _icon_shapes(
    movement: ThreatMovement, x: float, y: float, angle: float, scale_factor: float = 1.0,
    icon_px: Optional[float] = None, badge_scale: float = 1.0,
) -> list[canvas.Shape]:
    """Build the track ring + group badge for one movement.

    The threat-type glyph itself is a real PNG image control (see
    ``_build_icon_image_controls``), not drawn here -- this only builds
    the surrounding canvas decoration (radar-style track ring, "×N"
    group badge) that sits in the same spot.

    ``angle`` is accepted for a consistent call signature with the
    image-control builder (same anchor/angle entries feed both) but
    isn't used for anything drawn here -- the ring and badge are
    circular/text elements with no orientation of their own.
    ``scale_factor`` (see ``label_layout.scaled_icon_factor``) keeps
    everything a consistent, legible size across phone and desktop
    render widths instead of a fixed pixel size that looked right only
    on the viewport it was originally tuned against.

    A ``group_count`` > 1 (e.g. "2 шахеди" in one message) draws ONE
    icon with a small "×N" badge rather than N overlapping icons --
    overlapping identical icons at the same reported point would just
    obscure each other and add nothing readable.
    """
    del angle  # see docstring -- kept only for a uniform call signature
    color, _rings = _icon_geometry(movement)
    # The ring hugs the (clamped) icon box; ``icon_px`` is None only for a legacy caller, which keeps the old radius.
    track_radius = icon_px / 2.0 if icon_px is not None else _ICON_TRACK_RING_RADIUS * scale_factor
    shapes: list[canvas.Shape] = [
        canvas.Circle(
            x, y, track_radius,
            paint=ft.Paint(color=ft.Colors.with_opacity(0.45, color), style=ft.PaintingStyle.STROKE, stroke_width=1.0),
        )
    ]

    if movement.group_count > 1:
        badge_font_size = min(_GROUP_BADGE_FONT_SIZE * scale_factor * badge_scale, max(8.0, track_radius * 0.6))
        badge_x = x + track_radius * 0.55
        badge_y = y - track_radius * 0.95
        shapes.append(
            canvas.Circle(
                badge_x, badge_y, badge_font_size * 0.85,
                paint=ft.Paint(color=theme.BACKGROUND, style=ft.PaintingStyle.FILL),
            )
        )
        shapes.append(
            canvas.Circle(
                badge_x, badge_y, badge_font_size * 0.85,
                paint=ft.Paint(color=color, style=ft.PaintingStyle.STROKE, stroke_width=1.0),
            )
        )
        shapes.append(
            canvas.Text(
                badge_x, badge_y,
                f"×{movement.group_count}",
                style=ft.TextStyle(size=badge_font_size, color=color, weight=ft.FontWeight.BOLD),
                text_align=ft.TextAlign.CENTER,
            )
        )
    return shapes


#: Per-threat-type size multiplier on top of the shared base icon size
#: below -- Shahed noticeably larger (it's the most numerous, most
#: reported threat type), cruise missile slightly smaller, ballistic/aircraft
#: at the shared baseline. The product is clamped in ``icon_sizing.map_icon_px``.
_ICON_SIZE_MULTIPLIER: dict[ThreatType, float] = {
    ThreatType.SHAHED: SHAHED_MULTIPLIER,
    ThreatType.UAV: SHAHED_MULTIPLIER,
    ThreatType.MISSILE: 1.0,  # ballistic/cruise distinguished by _missile_subtype below
    ThreatType.AIRCRAFT: 1.0,
    ThreatType.UNKNOWN: 1.0,
}
_CRUISE_MISSILE_SIZE_MULTIPLIER = CRUISE_MULTIPLIER


def _type_multiplier(movement: ThreatMovement) -> float:
    """Relative size of a movement's icon by threat type (cruise missiles are drawn slightly smaller)."""
    if movement.threat_type is ThreatType.MISSILE and _missile_subtype(movement) != "ballistic":
        return _CRUISE_MISSILE_SIZE_MULTIPLIER
    return _ICON_SIZE_MULTIPLIER.get(movement.threat_type, 1.0)


def _icon_image_control(
    movement: ThreatMovement, x: float, y: float, angle: float, size: float,
) -> ft.Control:
    """Build the real SVG threat-type icon as a positioned, rotated ``ft.Image``.

    ``size`` is the final box size in px (already clamped by ``icon_sizing.map_icon_px``).
    ``angle`` is the same atan2(dy, dx) convention as the arrow bearing
    in ``_arrow_shapes`` (0 = pointing along +x/screen-right); the
    source SVGs are drawn nose-right at angle 0 (see
    ``tools/generate_icons.py``), so ``ft.Rotate(angle)`` lines the
    glyph up with the movement's actual reported direction directly,
    with no extra offset. The box is clipped to itself so it can never draw outside its size.
    """
    return ft.Container(
        left=x - size / 2,
        top=y - size / 2,
        width=size,
        height=size,
        rotate=ft.Rotate(angle),
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        content=ft.Image(
            src=icon_for_movement(movement),
            width=size,
            height=size,
            fit=ft.ImageFit.CONTAIN,
            filter_quality=ft.FilterQuality.HIGH,
            gapless_playback=True,      # a changed glyph keeps the old one up until it is decoded (no blank box)
        ),
    )


def _update_icon_control(
    holder: ft.Container, movement: ThreatMovement, x: float, y: float, angle: float, size: float,
) -> None:
    """Move / turn / resize an existing icon control (same arguments as ``_icon_image_control``). Flet sends only the
    properties whose value really changed."""
    holder.left, holder.top, holder.width, holder.height = x - size / 2, y - size / 2, size, size
    holder.rotate = ft.Rotate(angle)
    image = holder.content
    image.src, image.width, image.height = icon_for_movement(movement), size, size


class MovementMap(ft.Container):
    """The map card at the top of the "Рух загроз" tab.

    Three display modes (``set_map_mode``):
      * ``MAP`` ("Карта", the default): the dark tactical map plus oblast borders, main roads, settlement dots and
        Ukrainian settlement labels, with the settlements near every displayed route always labelled;
      * ``TACTICAL`` ("Тактична"): the original map, unchanged (no roads, no settlement labels);
      * ``SATELLITE`` ("Супутник", optional): historical Sentinel-2 imagery on a Web-Mercator tile layer, with
        oblast borders and the same settlement labels on top.

    Selected-oblast crop / whole-Ukraine overview decide the DEFAULT view; on top of that the user can zoom (pinch,
    +/-, moderate limits) and pan, and reset. Zoom/pan, the mode and the overview are display state only: they never
    touch ``_selected_regions`` or anything persisted (notification regions, primary oblast).

    Zoom and pan exist on the full-screen map only; the card has no zoom buttons and no pinch.

    How a gesture works: Flutter's InteractiveViewer moves/scales the drawn surface itself (no Python round trip);
    after the fingers lift, the real projection is recomputed and geometry, labels, icons and tiles rebuilt once.
    """

    def __init__(
        self,
        on_movement_tap: Optional[OnMovementTapped] = None,
        on_region_tap: Optional[OnRegionTapped] = None,
        on_district_tap: Optional[OnDistrictTapped] = None,
        on_overview_changed: Optional[Callable[[bool], None]] = None,
        on_zoom_lock_changed: Optional[Callable[[bool], None]] = None,
        tile_probe: Optional[Callable[[str], Awaitable[bool]]] = None,
        tile_source: TileSource = EOX_S2_CLOUDLESS_2016,
        fullscreen: bool = False,
        on_open_fullscreen: Optional[Callable[[], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
        start_suspended: bool = False,
    ) -> None:
        """Build the map card; callbacks fire for a tapped movement icon / oblast / district.

        ``on_overview_changed(active)``: the whole-Ukraine overview was switched on/off.
        ``on_zoom_lock_changed(locked)``: the map became zoomed in (``True``) or back at its default zoom
        (``False``); the page uses it to hand one-finger drags to the map instead of scrolling/swiping the page.
        ``tile_probe(url)``: coroutine that says whether a tile URL can be fetched (default: an httpx GET).

        ``start_suspended=True`` skips the first draw (the caller will size the map and call ``resume`` once it is
        about to be shown), so a map that is built ahead of time does not draw a throw-away default view first.

        ``fullscreen=True`` builds the dedicated full-screen presentation of the SAME map: no card around it, the
        map fills the viewport given by :meth:`set_viewport`, the controls float over it and ``on_close`` is the
        back button. With ``on_open_fullscreen`` set (the small preview card), a tap on the map opens that page.
        """
        self._on_movement_tap = on_movement_tap
        self._on_region_tap = on_region_tap
        self._on_district_tap = on_district_tap
        self._on_overview_changed = on_overview_changed
        self._on_zoom_lock_changed = on_zoom_lock_changed
        self._fullscreen = bool(fullscreen)
        self._on_open_fullscreen = on_open_fullscreen
        self._on_close = on_close
        #: Pixel size of the full-screen viewport (only used when ``fullscreen``); replaced by ``set_viewport``.
        self._viewport_size: tuple[float, float] = (360.0, 640.0)
        #: Card only: height of the map frame set by the tab's layout (``set_card_height``). ``None`` = the map sizes
        #: itself from the card width (aspect ratio of the country / of the selection), as before.
        self._card_height: Optional[float] = None
        self._element_percent: int = 100
        self._tile_probe = tile_probe or _default_tile_probe
        self._tile_source = tile_source
        self._movements: list[ThreatMovement] = []
        self._selected_regions: set[Region] = set()
        self._page_width: float = 340.0 + (2 * PAGE_PADDING) + (2 * CARD_PADDING)
        self._overview: bool = False
        self._mode: MapMode = MapMode.MAP
        self._movement_icon_percent: int = 100
        self._text_percent: int = 100

        # View state: where the map is looking, independent of the projection in use.
        self._zoom_steps: float = 0.0
        self._center: tuple[float, float] = (48.4, 31.2)
        self._zoom_locked: bool = False
        self._gesture: Optional[_Gesture] = None
        #: Mirror of the client viewer's transform since the last real draw: screen = scale * point + (x, y), window px.
        self._native: tuple[float, float, float] = (1.0, 0.0, 0.0)
        self._viewer_dirty: bool = False
        self._commit_token: int = 0

        # Default-view fit, recomputed by ``_compute_fit``.
        #: The VISIBLE window (viewport). It never changes with zoom, pan or mode; only the screen/selection changes it.
        self._render_width: float = 340.0
        self._render_height: float = 340.0 / _MAP_ASPECT_RATIO
        #: Overscan on every side: everything is DRAWN on a surface of (render + 2 * margin), positioned so the
        #: window shows its centre. The margin is what a pinch/pan preview can slide into view (see ``map_gesture``).
        self._margin: float = 0.0
        self._base_tile_z: int = 0
        self._last_rebase: float = 0.0
        self._fit_scale_affine: float = 1.0
        self._fit_scale_mercator: float = 1.0
        self._default_center_affine: tuple[float, float] = self._center
        self._default_center_mercator: tuple[float, float] = self._center
        self._projection: Union[AffineProjection, MercatorProjection] = AffineProjection(0.0, 0.0, 1.0)
        #: Pixels per viewBox unit of the current view (what icon sizing and stroke scaling use).
        self._scale: float = 1.0
        self._icon_scale_factor: float = 1.0
        #: Satellite tile controls currently on screen, by image URL (see _build_tiles): the detailed level, the
        #: coarse base level kept under it, and the previous detailed level kept until the next redraw.
        self._tile_controls: dict[str, ft.Container] = {}
        self._base_tile_controls: dict[str, ft.Container] = {}
        self._retained_tiles: list[tuple[int, int, int, ft.Container]] = []
        self._current_tiles: list[tuple[int, int, int, ft.Container]] = []

        #: Optional Orange early-warning state per district: ``{(oblast, district name): "nearby" | "toward"}``.
        #: Display only; set with ``set_orange_districts``, empty when the Orange level is off.
        self._orange_districts: dict[tuple[Region, str], str] = {}
        self._movement_hit_points: list[tuple[float, float, ThreatMovement, float]] = []
        self._icon_render_entries: list[tuple[ThreatMovement, float, float, float, float]] = []
        self._static_shapes_cache: list[canvas.Shape] = []
        self._static_shapes_cache_key: Optional[tuple] = None
        #: Satellite tiles: "unknown" | "checking" | "ok" | "unavailable".
        self._tile_status: str = "unknown"
        self._last_probe: float = 0.0
        self._probe_running: bool = False
        #: Roads/labels are read on a background thread the first time they are needed (see ``_request_data``).
        self._data_requested: bool = False
        self._data_dirty: bool = False
        #: Redraw bookkeeping (see ``update_movements`` / ``suspend``): the signature of what is currently drawn, a
        #: flag for "a redraw was needed while the map was not on screen", and the settlement-label caches.
        self._drawn_signature: Optional[tuple] = None
        self._overlay_dirty: bool = False
        self._suspended: bool = bool(start_suspended)
        self._label_view_key: Optional[tuple] = None
        self._label_view_candidates: list = []
        self._corridor_cache: dict[tuple, list] = {}
        #: Controls of the last draw, reused while they still show the same thing (see ``_build_icon_image_controls``,
        #: ``_settlement_label_shapes``, ``_build_pin_labels``). Each is replaced on every draw, so none can grow.
        self._icon_controls: dict[tuple, ft.Container] = {}
        self._label_shapes: dict[tuple, list] = {}
        self._pin_controls: dict[tuple, ft.Control] = {}
        #: Normal / full-screen icon size factor of the current draw (``icon_sizing.display_factor``).
        self._display_factor: float = 1.0

        self._compute_fit()
        self._center = self._default_center()
        self._projection = self._make_projection()
        self._scale = self._projection.pixels_per_unit
        self._icon_scale_factor = scaled_icon_factor(self._scale)

        sw, sh = self._surface_w, self._surface_h
        self._canvas = canvas.Canvas(shapes=[], width=sw, height=sh)
        self._overlay_stack = ft.Stack(
            controls=[self._canvas], width=sw, height=sh, clip_behavior=ft.ClipBehavior.HARD_EDGE
        )
        #: The drawn surface: larger than the window by the overscan margin on every side.
        #: A one-item ListView only for the RepaintBoundary Flutter puts around each list child (Flet has no control
        #: for one). Without it every zoom/pan frame re-runs Flet's canvas painter: JSON-decoding every path and
        #: re-laying out every label. It never scrolls; the container ignores touches so it cannot take gestures.
        self._repaint_layer = ft.ListView(
            controls=[self._overlay_stack], item_extent=sh, spacing=0,
            padding=ft.padding.all(0),            # default padding would shift the map by the status bar
            clip_behavior=ft.ClipBehavior.NONE)
        self._world_layer = ft.Container(
            content=self._repaint_layer, left=-self._margin, top=-self._margin, width=sw, height=sh,
            ignore_interactions=True)
        self._surface_stack = ft.Stack(
            controls=[self._world_layer], width=self._render_width, height=self._render_height,
            # Full screen: the viewer clips (clipping here would cut off the overscan). Card: there is no viewer.
            clip_behavior=ft.ClipBehavior.NONE if self._fullscreen else ft.ClipBehavior.HARD_EDGE)
        #: Pan/pinch exist on the full-screen map only. The card gets NO InteractiveViewer: even with scaling
        #: disabled, Flet's viewer still reports interaction events, which Python would turn into a zoom.
        self._viewer: Optional[ft.InteractiveViewer] = self._new_viewer() if self._fullscreen else None
        #: Outside the viewer, so tap positions are window pixels. ``on_tap_up`` must always stay set: Flet 0.28.3
        #: draws a red error instead of a GestureDetector that has no handler.
        self._gesture_detector = ft.GestureDetector(
            content=self._viewer or self._surface_stack, width=self._render_width, height=self._render_height,
            on_tap_up=self._handle_map_tap_up)
        self._zoom_in_button = self._small_button(
            ft.Icons.ADD_ROUNDED, "Збільшити", self._on_loop(lambda _: self.zoom_in()))
        self._zoom_out_button = self._small_button(
            ft.Icons.REMOVE_ROUNDED, "Зменшити", self._on_loop(lambda _: self.zoom_out()))
        self._reset_button = self._small_button(
            ft.Icons.ZOOM_OUT_MAP_ROUNDED, "Скинути масштаб і положення", self._on_loop(lambda _: self.reset_view())
        )
        #: Card: only the fullscreen button in the map's upper-right corner (no zoom on the card). The full-screen
        #: page has its own column of zoom buttons.
        self._open_fullscreen_button = self._small_button(
            ft.Icons.OPEN_IN_FULL_ROUNDED, "Відкрити карту на весь екран",
            lambda _: self._on_open_fullscreen() if self._on_open_fullscreen else None,
        )
        self._open_fullscreen_button.visible = on_open_fullscreen is not None and not self._fullscreen
        if self._fullscreen:
            overlay_content: ft.Control = ft.Column(
                spacing=4, controls=[self._zoom_in_button, self._zoom_out_button, self._reset_button])
        else:
            overlay_content = ft.Row(spacing=4, tight=True, controls=[self._open_fullscreen_button])
        self._controls_overlay = ft.Container(right=6, top=6, content=overlay_content)
        # Credits: a small (i) button is always there; the text next to it is only what the providers' terms need
        # to stay visible (satellite imagery credit, short OSM credit). Everything else is in the expandable panel.
        self._credits_open = False
        self._attribution_text = ft.Text("", size=_CREDITS_FONT, color=theme.TEXT_SECONDARY, max_lines=4)
        self._credits_button = ft.IconButton(
            icon=ft.Icons.INFO_OUTLINE_ROUNDED, icon_size=15, icon_color=theme.TEXT_SECONDARY,
            tooltip="Джерела даних і ліцензії", width=_CREDITS_BUTTON, height=_CREDITS_BUTTON,
            padding=0, on_click=lambda _: self.toggle_credits(),
        )
        self._attribution_overlay = ft.Container(
            left=4, bottom=4, width=max(120.0, self._render_width - 56),
            padding=ft.padding.only(left=0, right=4, top=0, bottom=0), border_radius=12,
            bgcolor=ft.Colors.with_opacity(0.6, theme.BACKGROUND),
            content=ft.Row(spacing=0, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                           controls=[self._credits_button, ft.Container(content=self._attribution_text, expand=True)]),
        )
        self._credits_panel_text = ft.Text("", size=10, color=theme.TEXT_SECONDARY, selectable=True)
        self._credits_panel = ft.Container(
            left=4, bottom=4 + _CREDITS_BUTTON + 4, width=max(120.0, self._render_width - 56),
            padding=ft.padding.all(8), border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.92, theme.BACKGROUND), visible=False,
            content=ft.Column(spacing=4, tight=True, controls=[
                ft.Row(controls=[
                    ft.Text("Джерела та ліцензії", size=11, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY, expand=True),
                    ft.IconButton(ft.Icons.CLOSE_ROUNDED, icon_size=14, width=22, height=22, padding=0,
                                  icon_color=theme.TEXT_SECONDARY, tooltip="Закрити",
                                  on_click=lambda _: self.toggle_credits(False)),
                ]),
                self._credits_panel_text,
            ]),
        )
        self._banner_text = ft.Text("", size=11, color=theme.TEXT_PRIMARY, expand=True)
        self._banner = ft.Container(
            left=6, top=6, width=self._banner_width(),
            padding=ft.padding.symmetric(horizontal=8, vertical=4), border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.9, "#7C2D12"), visible=False,
            content=ft.Row(spacing=2, controls=[
                self._banner_text,
                ft.IconButton(ft.Icons.REFRESH_ROUNDED, icon_size=18, tooltip="Перевірити ще раз",
                              on_click=lambda _: self.retry_tiles()),
            ]),
        )
        self._viewport = ft.Stack(
            controls=[self._gesture_detector, self._controls_overlay,
                      self._attribution_overlay, self._credits_panel, self._banner],
            width=self._render_width, height=self._render_height, clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )
        self._map_frame = ft.Container(
            content=self._viewport,
            alignment=ft.alignment.center,
            width=self._available_width(),
            bgcolor=_FRAME_BG,
            border_radius=theme.RADIUS_MD,
        )
        self._empty_hint = ft.Text(
            "Активних повідомлень з відомим напрямком немає.", size=12, color=theme.TEXT_MUTED
        )
        self._hint_text = ft.Text("", size=11, color=theme.TEXT_MUTED, visible=False)
        self._title_text = ft.Text(
            "Карта руху загроз", size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_SECONDARY, expand=True
        )
        #: Two arrows pointing in opposite directions: switches between the selected-region view and Ukraine.
        self._overview_button = ft.IconButton(
            icon=ft.Icons.SWAP_HORIZ_ROUNDED, icon_size=22, icon_color=theme.TEXT_SECONDARY,
            tooltip=_OVERVIEW_TOOLTIP_OFF, on_click=lambda _: self.toggle_overview(),
        )
        self._mode_selector = ft.SegmentedButton(
            segments=[
                ft.Segment(value=m.value, label=ft.Text(MODE_LABELS[m], size=12, max_lines=1,
                                                        overflow=ft.TextOverflow.ELLIPSIS))
                for m in MapMode
            ],
            selected={self._mode.value},
            allow_empty_selection=False,
            allow_multiple_selection=False,
            show_selected_icon=False,
            on_change=self._on_loop(self._handle_mode_change),
        )

        #: The tap-to-open hint is gone: the fullscreen button on the map says it; a tap on the map still opens it.
        self._preview_hint = ft.Text("", size=11, color=theme.TEXT_MUTED, visible=False)
        if self._fullscreen:
            self._build_fullscreen_chrome()
        else:
            self._mode_selector.expand = True      # one row across the card: Стандартна | Тактична | Супутник
            super().__init__(
                padding=CARD_PADDING,
                border_radius=theme.RADIUS_LG,
                bgcolor=theme.SURFACE_ELEVATED,
                border=ft.border.all(1, theme.BORDER),
                shadow=theme.elevation_shadow(),
                content=ft.Column(
                    spacing=10,
                    controls=[
                        ft.Row(spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                               controls=[self._title_text]),
                        self._map_frame,
                        ft.Row(controls=[self._mode_selector], scroll=None),
                        self._hint_text,
                        self._empty_hint,
                    ],
                ),
            )
        self._rebuild_overlay()
        self._update_chrome()

    def _build_fullscreen_chrome(self) -> None:
        """Full-screen layout: the map fills the screen and every control floats over it, inside the safe area.

        Positions: back button + title + overview toggle in a bar at the top; the zoom buttons below it on the
        right; the map-mode selector (Карта / Тактична / Супутник) in a pill at the bottom. The same controls the
        preview card has, so zoom, pan, mode, labels, borders, routes and markers all keep working.
        """
        self._controls_overlay.top = 64
        self._controls_overlay.right = 10
        self._attribution_overlay.bottom = 64
        self._credits_panel.bottom = 64 + _CREDITS_BUTTON + 4
        self._banner.top = 64
        self._title_text.size = 15
        self._map_frame.border_radius = 0
        self._map_frame.height = self._viewport_size[1]
        back = ft.IconButton(
            icon=ft.Icons.ARROW_BACK_ROUNDED, icon_color=theme.TEXT_PRIMARY, tooltip="Назад",
            on_click=lambda _: self._on_close() if self._on_close else None,
        )
        top_bar = ft.Container(
            left=0, right=0, top=0,
            padding=ft.padding.symmetric(horizontal=4, vertical=4),
            bgcolor=ft.Colors.with_opacity(0.82, theme.BACKGROUND),
            content=ft.Row(spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                           controls=[back, self._title_text, self._overview_button]),
        )
        self._hint_text.size = 11
        hint = ft.Container(left=10, right=60, top=58, content=self._hint_text)
        mode_bar = ft.Container(
            left=8, right=8, bottom=8,
            padding=ft.padding.symmetric(horizontal=6, vertical=4), border_radius=theme.RADIUS_MD,
            bgcolor=ft.Colors.with_opacity(0.85, theme.BACKGROUND),
            content=ft.Column(spacing=2, tight=True, controls=[self._empty_hint, ft.Row(controls=[self._mode_selector])]),
        )
        super().__init__(
            expand=True,
            padding=0,
            bgcolor=_FRAME_BG,
            content=ft.Stack(expand=True, controls=[self._map_frame, top_bar, hint, mode_bar]),
        )

    def _new_viewer(self) -> ft.InteractiveViewer:
        """A viewer with an identity transform, around the drawn surface.

        Pan/pinch run entirely in Flutter. Python only listens (nothing is sent back while fingers are down) and
        redraws once afterwards. Inertia is effectively off so the client stops where Python thinks it stopped.
        """
        return ft.InteractiveViewer(
            content=self._surface_stack, width=self._render_width, height=self._render_height,
            boundary_margin=ft.margin.all(self._margin), min_scale=1.0, max_scale=MAX_GESTURE_SCALE,
            pan_enabled=False, scale_enabled=True, interaction_end_friction_coefficient=1e-300,
            interaction_update_interval=0, clip_behavior=ft.ClipBehavior.HARD_EDGE,
            on_interaction_start=self._on_loop(self._handle_scale_start),
            on_interaction_update=self._on_loop(self._handle_scale_update),
            on_interaction_end=self._on_loop(self._handle_scale_end),
        )

    def _reattach(self, control: ft.Control, parent: ft.Control) -> None:
        """Flet 0.28.3 clears ``page``/``parent`` of everything under a removed control, including the controls that
        were re-added under its replacement in the same update. Give them back, or their ``update()`` would fail."""
        control.parent = parent
        control.page = self.page
        for child in control._get_children():
            self._reattach(child, control)

    @staticmethod
    def _on_loop(fn: Callable) -> Callable:
        """Wrap a plain handler as a coroutine so Flet runs it on the event loop, in order, not on its thread pool.

        Gesture, zoom-button and mode handlers change the same view state and the same control tree; run on pool
        threads they could interleave (a stale preview landing after the final redraw). The wrapped handler does no
        awaiting, so each call still runs to completion before the next one starts.
        """
        async def handler(e=None) -> None:
            fn(e)
        return handler

    def _banner_width(self) -> float:
        """The fallback banner stops short of the buttons in the corner (a column on the full-screen page, a row of
        three on the card)."""
        return max(120.0, self._render_width - (56.0 if self._fullscreen else 140.0))

    @property
    def _surface_w(self) -> float:
        return self._render_width + 2.0 * self._margin

    @property
    def _surface_h(self) -> float:
        return self._render_height + 2.0 * self._margin

    def view_to_surface(self, x: float, y: float) -> tuple[float, float]:
        """A point in window (viewport) pixels -> the same point on the drawn surface (what ``_projection`` uses)."""
        return x + self._margin, y + self._margin

    def surface_to_view(self, x: float, y: float) -> tuple[float, float]:
        """Inverse of :meth:`view_to_surface`."""
        return x - self._margin, y - self._margin

    @staticmethod
    def _small_button(icon: str, tooltip: str, on_click: Callable) -> ft.IconButton:
        return ft.IconButton(
            icon=icon, icon_size=20, tooltip=tooltip, on_click=on_click,
            icon_color=theme.TEXT_PRIMARY, bgcolor=ft.Colors.with_opacity(0.78, theme.SURFACE),
            width=38, height=38, style=ft.ButtonStyle(padding=0),
        )

    # --- Lifecycle --------------------------------------------------

    def suspend(self) -> None:
        """The map is not visible: stop rebuilding it (data and view changes are remembered, see ``resume``)."""
        self._suspended = True
        self._cancel_gesture(update=False)

    def resume(self, update: bool = True) -> None:
        """The map is visible again: draw whatever changed while it was away, once."""
        self._suspended = False
        self._reset_viewer()
        if self._overlay_dirty:
            self._rebuild_overlay()
            if update and self.page is not None:
                self._world_layer.update()
                self._empty_hint.update()

    def will_unmount(self) -> None:
        """Removed from the page (another screen was selected): do no drawing work until it is back."""
        self._suspended = True
        self._cancel_gesture(update=False)

    def did_mount(self) -> None:
        """Size the map correctly as soon as the real page width is known."""
        self._suspended = False
        if self.page is not None and self.page.width:
            self.resize(float(self.page.width))
        self.resume()
        self.refresh_data_if_ready()
        if self._mode is MapMode.SATELLITE:
            self._maybe_probe()

    # --- Public API ---------------------------------------------------

    @property
    def overview_active(self) -> bool:
        """True while the whole-Ukraine overview (not the selected-region view) is the default view."""
        return self._overview

    @property
    def selected_regions(self) -> set[Region]:
        """A copy of the selected oblasts the default view is cropped to (unaffected by mode, zoom or overview)."""
        return set(self._selected_regions)

    @property
    def map_mode(self) -> "MapMode":
        return self._mode

    @property
    def zoom_steps(self) -> float:
        """How many doublings the user has zoomed in from the default view (0 = default)."""
        return self._zoom_steps

    @property
    def is_zoomed(self) -> bool:
        return self._zoom_steps > _ZOOM_EPS

    @property
    def tile_status(self) -> str:
        return self._tile_status

    def resize(self, page_width: float) -> None:
        """Recompute the map's pixel size from the current page width (and return to the default view).

        The same width again (every re-mount reports it) is a no-op: nothing is redrawn and the view is kept."""
        if page_width == self._page_width:
            return
        self._page_width = page_width
        if self._fullscreen:
            return  # the full-screen map is sized by ``set_viewport`` (it needs the height too)
        self._apply_layout()

    def set_card_height(self, height: Optional[float]) -> None:
        """Card only: give the map frame ``height`` px (``None`` = size it from the card width, as before).

        The default view is the country / the selection "contained" in that box, like on the full-screen page.
        Returns to the default view (zoom and position reset) only when the height really changed.
        """
        if self._fullscreen:
            return
        new = None if height is None else max(_MIN_RENDER_WIDTH * 0.5, float(height))
        if new == self._card_height:
            return
        self._card_height = new
        self._apply_layout()

    @property
    def card_height(self) -> Optional[float]:
        return self._card_height

    def set_viewport(self, width: float, height: float) -> None:
        """Full-screen only: size the map to ``width`` x ``height`` px (the usable screen) and return to the default view."""
        width, height = max(_MIN_RENDER_WIDTH, float(width)), max(_MIN_RENDER_WIDTH, float(height))
        if (width, height) == self._viewport_size and self._fullscreen:
            return
        self._viewport_size = (width, height)
        if self._fullscreen:
            self._apply_layout()

    # --- State hand-over between the preview card and the full-screen page ---------------------------------

    def export_view_state(self) -> dict:
        """Mode, overview, zoom and centre: what must survive going to the full-screen page and coming back."""
        return {"mode": self._mode, "overview": self._overview, "zoom_steps": self._zoom_steps,
                "center": self._center, "selected": set(self._selected_regions)}

    def restore_view_state(self, state: dict) -> None:
        """Apply a state from :meth:`export_view_state` (any missing key is ignored; never raises on stale values)."""
        try:
            if "selected" in state and set(state["selected"]) != self._selected_regions:
                self._selected_regions = set(state["selected"])
            if "overview" in state:
                self._overview = bool(state["overview"])
                self._overview_button.icon_color = theme.ACCENT_BLUE if self._overview else theme.TEXT_SECONDARY
                self._overview_button.tooltip = _OVERVIEW_TOOLTIP_ON if self._overview else _OVERVIEW_TOOLTIP_OFF
            if "mode" in state:
                self._mode = MapMode(state["mode"])
                self._mode_selector.selected = {self._mode.value}
            self._apply_layout()
            if "zoom_steps" in state and "center" in state:
                self._set_view(float(state["zoom_steps"]), tuple(state["center"]))  # clamped by _set_view
            if self.page is not None:
                self._mode_selector.update()
                if self._overview_button.page is not None:
                    self._overview_button.update()
        except (ValueError, TypeError, KeyError):
            self._apply_layout()

    def update_movements(self, movements: list[ThreatMovement]) -> None:
        """Replace the set of currently active movements and redraw -- only if something visible changed.

        The server re-announces unchanged state on every poll and several callers push the list after unrelated
        events; each used to cost a full label layout plus a Flet update. An unchanged list is now a no-op.
        """
        signature = (movements_signature(movements), map_data.is_loaded())
        self._movements = movements
        if signature == self._drawn_signature and not self._overlay_dirty:
            return
        hint_before = self._empty_hint.visible
        self._rebuild_overlay()
        if self.page is not None and not self._suspended:
            self._world_layer.update()
            if self._empty_hint.visible != hint_before:
                self._empty_hint.update()

    def set_selected_regions(self, regions: set[Region]) -> None:
        """Show only ``regions`` (zoomed to fit), or the whole country if empty, as the default view."""
        if regions == self._selected_regions:
            return
        self._selected_regions = set(regions)
        self._apply_layout()

    def set_ui_prefs(self, prefs: UiPrefs) -> None:
        """Apply the icon-size and text-size preferences and redraw."""
        self._movement_icon_percent = prefs.movement_icon_percent
        self._text_percent = prefs.text_size_percent
        self._element_percent = getattr(prefs, "element_size_percent", 100)
        button_px = round(38 * self._element_percent / 100)
        for button in (self._zoom_in_button, self._zoom_out_button, self._reset_button, self._open_fullscreen_button):
            button.width = button.height = button_px
        self._rebuild_overlay()
        if self.page is not None:
            self._world_layer.update()

    def toggle_overview(self) -> None:
        """Switch between the selected-region view and the whole-Ukraine overview."""
        self.set_overview(not self._overview)

    def set_overview(self, active: bool) -> None:
        """Make the whole-Ukraine overview (``True``) or the selected-region view (``False``) the default view.

        Display state only: ``_selected_regions`` and everything persisted stay untouched.
        """
        active = bool(active)
        if active == self._overview:
            return
        self._overview = active
        self._overview_button.icon_color = theme.ACCENT_BLUE if active else theme.TEXT_SECONDARY
        self._overview_button.bgcolor = ft.Colors.with_opacity(0.15, theme.ACCENT_BLUE) if active else None
        self._overview_button.tooltip = _OVERVIEW_TOOLTIP_ON if active else _OVERVIEW_TOOLTIP_OFF
        self._apply_layout()
        if self._overview_button.page is not None:          # the button exists only on the full-screen page
            self._overview_button.update()
        if self._on_overview_changed is not None:
            self._on_overview_changed(active)

    def set_map_mode(self, mode: "MapMode") -> None:
        """Switch the display mode. Keeps the current view; never touches selection or settings."""
        mode = MapMode(mode)
        if mode is self._mode:
            return
        self._cancel_gesture(update=False)
        self._mode = mode
        self._mode_selector.selected = {mode.value}
        self._zoom_steps = max(0.0, min(self._zoom_steps, self._max_steps()))
        self._refresh_view()
        if mode is MapMode.SATELLITE:
            self._maybe_probe(force=self._tile_status != "ok")
        if self.page is not None:
            self._mode_selector.update()

    def zoom_in(self) -> None:
        """One doubling about the window centre (the same ``_center_for`` / ``_set_view`` a pinch ends in)."""
        self._zoom_about(self._zoom_steps + _BUTTON_ZOOM_STEP)

    def zoom_out(self) -> None:
        """One halving about the window centre. Reveals more area; the window itself never changes size."""
        self._zoom_about(self._zoom_steps - _BUTTON_ZOOM_STEP)

    def _zoom_about(self, steps: float, anchor: Optional[tuple[float, float]] = None,
                    target: Optional[tuple[float, float]] = None) -> None:
        """Zoom to ``steps`` keeping the map point at surface pixel ``anchor`` under pixel ``target`` (default: the
        window centre for both). Pinch and buttons both end here, so they scale geographically in exactly one way."""
        self._cancel_gesture(update=False)
        centre = (self._surface_w / 2.0, self._surface_h / 2.0)
        steps = max(0.0, min(steps, self._max_steps()))
        self._set_view(steps, self._center_for(steps, anchor or centre, target or centre))

    def reset_view(self) -> None:
        """Back to the default zoom and position for the current selection / overview."""
        self._set_view(0.0, self._default_center())

    def retry_tiles(self) -> None:
        """Check the tile server again (the banner's refresh button)."""
        self._maybe_probe(force=True)

    def set_tile_status(self, status: str) -> None:
        """Set the satellite tile status (``ok`` / ``unavailable`` / ...); used by the reachability check and tests."""
        if status == self._tile_status:
            return
        self._tile_status = status
        self._rebuild_overlay()
        self._update_chrome()
        if self.page is not None:
            self._world_layer.update()
            self._banner.update()

    # --- View model ---------------------------------------------------------

    def _handle_mode_change(self, e: ft.ControlEvent) -> None:
        selected = getattr(e.control, "selected", None) or set()
        for value in selected:
            try:
                self.set_map_mode(MapMode(value))
            except ValueError:
                pass
            break

    def _available_width(self) -> float:
        if self._fullscreen:
            return max(_MIN_RENDER_WIDTH, self._viewport_size[0])
        return max(_MIN_RENDER_WIDTH, self._page_width - (2 * PAGE_PADDING) - (2 * CARD_PADDING))

    def _compute_fit(self) -> None:
        """The DEFAULT view: render size and fit scale/centre for both projections (selection crop or whole country)."""
        available = self._available_width()
        if self._fullscreen or self._card_height is not None:
            # Full-screen / sized card: the canvas IS the viewport; the default view is the same box "contained" in it.
            view_w, view_h = self._viewport_size if self._fullscreen else (available, self._card_height)
            if self._overview or not self._selected_regions:
                box_x, box_y, box_w, box_h = 0.0, 0.0, VIEWBOX_WIDTH, VIEWBOX_HEIGHT
            else:
                min_x, min_y, max_x, max_y = regions_bounding_box(self._selected_regions)
                box_w, box_h = max(1.0, max_x - min_x), max(1.0, max_y - min_y)
                margin_x, margin_y = box_w * _CROP_MARGIN_RATIO, box_h * _CROP_MARGIN_RATIO
                box_x, box_y = min_x - margin_x, min_y - margin_y
                box_w, box_h = box_w + 2 * margin_x, box_h + 2 * margin_y
            scale = min(view_w / box_w, view_h / box_h)
            width, height = view_w, view_h
        elif self._overview or not self._selected_regions:
            box_x, box_y, box_w, box_h = 0.0, 0.0, VIEWBOX_WIDTH, VIEWBOX_HEIGHT
            scale = available / VIEWBOX_WIDTH
            width, height = available, available / _MAP_ASPECT_RATIO
        else:
            min_x, min_y, max_x, max_y = regions_bounding_box(self._selected_regions)
            box_w = max(1.0, max_x - min_x)
            box_h = max(1.0, max_y - min_y)
            margin_x, margin_y = box_w * _CROP_MARGIN_RATIO, box_h * _CROP_MARGIN_RATIO
            box_x, box_y = min_x - margin_x, min_y - margin_y
            box_w, box_h = box_w + 2 * margin_x, box_h + 2 * margin_y
            # "Contain" fit: the card takes the selection's own aspect ratio (up to a sane maximum height).
            scale = min(available / box_w, _MAX_RENDER_HEIGHT / box_h)
            width, height = box_w * scale, box_h * scale
        self._render_width, self._render_height = width, height
        self._margin = overscan_margin(width, height)
        self._fit_scale_affine = scale
        self._default_center_affine = unproject_to_lat_lon((box_x + box_w / 2.0, box_y + box_h / 2.0))
        # The same box, fitted for Web Mercator (its corners re-projected through lat/lon).
        corners = [unproject_to_lat_lon(p) for p in
                   ((box_x, box_y), (box_x + box_w, box_y), (box_x, box_y + box_h), (box_x + box_w, box_y + box_h))]
        worlds = [lon_lat_to_world(lon, lat) for lat, lon in corners]
        xs, ys = [w[0] for w in worlds], [w[1] for w in worlds]
        world_w, world_h = max(xs) - min(xs), max(ys) - min(ys)
        self._fit_scale_mercator = min(width / world_w, height / world_h)
        lon, lat = world_to_lon_lat((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
        self._default_center_mercator = (lat, lon)
        self._base_tile_z = base_tile_zoom(math.log2(self._fit_scale_mercator / TILE_SIZE), self._tile_source.max_zoom)

    def _default_center(self) -> tuple[float, float]:
        return self._default_center_mercator if self._mode is MapMode.SATELLITE else self._default_center_affine

    def _make_projection(self) -> Union[AffineProjection, MercatorProjection]:
        factor = 2.0 ** self._zoom_steps
        lat, lon = self._center
        if self._mode is MapMode.SATELLITE:
            return MercatorProjection.centered(lat, lon, self._fit_scale_mercator * factor,
                                               self._surface_w, self._surface_h)
        return AffineProjection.centered(lat, lon, self._fit_scale_affine * factor,
                                         self._surface_w, self._surface_h)

    def _max_steps(self) -> float:
        """Zoom limit for the current mode and default view (moderate: see ``map_projection.max_zoom_steps``)."""
        if self._mode is MapMode.SATELLITE:
            base = MercatorProjection.centered(*self._default_center_mercator, self._fit_scale_mercator,
                                               self._surface_w, self._surface_h)
        else:
            base = AffineProjection.centered(*self._default_center_affine, self._fit_scale_affine,
                                             self._surface_w, self._surface_h)
        return max_zoom_steps(base.km_per_pixel)

    def _center_for(self, steps: float, anchor: tuple[float, float], target: tuple[float, float]) -> tuple[float, float]:
        """The view centre (lat, lon) for which the map point now at surface pixel ``anchor`` ends up at ``target``
        once the zoom is ``steps``. The single piece of zoom-anchoring geometry: a pinch uses (focal start, focal now),
        the +/- buttons use (window centre, window centre)."""
        factor = 2.0 ** (steps - self._zoom_steps)
        cx, cy = self._surface_w / 2.0, self._surface_h / 2.0
        q = (anchor[0] + (cx - target[0]) / factor, anchor[1] + (cy - target[1]) / factor)
        return self._projection.pixel_to_lat_lon(q)

    def _set_view(self, steps: float, center: tuple[float, float]) -> None:
        self._zoom_steps = max(0.0, min(steps, self._max_steps()))
        if self._zoom_steps <= _ZOOM_EPS:
            self._zoom_steps = 0.0
        self._center = clamp_center(*center)
        self._refresh_view()

    def _apply_layout(self) -> None:
        """Selection / overview / width changed: recompute the default view and return to it."""
        self._cancel_gesture(update=False)
        self._compute_fit()
        self._zoom_steps = 0.0
        self._center = self._default_center()
        for control in (self._canvas, self._overlay_stack, self._world_layer):
            control.width = self._surface_w
            control.height = self._surface_h
        self._world_layer.left = self._world_layer.top = -self._margin
        self._repaint_layer.item_extent = self._world_layer.height
        for control in (self._gesture_detector, self._viewport):
            control.width = self._render_width
            control.height = self._render_height
        self._surface_stack.width, self._surface_stack.height = self._render_width, self._render_height
        if self._viewer is not None:
            self._viewer.width, self._viewer.height = self._render_width, self._render_height
            self._viewer.boundary_margin = ft.margin.all(self._margin)
        self._attribution_overlay.width = max(120.0, self._render_width - 56)
        self._credits_panel.width = max(120.0, self._render_width - 56)
        self._banner.width = self._banner_width()
        self._map_frame.width = self._available_width()
        if self._fullscreen:
            self._map_frame.height = self._viewport_size[1]
        elif self._card_height is not None:
            self._map_frame.height = self._card_height
        self._refresh_view(reset_all=True)

    def _refresh_view(self, reset_all: bool = False) -> None:
        """Rebuild everything for the current mode / zoom / centre and show it."""
        self._projection = self._make_projection()
        self._scale = self._projection.pixels_per_unit
        self._icon_scale_factor = scaled_icon_factor(self._scale)
        self._gesture = None
        self._commit_token += 1
        self._native = (1.0, 0.0, 0.0)
        # A gesture left the client's viewer transformed. The new picture already includes that transform, so it
        # must never be shown through it. ``viewer.reset()`` is a separate message that lands after the picture
        # (a frame at scale x scale), so instead a fresh viewer goes out in the SAME update as the picture.
        replace = (self._viewer_dirty and not self._suspended
                   and self._viewer is not None and self.page is not None and self._viewer.page is not None)
        if replace:
            self._viewer_dirty = False
            self._viewer = self._new_viewer()
            self._gesture_detector.content = self._viewer
        self._rebuild_overlay()
        self._update_chrome()
        if self._viewer is not None:
            self._viewer.pan_enabled = self.is_zoomed    # at default zoom a one-finger drag does not move the map
            self._viewer.min_scale = max(
                min_covering_factor(self._render_width, self._render_height, self._margin), 2.0 ** -self._zoom_steps)
            self._viewer.max_scale = max(1.0, min(MAX_GESTURE_SCALE, 2.0 ** (self._max_steps() - self._zoom_steps)))
        self._notify_lock()
        if self.page is not None and not self._suspended:
            # ONE update of the whole map: it already covers the frame, the world layer, the buttons, the
            # attribution, the banner and both hints. (Seven separate update() calls each walked the same tree.)
            self.update()
        if replace:
            self._reattach(self._viewer, self._gesture_detector)
        if self._mode is MapMode.SATELLITE and self._tile_status == "unavailable":
            self._maybe_probe()

    def _update_chrome(self) -> None:
        """Buttons, hint, attribution and the fallback banner for the current state."""
        maxed = self._zoom_steps >= self._max_steps() - 1e-6
        self._zoom_in_button.disabled = maxed
        self._zoom_out_button.disabled = not self.is_zoomed
        self._reset_button.disabled = not self.is_zoomed
        if self.is_zoomed:
            self._hint_text.value = (
                "Карту збільшено: тягніть одним пальцем. Кнопка ⤢ повертає масштаб і прокручування сторінки."
                if self._fullscreen else
                "Карту збільшено: тягніть одним пальцем. Кнопка − повертає масштаб і прокручування сторінки.")
        elif self._overview:
            self._hint_text.value = (
                "Вся Україна. Зведіть пальці або натисніть +, щоб збільшити."
                if self._fullscreen else "Вся Україна. Щоб збільшити, відкрийте карту на весь екран.")
        self._hint_text.visible = self.is_zoomed or self._overview
        self._apply_credits()
        unavailable = self._mode is MapMode.SATELLITE and self._tile_status == "unavailable"
        self._banner.visible = unavailable
        self._banner_text.value = (
            "Супутникові знімки недоступні (немає зв'язку із сервером зображень). Показано карту без знімків."
        )

    def _apply_credits(self) -> None:
        """Compact credit line + the expandable panel for the current mode.

        What must stay visible (provider terms, checked): EOX requires its credit to be legible and near the imagery
        whenever the Sentinel-2 tiles are shown (CC BY 4.0), so in Satellite mode that line is always on screen. OSM
        data (settlement points) is a minor part of the rendering, and the OSMF guideline accepts a collapsed credit
        reachable from an (i) button, so the corner keeps only a short "© OpenStreetMap" next to it. Everything else
        (full texts, licence links, KATOTTG, Natural Earth) is in the panel.
        """
        key = (self._mode, self._tile_source.id)
        if key == getattr(self, "_credits_key", None):
            # Same mode as the last draw: keep the SAME span controls. Re-creating them on every zoom commit made the
            # client re-add ~20 controls per redraw for text that had not changed.
            self._credits_panel.visible = self._credits_open
            return
        self._credits_key = key
        satellite = self._mode is MapMode.SATELLITE
        shows_labels = self._mode in (MapMode.MAP, MapMode.SATELLITE)
        spans: list[ft.TextSpan] = []
        if satellite:
            spans.extend(_eox_spans(self._tile_source, _CREDITS_FONT))
        if shows_labels:
            if spans:
                spans.append(ft.TextSpan(" · "))
            spans.append(ft.TextSpan(_OSM_SHORT, url=_OSM_COPYRIGHT_URL,
                                     style=ft.TextStyle(decoration=ft.TextDecoration.UNDERLINE)))
        self._attribution_text.spans = spans
        # plain-text twin of the spans (used by tests, screen readers and the debug log)
        self._attribution_text.value = "".join(sp.text or "" for sp in spans)
        self._attribution_text.visible = bool(spans)
        lines = _credits_panel_lines(self._mode, self._tile_source)
        self._credits_panel_text.spans = [ft.TextSpan(t, url=u, style=ft.TextStyle(
            decoration=ft.TextDecoration.UNDERLINE if u else None)) for t, u in lines]
        self._credits_panel_text.value = ""
        self._credits_panel.visible = self._credits_open
        self._attribution_overlay.visible = True

    def toggle_credits(self, open_: Optional[bool] = None) -> None:
        """Open / close the credits panel. Touches only the two credit controls (no map redraw)."""
        self._credits_open = (not self._credits_open) if open_ is None else bool(open_)
        self._credits_panel.visible = self._credits_open
        if self.page is not None and not self._suspended:
            self._credits_panel.update()

    def _notify_lock(self) -> None:
        locked = self.is_zoomed
        if locked != self._zoom_locked:
            self._zoom_locked = locked
            if self._on_zoom_lock_changed is not None:
                self._on_zoom_lock_changed(locked)

    # --- Gestures ------------------------------------------------------

    def _reset_viewer(self) -> None:
        """Put the client transform back to identity (only if a gesture moved it)."""
        if self._viewer_dirty and self._viewer is not None and self._viewer.page is not None:
            self._viewer_dirty = False
            self._viewer.reset()

    def _cancel_gesture(self, update: bool = True) -> None:
        """Drop any gesture in progress or awaiting its redraw."""
        self._gesture = None
        self._commit_token += 1
        self._native = (1.0, 0.0, 0.0)
        if update and not self._suspended:
            self._reset_viewer()

    def _handle_scale_start(self, e) -> None:
        """A pinch, or (when zoomed in) a one-finger pan, began. Sends nothing to the client."""
        self._commit_token += 1                      # a redraw still waiting must not land under the fingers
        self._gesture = None
        moved = self._native != (1.0, 0.0, 0.0)
        if (e.pointer_count or 1) < 2 and not (self.is_zoomed or moved):
            return
        s, tx, ty = self._native
        p = e.local_focal_point
        fx, fy = float(p.x or 0.0), float(p.y or 0.0)
        self._gesture = _Gesture(s, ((fx - tx) / s, (fy - ty) / s))

    def _handle_scale_update(self, e) -> None:
        """Follow what the client viewer is doing (same scale and boundary limits). Sends nothing to the client."""
        g = self._gesture
        p = e.local_focal_point
        if g is None or p.x is None or p.y is None:
            return
        fx, fy = float(p.x), float(p.y)
        g.scaling = g.scaling or float(e.scale or 1.0) != 1.0
        if not g.scaling and not self._viewer.pan_enabled:
            return                      # the client ignores this drag (e.g. the finger left over after a pinch)
        wanted = g.start_scale * float(e.scale or 1.0)
        s = max(self._viewer.min_scale, min(self._viewer.max_scale, wanted))
        w, h, m = self._render_width, self._render_height, self._margin
        tx = max(w - s * (w + m), min(s * m, fx - s * g.ref[0]))
        ty = max(h - s * (h + m), min(s * m, fy - s * g.ref[1]))
        g.ref = ((fx - tx) / s, (fy - ty) / s)       # movement past a boundary is discarded, as on the client
        self._native = (s, tx, ty)
        self._viewer_dirty = True

    def _handle_scale_end(self, e) -> None:
        """Fingers lifted: redraw shortly, unless another gesture starts first (a finger added or removed, or a
        quick second drag)."""
        if self._gesture is None and self._native == (1.0, 0.0, 0.0):
            return
        self._gesture = None
        self._commit_token += 1
        token = self._commit_token
        if self.page is None:
            self._commit_gesture(token)
            return

        delay = _PINCH_COMMIT_DELAY_S if abs(self._native[0] - 1.0) > 1e-3 else _COMMIT_DELAY_S

        async def later() -> None:
            await asyncio.sleep(delay)
            self._commit_gesture(token)

        self.page.run_task(later)

    def _commit_gesture(self, token: int) -> None:
        """Turn the client transform into a real view (sharp geometry, labels, tiles, tap targets)."""
        if token != self._commit_token or self._suspended:
            return
        s, tx, ty = self._native
        if abs(s - 1.0) < 1e-3 and abs(tx) < 1.0 and abs(ty) < 1.0:
            return                                   # nothing visibly moved
        cx, cy = self._render_width / 2.0, self._render_height / 2.0
        anchor, target = self.view_to_surface(cx, cy), self.view_to_surface(s * cx + tx, s * cy + ty)
        steps = max(0.0, min(self._max_steps(), self._zoom_steps + math.log2(s)))
        self._set_view(steps, self._center_for(steps, anchor, target))

    # --- Roads and settlement data (loaded off the UI thread) --------------------------

    def _request_data(self) -> None:
        """Start reading the roads and settlements in the background (once). Until they arrive the map simply has
        no roads or labels; it is redrawn as soon as they are ready."""
        if not self._data_requested:
            self._data_requested = True
            map_data.start_preload(self._on_data_ready)

    def _on_data_ready(self) -> None:
        """Called from the loader thread: hand the redraw to the UI side."""
        self._data_dirty = True
        page = self.page
        if page is not None:
            try:
                page.run_task(self._refresh_data)
            except Exception:  # noqa: BLE001 - the redraw also happens on mount / the next view change
                pass

    async def _refresh_data(self) -> None:
        self.refresh_data_if_ready()

    def refresh_data_if_ready(self) -> None:
        """Redraw with roads and labels if the data finished loading since the last draw."""
        if self._data_dirty and map_data.is_loaded():
            self._data_dirty = False
            self._rebuild_overlay()
            if self.page is not None:
                self._world_layer.update()

    # --- Satellite tile availability -------------------------------------------------

    def _maybe_probe(self, force: bool = False) -> None:
        """Check (off the UI thread) that the tile server answers; rate-limited unless ``force``."""
        if self._mode is not MapMode.SATELLITE or self.page is None or self._probe_running:
            return
        interval = _PROBE_OK_INTERVAL_S if self._tile_status == "ok" else _PROBE_MIN_INTERVAL_S
        if not force and time.monotonic() - self._last_probe < interval:
            return
        self._probe_running = True
        self.page.run_task(self._run_probe)

    async def _run_probe(self) -> None:
        try:
            url = probe_tile_url(self._tile_source, self._mercator_for_probe(), self._surface_w, self._surface_h)
            try:
                ok = bool(await self._tile_probe(url))
            except Exception:  # noqa: BLE001 - any failure means "not reachable"
                ok = False
            self._last_probe = time.monotonic()
            self.set_tile_status("ok" if ok else "unavailable")
        finally:
            self._probe_running = False

    def _mercator_for_probe(self) -> MercatorProjection:
        return MercatorProjection.centered(*self._center, self._fit_scale_mercator * 2.0 ** self._zoom_steps,
                                           self._surface_w, self._surface_h)

    # --- Drawing --------------------------------------------------------

    def _to_pixels(self, point: tuple[float, float]) -> tuple[float, float]:
        """Project one viewBox-unit point to pixels under the current view."""
        return self._projection.to_pixel(point)

    def _to_viewbox(self, pixel: tuple[float, float]) -> tuple[float, float]:
        """Inverse of :meth:`_to_pixels`, used for tap hit-testing."""
        return self._projection.to_viewbox(pixel)

    def _imagery_active(self) -> bool:
        return self._mode is MapMode.SATELLITE and self._tile_status != "unavailable"

    def _visible_regions(self) -> "list[Region]":
        """Regions drawn: all 27 in the overview or with no selection, else the selection."""
        if self._overview or not self._selected_regions:
            return list(Region)
        return list(self._selected_regions)

    def _icon_px(self, movement: ThreatMovement) -> float:
        """Clamped icon box size (px) for one movement under the current zoom, mode and preference."""
        return map_icon_px(
            self._movement_icon_percent, self._scale,
            overview=self._overview, type_multiplier=_type_multiplier(movement), zoom_steps=self._zoom_steps,
            display=self._display_factor,
        )

    def _in_window(self, x: float, y: float, margin: float = 0.0) -> bool:
        """Inside the VISIBLE window (surface pixels in, window test), plus ``margin``."""
        vx, vy = self.surface_to_view(x, y)
        return -margin <= vx <= self._render_width + margin and -margin <= vy <= self._render_height + margin

    def _in_view(self, x: float, y: float, margin: float = 0.0) -> bool:
        """Inside the drawn surface (window + overscan), plus ``margin``."""
        return -margin <= x <= self._surface_w + margin and -margin <= y <= self._surface_h + margin

    def _build_map_and_arrow_shapes(self) -> list[canvas.Shape]:
        """Build the base map (cached), then routes/arrows/icon rings, then the settlement labels.

        The base map depends only on the view, mode and selection -- never on the movement list -- so it is cached
        (see ``_static_shapes_cache``) and rebuilt only when one of those changes.

        Icon anchor points are resolved in a first pass (see ``_resolve_icon_overlaps``) BEFORE anything is drawn, so
        two distinct nearby targets' icons get nudged apart -- a rendering adjustment only, never a change to the
        movement's reported position.
        """
        cache_key = (self._mode, self._imagery_active(), self._projection.cache_key,
                     frozenset(self._selected_regions), self._overview, map_data.is_loaded(),
                     frozenset(self._orange_districts.items()))
        if cache_key != self._static_shapes_cache_key:
            self._static_shapes_cache = self._build_static_shapes()
            self._static_shapes_cache_key = cache_key

        shapes: list[canvas.Shape] = list(self._static_shapes_cache)

        entries: list[dict] = []
        for movement in self._movements:
            if movement.has_direction:
                x1, y1 = self._to_pixels(movement.origin_point)  # type: ignore[arg-type]
                x2, y2 = self._to_pixels(movement.destination_point)  # type: ignore[arg-type]
                entries.append({
                    "movement": movement, "has_direction": True,
                    "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                    "anchor": ((x1 + x2) / 2, (y1 + y2) / 2),
                    "angle": math.atan2(y2 - y1, x2 - x1),
                })
            elif movement.has_any_location:
                point = movement.origin_point or movement.destination_point
                px, py = self._to_pixels(point)  # type: ignore[arg-type]
                entries.append({"movement": movement, "has_direction": False, "anchor": (px, py),
                                "angle": _ICON_DEFAULT_ANGLE})

        self._display_factor = display_factor(
            self._render_width, self._render_height, fullscreen=self._fullscreen, targets=len(entries))
        sizes = [self._icon_px(entry["movement"]) for entry in entries]
        anchors = [entry["anchor"] for entry in entries]
        if len(anchors) > 1:
            anchors = _resolve_icon_overlaps(anchors, max(sizes) * 1.05)

        hit_points: list[tuple[float, float, ThreatMovement, float]] = []
        render_entries: list[tuple[ThreatMovement, float, float, float, float]] = []
        self._icon_render_entries = render_entries   # label placement below reads it (obstacles)
        for entry, (ax, ay), icon_px in zip(entries, anchors, sizes):
            movement = entry["movement"]
            if movement.position_history:
                trail_points = [self._to_pixels(point) for point in movement.position_history]
                trail_points.append((ax, ay))
                shapes.extend(_trail_shapes(trail_points, _ARROW_COLOR, self._icon_scale_factor))
            if entry["has_direction"]:
                shapes.extend(_arrow_shapes(entry["x1"], entry["y1"], entry["x2"], entry["y2"], _ARROW_COLOR,
                                            self._icon_scale_factor))
                shapes.extend(_prediction_shapes(entry["x1"], entry["y1"], entry["x2"], entry["y2"], _ARROW_COLOR,
                                                 self._icon_scale_factor))
            shapes.extend(_icon_shapes(movement, ax, ay, entry["angle"], self._icon_scale_factor, icon_px,
                                       badge_scale=max(1.0, self._display_factor)))
            render_entries.append((movement, ax, ay, entry["angle"], icon_px))
            hit_points.append((ax, ay, movement, tap_radius_px(icon_px)))
        self._movement_hit_points = hit_points

        if self._mode in (MapMode.MAP, MapMode.SATELLITE):
            shapes.extend(self._settlement_label_shapes())
        return shapes

    def _build_icon_image_controls(self) -> list[ft.Control]:
        """The real threat-icon images, positioned and rotated, from the same anchors the canvas rings use.

        A target keeps its control from one draw to the next (keyed by movement id), so the client moves it instead of
        destroying and re-creating the image."""
        used: dict[tuple, ft.Container] = {}
        for movement, ax, ay, angle, icon_px in self._icon_render_entries:
            if not self._in_view(ax, ay, icon_px):
                continue
            key = (movement.id, 0)
            while key in used:
                key = (movement.id, key[1] + 1)
            holder = self._icon_controls.get(key)
            if holder is None:
                holder = _icon_image_control(movement, ax, ay, angle, icon_px)
            else:
                _update_icon_control(holder, movement, ax, ay, angle, icon_px)
            used[key] = holder
        self._icon_controls = used
        return list(used.values())

    def _build_static_shapes(self) -> list[canvas.Shape]:
        """Everything that depends only on view + mode + selection: region fills/borders, roads, district outlines."""
        shapes: list[canvas.Shape] = []
        is_focused = bool(self._selected_regions) and not self._overview
        imagery = self._imagery_active()
        proj = self._projection
        w, h = self._surface_w, self._surface_h

        for region in self._visible_regions():
            elements = _ring_elements(REGION_RINGS[region], proj.to_pixel, w, h)
            if not elements:
                continue
            if not imagery:
                shapes.append(_StaticPath(elements, paint=ft.Paint(color=_MAP_NEUTRAL_FILL, style=ft.PaintingStyle.FILL)))
            selected = region in self._selected_regions
            if imagery:
                stroke = ft.Colors.with_opacity(0.95 if selected else 0.7, "#FFFFFF")
                width = 1.6 if selected else 1.1
            else:
                stroke = theme.REGION_WATCHED_STROKE if is_focused else theme.BORDER
                width = _MAP_STROKE_WIDTH * (1.6 if is_focused else 1.0)
            shapes.append(_StaticPath(elements, paint=ft.Paint(color=stroke, style=ft.PaintingStyle.STROKE, stroke_width=width)))

        if self._mode is MapMode.MAP or (self._mode is MapMode.SATELLITE and not imagery):
            shapes.extend(self._road_shapes())

        # District outlines inside the selected oblasts (stroke only), as before; not in the whole-country overview,
        # and not over imagery (the borders and labels are enough there).
        if self._overview or imagery or self._mode is MapMode.SATELLITE:
            shapes.extend(self._orange_shapes())
            return shapes
        for region in self._selected_regions:
            districts = DISTRICT_RINGS.get(region)
            if not districts:
                continue
            for rings in districts.values():
                elements = _ring_elements(rings, proj.to_pixel, w, h)
                if elements:
                    shapes.append(_StaticPath(elements, paint=ft.Paint(
                        color=_DISTRICT_STROKE_COLOR, style=ft.PaintingStyle.STROKE, stroke_width=_DISTRICT_STROKE_WIDTH)))
        shapes.extend(self._orange_shapes())
        return shapes

    def set_orange_districts(self, states: dict[tuple[Region, str], str]) -> None:
        """Show the Orange early-warning state of districts (``{}`` clears it). Never touches selection or alerts."""
        states = dict(states)
        if states == self._orange_districts:
            return
        self._orange_districts = states
        self._rebuild_overlay()
        if self.page is not None:
            self._world_layer.update()

    def _orange_shapes(self) -> list[canvas.Shape]:
        """Translucent orange fill + outline for every district with an Orange state that is in view.

        "toward" (a stated route lands in / crosses it) is drawn stronger than "nearby". This is an informational
        layer: it is drawn above the oblast fills and below routes, icons and labels, and is never red.
        """
        shapes: list[canvas.Shape] = []
        proj, w, h = self._projection, self._surface_w, self._surface_h
        for (region, name), level in self._orange_districts.items():
            unit_rings = DISTRICT_RINGS.get(region, {}).get(name) or (
                REGION_RINGS.get(region) if region in (Region.KYIV_CITY, Region.SEVASTOPOL) else None)
            if not unit_rings:
                continue
            elements = _ring_elements(unit_rings, proj.to_pixel, w, h)
            if not elements:
                continue
            strong = level == "toward"
            shapes.append(_StaticPath(elements, paint=ft.Paint(
                color=ft.Colors.with_opacity(0.42 if strong else 0.22, theme.ORANGE_WARNING_COLOR),
                style=ft.PaintingStyle.FILL)))
            shapes.append(_StaticPath(elements, paint=ft.Paint(
                color=theme.ORANGE_WARNING_COLOR, style=ft.PaintingStyle.STROKE, stroke_width=1.8 if strong else 1.2)))
        return shapes

    def _road_shapes(self) -> list[canvas.Shape]:
        """Main roads (generalised Natural Earth data): more classes appear as the view gets finer."""
        if not map_data.is_loaded():
            self._request_data()
            return []
        km = self._projection.km_per_pixel
        wanted = ["M"] + (["S"] if km <= _ROAD_SECONDARY_MAX_KM_PX else []) + (["R"] if km <= _ROAD_OTHER_MAX_KM_PX else [])
        roads = load_roads()
        shapes: list[canvas.Shape] = []
        w, h = self._surface_w, self._surface_h
        style = {"M": (_ROAD_COLOR_MAJOR, 1.7), "S": (_ROAD_COLOR, 1.1), "R": (_ROAD_COLOR, 0.7)}
        for cls in reversed(wanted):  # minor roads first so major ones draw on top
            elements: list[canvas.Path.PathElement] = []
            for line in roads.get(cls, ()):
                pts = [self._projection.lat_lon_to_pixel(lat, lon) for lat, lon in line]
                if not any(-20 <= x <= w + 20 and -20 <= y <= h + 20 for x, y in pts):
                    continue
                elements.append(canvas.Path.MoveTo(*pts[0]))
                elements.extend(canvas.Path.LineTo(x, y) for x, y in pts[1:])
            if elements:
                color, width = style[cls]
                shapes.append(_StaticPath(elements, paint=ft.Paint(color=color, style=ft.PaintingStyle.STROKE, stroke_width=width)))
        return shapes

    def _settlement_label_shapes(self) -> list[canvas.Shape]:
        """Dots and Ukrainian names for settlements: route endpoints and settlements near each route are always shown,
        the rest only as zoom and free space allow. Placed around the movement icons, drawn above the routes."""
        if not map_data.is_loaded():
            self._request_data()
            return []
        index = load_settlements()
        if not len(index):
            return []
        proj = self._projection
        w, h = self._surface_w, self._surface_h
        font = scaled_size(_SETTLEMENT_FONT, self._text_percent)
        obstacles = [Rect(ax - px / 2 - 2, ay - px / 2 - 2, px + 4, px + 4)
                     for _, ax, ay, _, px in self._icon_render_entries]

        forced: list[ForcedLabel] = []
        for text, x, y, _ in self._label_specs():
            if self._in_window(x, y):
                forced.append(ForcedLabel(text, x, y, "endpoint"))
        for movement in self._movements:
            if not movement.has_direction:
                continue
            start = unproject_to_lat_lon(movement.origin_point)  # type: ignore[arg-type]
            end = unproject_to_lat_lon(movement.destination_point)  # type: ignore[arg-type]
            for s in self._corridor(index, start, end):
                x, y = proj.lat_lon_to_pixel(s.lat, s.lon)
                if self._in_window(x, y):
                    forced.append(ForcedLabel(s.name, x, y, "route"))
        forced = forced[:_MAX_FORCED_LABELS]

        # The settlements inside the view, projected, filtered for this zoom and sorted, depend only on the VIEW --
        # not on the movements -- so a threat that merely moved does not repeat this work for ~30k settlements.
        # Only the settlements in the visible WINDOW are label candidates (not the overscan margin): same density and the
        # same cost as before the margin existed. The margin gets its labels at the next redraw.
        m = self._margin
        vw, vh = self._render_width, self._render_height
        view_key = (proj.cache_key, round(w, 1), round(h, 1), id(index))
        if view_key != self._label_view_key:
            corners = [proj.pixel_to_lat_lon(p) for p in ((m, m), (m + vw, m), (m, m + vh), (m + vw, m + vh))]
            pad = 0.02
            window = index.in_bounds(min(c[0] for c in corners) - pad, max(c[0] for c in corners) + pad,
                                     min(c[1] for c in corners) - pad, max(c[1] for c in corners) + pad)
            self._label_view_candidates = prepare_candidates(
                [(s, *proj.lat_lon_to_pixel(s.lat, s.lon)) for s in window], proj.km_per_pixel)
            self._label_view_key = view_key
        candidates = self._label_view_candidates
        background = int(max(_MIN_BACKGROUND_LABELS, min(_MAX_BACKGROUND_LABELS, vw * vh / _LABEL_AREA_PX2)))
        placed = select_labels(candidates, proj.km_per_pixel, vw, vh, font, forced, obstacles,
                               max_labels=len(forced) + background, prepared=True, origin=(m, m))

        imagery = self._imagery_active()
        chip = ft.Colors.with_opacity(0.78 if imagery else 0.62, "#0B0F17")
        shapes: list[canvas.Shape] = []
        used: dict[tuple, list] = {}
        for item in placed:
            color, weight, radius, size = _LABEL_STYLE[item.kind]
            fs = scaled_size(size, self._text_percent)
            end = leader_end(item)
            # Everything the four shapes below are made of: an unchanged label keeps its controls.
            key = (item.kind, item.text, item.x, item.y, item.rect.left, item.rect.top, item.rect.width,
                   item.rect.height, end, fs, chip)
            made = self._label_shapes.get(key)
            if made is not None and key not in used:
                used[key] = made
                shapes.extend(made)
                continue
            first = len(shapes)
            if end is not None:  # the label had to move aside (its dot is under an icon): connect them
                shapes.append(canvas.Line(item.x, item.y, end[0], end[1],
                                          paint=ft.Paint(color=color, stroke_width=0.8, style=ft.PaintingStyle.STROKE)))
            shapes.append(canvas.Circle(item.x, item.y, radius, paint=ft.Paint(color=color, style=ft.PaintingStyle.FILL)))
            shapes.append(canvas.Rect(item.rect.left, item.rect.top, item.rect.width, item.rect.height, border_radius=3,
                                      paint=ft.Paint(color=chip, style=ft.PaintingStyle.FILL)))
            shapes.append(canvas.Text(item.rect.left + LABEL_PAD_X, item.rect.top + LABEL_PAD_Y, item.text,
                                      style=ft.TextStyle(size=fs, color=color, weight=weight)))
            used[key] = shapes[first:]
        self._label_shapes = used
        taken = obstacles + [item.rect for item in placed]
        return self._district_name_shapes(taken, chip) + shapes

    def _district_name_shapes(self, taken: list, chip: str) -> list[canvas.Shape]:
        """Raion names at their centre, only when zoomed in. Lowest priority: one that would overlap a threat icon,
        a settlement label or another raion name is left out."""
        km_per_px = self._projection.km_per_pixel
        if km_per_px > DISTRICT_LABEL_MAX_KM_PER_PX:
            return []
        depth = min(1.0, (DISTRICT_LABEL_MAX_KM_PER_PX - km_per_px)
                    / (DISTRICT_LABEL_MAX_KM_PER_PX - DISTRICT_LABEL_FULL_KM_PER_PX))
        low, high = _DISTRICT_LABEL_OPACITY
        color = ft.Colors.with_opacity(round(low + (high - low) * depth, 2), "#FDE68A")
        font = scaled_size(_DISTRICT_LABEL_FONT, self._text_percent)
        taken = list(taken)
        shapes: list[canvas.Shape] = []
        for districts in DISTRICT_RINGS.values():
            for name, rings in districts.items():
                x, y = self._to_pixels(_polygon_centroid(max(rings, key=_ring_area)))
                if not self._in_window(x, y):
                    continue
                text = name.replace(" район", " р-н")
                width = estimate_text_width(text, font) + 2 * LABEL_PAD_X
                height = font + 3.0 + 2 * LABEL_PAD_Y
                rect = Rect(x - width / 2, y - height / 2, width, height)
                if any(rect.intersects(other) for other in taken):
                    continue
                taken.append(rect)
                shapes.append(canvas.Rect(rect.left, rect.top, width, height, border_radius=3,
                                          paint=ft.Paint(color=chip, style=ft.PaintingStyle.FILL)))
                shapes.append(canvas.Text(rect.left + LABEL_PAD_X, rect.top + LABEL_PAD_Y, text,
                                          style=ft.TextStyle(size=font, color=color, italic=True)))
        return shapes

    def _corridor(self, index, start: tuple[float, float], end: tuple[float, float]) -> list:
        """Settlements near the line start->end. Depends only on the two points, so a route that did not change is
        looked up instead of searched again (bounded: the least recently used route is dropped)."""
        key = (start, end, id(index))
        found = self._corridor_cache.pop(key, None)
        if found is None:
            found = list(corridor_settlements(index, start, end))
            if len(self._corridor_cache) >= _CORRIDOR_CACHE_SIZE:
                del self._corridor_cache[next(iter(self._corridor_cache))]
        self._corridor_cache[key] = found           # re-inserted last = most recently used
        return found

    def _tile_holder(self, url: str, left: float, top: float, width: float, height: float) -> ft.Container:
        """A positioned tile image. A failed tile is TRANSPARENT (not a dark square), so the coarser imagery kept
        under it stays visible instead of a hole."""
        return ft.Container(
            left=left, top=top, width=width, height=height,
            content=ft.Image(src=url, width=width, height=height, fit=ft.ImageFit.FILL, gapless_playback=True,
                             error_content=ft.Container()),
        )

    @staticmethod
    def _place(holder: ft.Container, left: float, top: float, width: float, height: float) -> None:
        holder.left, holder.top, holder.width, holder.height = left, top, width, height
        holder.content.width, holder.content.height = width, height

    def _build_tiles(self) -> list[ft.Control]:
        """Tile images for the drawn surface at the current zoom (Satellite mode only), bottom to top:

        1. the coarse BASE level (a few tiles, the same at every zoom, so already loaded),
        2. the detailed level the view was at BEFORE the last level change, re-placed for the new view,
        3. the detailed level for the current view.

        Tiles load asynchronously on the client. Without 1 and 2 every change of tile level (every +/- press, every
        pinch that crosses a level) swapped ALL tiles for not-yet-loaded ones, so the whole map was an empty window
        until they arrived. With them, something geographically correct is always underneath.

        A tile that stays on screen keeps the SAME control (keyed by its URL), so the client only moves/resizes it
        instead of destroying and re-creating an Image: zooming or panning within a level does not re-request or
        re-decode tiles already on screen. Tiles that left the surface are dropped from the cache.
        """
        if not self._imagery_active() or not isinstance(self._projection, MercatorProjection):
            self._tile_controls, self._base_tile_controls = {}, {}
            self._retained_tiles, self._current_tiles = [], []
            return []
        proj, sw, sh = self._projection, self._surface_w, self._surface_h
        known = self._tile_controls
        used: dict[str, ft.Container] = {}

        def take(t) -> ft.Container:
            holder = known.get(t.url) or used.get(t.url)
            if holder is None:
                holder = self._tile_holder(t.url, t.left, t.top, t.width, t.height)
            else:
                self._place(holder, t.left, t.top, t.width, t.height)
            used[t.url] = holder
            return holder

        detail = visible_tiles(proj, sw, sh, self._tile_source)
        z = detail[0].z if detail else None
        # 1. coarse base (skipped when the detailed level is already that coarse)
        base: list[ft.Control] = []
        if z is not None and z > self._base_tile_z:
            base = [take(t) for t in visible_tiles(proj, sw, sh, self._tile_source, z=self._base_tile_z)]
        # 3. detailed level for this view
        current = [(t.z, t.x, t.y, take(t)) for t in detail]
        # 2. the level we just left (or the one already kept underneath, while the level has not changed again)
        source_gen = self._current_tiles if self._current_tiles and z is not None and self._current_tiles[0][0] != z \
            else self._retained_tiles
        retained: list[tuple[int, int, int, ft.Container]] = []
        for rz, rx, ry, holder in source_gen:
            if rz == self._base_tile_z or rz == z:
                continue                                 # the base level / current level is already drawn
            left, top, width, height = tile_rect(proj, rz, rx, ry)
            if left > sw or top > sh or left + width < 0 or top + height < 0:
                continue                                 # no longer anywhere near the surface
            url = holder.content.src
            if url in used:
                continue
            self._place(holder, left, top, width, height)
            used[url] = holder
            retained.append((rz, rx, ry, holder))
        self._current_tiles, self._retained_tiles = current, retained
        self._tile_controls = used
        return base + [h for *_, h in retained] + [h for *_, h in current]

    def _rebuild_overlay(self) -> None:
        """Rebuild the canvas shapes, tiles and icon/label markers for the current movements and view.

        While the map is not on screen (another screen is showing, or the full-screen page is closed) nothing is
        built: the need is remembered and one rebuild happens when it is shown again (``resume`` / ``did_mount``).
        """
        if self._suspended:
            self._overlay_dirty = True
            return
        self._canvas.shapes = self._build_map_and_arrow_shapes()
        controls: list[ft.Control] = list(self._build_tiles())
        controls.append(self._canvas)
        controls.extend(self._build_icon_image_controls())
        if self._mode is MapMode.TACTICAL:
            controls.extend(self._build_pin_labels())
        self._overlay_stack.controls = controls
        self._empty_hint.visible = not any(m.has_any_location for m in self._movements)
        self._drawn_signature = (movements_signature(self._movements), map_data.is_loaded())
        self._overlay_dirty = False

    def _label_specs(self) -> list[tuple[str, float, float, float]]:
        """``(text, x, y, icon_px)`` for every place-name label of every plotted movement."""
        specs: list[tuple[str, float, float, float]] = []
        for movement in self._movements:
            icon_px = self._icon_px(movement)
            if movement.has_direction:
                ox, oy = self._to_pixels(movement.origin_point)  # type: ignore[arg-type]
                dx, dy = self._to_pixels(movement.destination_point)  # type: ignore[arg-type]
                if movement.display_origin_name:
                    specs.append((movement.display_origin_name, ox, oy, icon_px))
                if movement.display_destination_name:
                    specs.append((movement.display_destination_name, dx, dy, icon_px))
            elif movement.has_any_location:
                point = movement.origin_point or movement.destination_point
                px, py = self._to_pixels(point)  # type: ignore[arg-type]
                destination_only_name = movement.display_destination_name if movement.origin_point is None else None
                if destination_only_name:
                    # Destination-only report: say plainly that the origin wasn't stated.
                    specs.append((f"Рух на {destination_only_name} (звідки — невідомо)", px, py, icon_px))
                else:
                    name = movement.display_origin_name or movement.display_destination_name
                    if name:
                        specs.append((name, px, py, icon_px))
        return specs

    def _build_pin_labels(self) -> list[ft.Control]:
        """Place-name labels for the original Tactical mode, collision-avoided and kept inside the map."""
        specs = [s for s in self._label_specs() if self._in_window(s[1], s[2], 20)]
        if not specs:
            self._pin_controls = {}
            return []
        font = scaled_size(_PIN_LABEL_FONT, self._text_percent)
        m = self._margin
        anchors: list[tuple[str, float, float]] = []
        for text, x, y, icon_px in specs:
            label_text = f"📍 {text} "
            width = estimate_text_width(label_text, font)
            height = font + 3.0
            anchors.append((label_text, x - width / 2 - 4.0, y - icon_px / 2 - height - 2.0 + font * 0.55))
        controls: list[ft.Control] = []
        used: dict[tuple, ft.Control] = {}
        for placed in place_labels(anchors, font):
            left = max(m, min(placed.label_x, m + self._render_width - placed.width))
            top = max(m, min(placed.label_y, m + self._render_height - placed.height))
            key = (placed.name.strip(), left, top, font)
            control = self._pin_controls.get(key) if key not in used else None
            if control is None:
                control = self._pin_label(placed.name.strip(), left, top, font)
            used[key] = control
            controls.append(control)
        self._pin_controls = used
        return controls

    def _pin_label(self, text: str, left: float, top: float, font: float) -> ft.Control:
        """A small "📍 name" label at an already-resolved position."""
        return ft.Container(
            left=left, top=top,
            content=ft.Container(
                padding=ft.padding.symmetric(horizontal=6, vertical=2), border_radius=6,
                bgcolor=ft.Colors.with_opacity(0.85, theme.BACKGROUND),
                content=ft.Text(text, size=font, color=theme.TEXT_PRIMARY, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ),
        )

    def _handle_tap(self, movement: ThreatMovement) -> None:
        if self._on_movement_tap is not None:
            self._on_movement_tap(movement)

    def _handle_map_tap_up(self, e: ft.TapEvent) -> None:
        """Resolve a tap to a movement icon first, else a district/Region.

        Icons are canvas-drawn, so a tap is matched against each drawn icon's pixel centre within its tap radius --
        closest wins. Otherwise the tap is resolved against a place: district first (same ``district_at_point`` check
        the Alert Map uses), else a plain oblast tap.

        With a selection active in the normal view, a tap that resolves to an oblast OUTSIDE the selection is
        silently ignored (the cropped card can show a sliver of a neighbour). In the whole-country overview every
        oblast is drawn, so every oblast is tappable. Zooming and panning do not change this: taps are resolved
        through the current projection.
        """
        if self._on_open_fullscreen is not None and not self._fullscreen:
            # The small preview card: a tap anywhere on the map opens the dedicated full-screen map, where the
            # icons, oblasts and districts can be tapped with room to see them.
            self._on_open_fullscreen()
            return
        best_movement: Optional[ThreatMovement] = None
        best_dist_sq = float("inf")
        tap_x, tap_y = self.view_to_surface(e.local_x, e.local_y)       # taps are reported in window pixels
        for hx, hy, movement, radius in self._movement_hit_points:
            dist_sq = (tap_x - hx) ** 2 + (tap_y - hy) ** 2
            if dist_sq <= radius ** 2 and dist_sq <= best_dist_sq:
                best_dist_sq = dist_sq
                best_movement = movement
        if best_movement is not None:
            self._handle_tap(best_movement)
            return

        point = self._to_viewbox((tap_x, tap_y))
        region = region_at_point(point)
        if region is None:
            return
        if not self._overview and self._selected_regions and region not in self._selected_regions:
            return
        if (not self._overview and self._mode is not MapMode.SATELLITE and region in self._selected_regions
                and self._on_district_tap is not None):
            district_name = district_at_point(region, point)
            if district_name is not None:
                self._on_district_tap(region, district_name)
                return
        if self._on_region_tap is not None:
            self._on_region_tap(region)


def _arrow_shapes(
    x1: float, y1: float, x2: float, y2: float, color: str, scale_factor: float = 1.0,
) -> list[canvas.Shape]:
    """Build a dashed line + filled triangular arrowhead pointing at (x2, y2).

    ``scale_factor`` (see ``label_layout.scaled_icon_factor``) keeps the
    stroke/arrowhead a consistent, legible size across phone and desktop
    render widths, matching the icons they lead into.
    """
    angle = math.atan2(y2 - y1, x2 - x1)
    head_length = _ARROWHEAD_LENGTH * scale_factor

    back1_x = x2 - head_length * math.cos(angle - _ARROWHEAD_ANGLE)
    back1_y = y2 - head_length * math.sin(angle - _ARROWHEAD_ANGLE)
    back2_x = x2 - head_length * math.cos(angle + _ARROWHEAD_ANGLE)
    back2_y = y2 - head_length * math.sin(angle + _ARROWHEAD_ANGLE)

    line = canvas.Line(
        x1, y1, x2, y2,
        paint=ft.Paint(
            color=color,
            stroke_width=_ARROW_STROKE_WIDTH * scale_factor,
            style=ft.PaintingStyle.STROKE,
            stroke_dash_pattern=[7, 5],
            stroke_cap=ft.StrokeCap.ROUND,
        ),
    )
    head = _StaticPath(
        [
            canvas.Path.MoveTo(x2, y2),
            canvas.Path.LineTo(back1_x, back1_y),
            canvas.Path.LineTo(back2_x, back2_y),
            canvas.Path.Close(),
        ],
        paint=ft.Paint(color=color, style=ft.PaintingStyle.FILL),
    )
    return [line, head]


def _prediction_shapes(x1: float, y1: float, x2: float, y2: float, color: str, scale_factor: float = 1.0) -> list[canvas.Shape]:
    """Build a faint, tightly-dashed "possible further direction" line
    beyond a movement's confirmed destination (x2, y2), extrapolated from
    the confirmed origin (x1, y1) -> destination bearing.

    This is a geometric extrapolation of an explicitly reported bearing,
    never a forecast of an actual future position -- see this constant
    group's docstring above _PREDICTION_OPACITY. Deliberately has no
    arrowhead and no icon at its tip, so it reads unambiguously as
    "beyond what was actually reported", never confusable with the solid
    confirmed arrow drawn by ``_arrow_shapes``.
    """
    dx, dy = x2 - x1, y2 - y1
    extra_x = x2 + dx * _PREDICTION_LENGTH_RATIO
    extra_y = y2 + dy * _PREDICTION_LENGTH_RATIO
    return [
        canvas.Line(
            x2, y2, extra_x, extra_y,
            paint=ft.Paint(
                color=ft.Colors.with_opacity(_PREDICTION_OPACITY, color),
                stroke_width=_PREDICTION_STROKE_WIDTH * scale_factor,
                style=ft.PaintingStyle.STROKE,
                stroke_dash_pattern=_PREDICTION_DASH_PATTERN,
                stroke_cap=ft.StrokeCap.ROUND,
            ),
        )
    ]


def _trail_shapes(points_px: list[tuple[float, float]], color: str, scale_factor: float = 1.0) -> list[canvas.Shape]:
    """Build a faded trail line through a movement's ``position_history``
    (already projected to pixels) leading into its current position.

    Older segments are more transparent (see _TRAIL_MIN/MAX_OPACITY),
    so the trail reads as "recent path", not as N equally-weighted
    points. Expects >= 2 points; the caller only builds this list when
    history is non-empty and appends the current position to it.
    """
    shapes: list[canvas.Shape] = []
    segment_count = len(points_px) - 1
    if segment_count < 1:
        return shapes
    for i in range(segment_count):
        x1, y1 = points_px[i]
        x2, y2 = points_px[i + 1]
        # Later segments (closer to "now") are more opaque.
        t = (i + 1) / segment_count
        opacity = _TRAIL_MIN_OPACITY + (_TRAIL_MAX_OPACITY - _TRAIL_MIN_OPACITY) * t
        shapes.append(
            canvas.Line(
                x1, y1, x2, y2,
                paint=ft.Paint(
                    color=ft.Colors.with_opacity(opacity, color),
                    stroke_width=_TRAIL_STROKE_WIDTH * scale_factor,
                    style=ft.PaintingStyle.STROKE,
                    stroke_cap=ft.StrokeCap.ROUND,
                ),
            )
        )
    return shapes
