"""Icon sizes in logical pixels, all in one place and all hard-clamped.

Why this module exists
----------------------
The threat icons are SVG files whose silhouette fills its whole 100x100 viewBox, so an icon's visible size is
exactly the size of the box it is drawn in. The map used to derive that box from the map's zoom factor
(``scaled_icon_factor``, 0.85..1.3) times the track-ring diameter times a per-type multiplier, with NO absolute limit:
a zoomed-in oblast produced boxes of up to ~53 px on a ~300 px wide map (the old vector glyph was ~26 px long), and
the box also fed the overlap-resolution and tap radius. Nothing could keep a size sane if one factor changed.

Here every size is ``clamp(base * factor, MIN, MAX)`` so the result can never leave its range, whatever the zoom,
threat type or user preference. The user preference only moves the base inside that range.
"""

from __future__ import annotations

#: The map's own zoom response uses the same reference scale as the label sizing (``label_layout``):
#: render scale of the narrowest supported phone (240 px / 762 viewBox units).
_ZOOM_REFERENCE_SCALE = 240.0 / 762.0
_ZOOM_GROWTH_CAP = 2.4

# --- Movement icons on the map ---------------------------------------------
#: Box size of a default-size movement icon (px) at zoom factor 1.0.
MAP_ICON_BASE_PX = 28.0
#: Absolute limits of a map icon box, whatever the zoom, type or preference. 44 px is also about the smallest
#: comfortable touch target, so nothing larger is ever needed.
MAP_ICON_MIN_PX = 16.0
MAP_ICON_MAX_PX = 44.0
#: Zoom response for a selected-oblast crop (the map is magnified): icons grow slightly with the magnification,
#: from ZOOM_MIN (a wide selection) up to ZOOM_MAX (a single small oblast).
_CROP_ZOOM_MIN = 0.90
_CROP_ZOOM_MAX = 1.15
#: Whole-country overview: many movements share the map, so icons are drawn smaller.
OVERVIEW_ZOOM_FACTOR = 0.78

#: Relative size per threat type (the Shahed/UAV is the most frequently reported, so it stays the most visible).
SHAHED_MULTIPLIER = 1.18
CRUISE_MULTIPLIER = 0.9

# --- Normal vs full-screen presentation --------------------------------------
#: The factor comes from the map CONTAINER (geometric mean of its sides, so portrait and landscape agree), not from the
#: device screen. The card keeps its usual size (factor 1.0) unless the container is really small.
_CARD_REFERENCE_SIDE = 260.0
_CARD_FACTOR_MIN = 0.85
_FULLSCREEN_REFERENCE_SIDE = 400.0
_FULLSCREEN_FACTOR_MIN = 1.2
_FULLSCREEN_FACTOR_MAX = 1.4
#: Above this many plotted targets the full-screen enlargement tapers off, so a busy map does not turn into a pile.
FULLSCREEN_CROWD_TARGETS = 20
#: Absolute limit of a full-screen icon box (the card limit stays MAP_ICON_MAX_PX).
FULLSCREEN_ICON_MAX_PX = 56.0

# --- Icons in lists and dialogs ----------------------------------------------
LIST_ICON_BASE_PX = 24
LIST_ICON_MIN_PX = 16
LIST_ICON_MAX_PX = 36
GENERAL_ICON_BASE_PX = 20
GENERAL_ICON_MIN_PX = 14
GENERAL_ICON_MAX_PX = 30
#: ``icon_glyph`` accepts any size from callers; this is the outer guard so no call site can render a huge icon.
GLYPH_MIN_PX = 12
GLYPH_MAX_PX = 36

#: Tap target around a map icon, never smaller than a finger-sized circle.
MIN_TAP_RADIUS_PX = 22.0


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def crop_zoom_factor(scale: float) -> float:
    """Icon factor for a selected-oblast crop, 0.90..1.15, rising with the map's magnification."""
    ratio = scale / _ZOOM_REFERENCE_SCALE if _ZOOM_REFERENCE_SCALE else 1.0
    ratio = max(1.0, min(ratio, _ZOOM_GROWTH_CAP))
    t = (ratio - 1.0) / (_ZOOM_GROWTH_CAP - 1.0)
    return _CROP_ZOOM_MIN + (_CROP_ZOOM_MAX - _CROP_ZOOM_MIN) * t


def display_factor(width: float, height: float, *, fullscreen: bool, targets: int = 0) -> float:
    """Icon size factor for a map container of ``width`` x ``height`` px showing ``targets`` plotted movements."""
    side = (max(0.0, width) * max(0.0, height)) ** 0.5
    if not fullscreen:
        return clamp(side / _CARD_REFERENCE_SIDE, _CARD_FACTOR_MIN, 1.0)
    factor = clamp(side / _FULLSCREEN_REFERENCE_SIDE, _FULLSCREEN_FACTOR_MIN, _FULLSCREEN_FACTOR_MAX)
    if targets > FULLSCREEN_CROWD_TARGETS:
        factor = 1.0 + (factor - 1.0) * FULLSCREEN_CROWD_TARGETS / targets
    return factor


def map_icon_px(
    percent: int, scale: float, *, overview: bool = False, type_multiplier: float = 1.0, zoom_steps: float = 0.0,
    display: float = 1.0,
) -> float:
    """Box size (px) of one movement icon on the map.

    ``percent`` is the user's movement-icon preference, ``scale`` the map's pixels-per-viewBox-unit,
    ``overview`` whether the whole-country overview is the default view, ``zoom_steps`` how many doublings the user
    has zoomed in. In the overview many movements share the map so icons start smaller, and grow back to the normal
    size over the first 3 doublings of zoom. With the default ``display`` of 1.0 the result is
    in ``[MAP_ICON_MIN_PX, MAP_ICON_MAX_PX]``; see :func:`display_factor` for the full-screen enlargement.
    """
    crop = crop_zoom_factor(scale)
    if overview:
        blend = max(0.0, min(1.0, zoom_steps / 3.0))
        zoom = OVERVIEW_ZOOM_FACTOR + (crop - OVERVIEW_ZOOM_FACTOR) * blend
    else:
        zoom = crop
    size = clamp(MAP_ICON_BASE_PX * (percent / 100.0) * zoom * type_multiplier, MAP_ICON_MIN_PX, MAP_ICON_MAX_PX)
    # ``display`` is applied AFTER the clamp so the proportions between threat types survive in both presentations.
    return round(clamp(size * display, MAP_ICON_MIN_PX, FULLSCREEN_ICON_MAX_PX), 1)


def tap_radius_px(icon_px: float) -> float:
    """Tap radius around an icon centre: generous, but never below a finger-sized circle."""
    return max(MIN_TAP_RADIUS_PX, icon_px * 0.75)


def list_icon_px(movement_percent: int) -> int:
    """Size (px) of a movement icon in the active-messages list and the movement dialog."""
    return int(round(clamp(LIST_ICON_BASE_PX * (movement_percent / 100.0), LIST_ICON_MIN_PX, LIST_ICON_MAX_PX)))


def general_icon_px(general_percent: int) -> int:
    """Size (px) of the other status icons (alert dialogs)."""
    return int(round(clamp(GENERAL_ICON_BASE_PX * (general_percent / 100.0), GENERAL_ICON_MIN_PX, GENERAL_ICON_MAX_PX)))
