"""Pinch / pan preview geometry for the movement map. Pure math, no Flet.

Why this exists
---------------
While the fingers move, the map moves its whole drawn layer on the client with a cheap transform (scale about the
pinch point, then a translation) and only re-draws the real geometry later. The drawn layer used to be exactly as large
as the visible window, so any zoom-OUT (factor < 1) shrank it into a smaller rectangle and any pan slid an edge into
view: the window showed its background around the map ("black space").

The fix has two parts, both described here:

* The drawn layer ("surface") is larger than the visible window ("viewport") by an overscan ``margin`` on every side.
* :func:`clamp_preview` never lets the preview transform expose anything outside the surface, and
  :func:`preview_is_covered` tells the caller when the fingers have asked for more than the surface can show, which is
  the moment to re-draw the real view (a "rebase") instead of previewing.

Coordinates: all points are in SURFACE pixels (origin = top-left of the drawn layer). The viewport is the rectangle
``[margin, margin + view_w] x [margin, margin + view_h]`` inside it. The preview maps a surface point ``p`` to
``anchor + factor * (p - anchor) + translation`` (scale about ``anchor``, then translate), which is the order Flet
applies ``Container.scale`` and ``Container.offset`` in.
"""
from __future__ import annotations

from typing import NamedTuple

#: Overscan on each side, as a fraction of the SHORTER viewport side. Bigger = more pan/zoom-out headroom before a
#: re-draw is needed, but more tiles/shapes to build. 0.5 -> a 360 px wide window gets 180 px on every side.
#: This is also how far one continuous drag can travel before the fingers must lift.
OVERSCAN_RATIO = 0.5
MIN_MARGIN_PX = 24.0
#: Sanity bounds for the raw cumulative pinch scale reported by the platform.
MIN_RAW_SCALE = 0.02
MAX_RAW_SCALE = 64.0
#: The preview is never scaled up by more than this between two re-draws (keeps the client-side layer transform in a
#: range every GPU handles, and keeps imagery from being stretched far beyond its resolution while fingers move).
MAX_PREVIEW_FACTOR = 2.0
#: Largest zoom-in of one uninterrupted pinch on the native viewer.
MAX_GESTURE_SCALE = 4.0
_EPS = 1e-6


class Preview(NamedTuple):
    """A preview transform: scale ``factor`` about the anchor, then translate by (``tx``, ``ty``) pixels."""

    factor: float
    tx: float
    ty: float


def overscan_margin(view_w: float, view_h: float) -> float:
    """Margin (px) added on every side of the viewport to make the drawn surface."""
    return float(round(max(MIN_MARGIN_PX, OVERSCAN_RATIO * min(view_w, view_h))))


def min_covering_factor(view_w: float, view_h: float, margin: float) -> float:
    """Smallest preview factor at which the surface still covers the viewport (for ANY anchor and translation 0)."""
    return max(view_w / (view_w + 2.0 * margin), view_h / (view_h + 2.0 * margin))


def translation_bounds(
    view_w: float, view_h: float, margin: float, anchor: tuple[float, float], factor: float
) -> tuple[float, float, float, float]:
    """``(tx_min, tx_max, ty_min, ty_max)``: the translations for which the scaled surface still covers the viewport.

    Only meaningful for ``factor >= min_covering_factor`` (below it the range is empty: ``min > max``).
    """
    surface_w, surface_h = view_w + 2.0 * margin, view_h + 2.0 * margin
    ax, ay = anchor
    # Transformed surface spans [a(1-f)+t, a+f(S-a)+t] and must contain [margin, margin+view].
    tx_max = margin - ax * (1.0 - factor)
    tx_min = margin + view_w - ax - factor * (surface_w - ax)
    ty_max = margin - ay * (1.0 - factor)
    ty_min = margin + view_h - ay - factor * (surface_h - ay)
    return tx_min, tx_max, ty_min, ty_max


def preview_is_covered(
    view_w: float, view_h: float, margin: float, anchor: tuple[float, float], factor: float, tx: float, ty: float
) -> bool:
    """True if previewing exactly (factor, tx, ty) leaves no part of the viewport uncovered."""
    if factor > MAX_PREVIEW_FACTOR + _EPS:
        return False
    tx_min, tx_max, ty_min, ty_max = translation_bounds(view_w, view_h, margin, anchor, factor)
    return (tx_min - _EPS <= tx <= tx_max + _EPS) and (ty_min - _EPS <= ty <= ty_max + _EPS)


def clamp_preview(
    view_w: float, view_h: float, margin: float, anchor: tuple[float, float], factor: float, tx: float, ty: float
) -> Preview:
    """The closest preview to what the fingers asked for that NEVER exposes anything outside the surface.

    The factor is limited to ``[min_covering_factor, MAX_PREVIEW_FACTOR]``; the translation is then limited to the
    range that keeps the viewport covered. The result is always safe to send to the client.
    """
    low = min_covering_factor(view_w, view_h, margin)
    f = max(low, min(MAX_PREVIEW_FACTOR, factor))
    tx_min, tx_max, ty_min, ty_max = translation_bounds(view_w, view_h, margin, anchor, f)
    # At f == low the bounds can invert by float noise; collapse them to their midpoint.
    if tx_min > tx_max:
        tx_min = tx_max = (tx_min + tx_max) / 2.0
    if ty_min > ty_max:
        ty_min = ty_max = (ty_min + ty_max) / 2.0
    return Preview(f, max(tx_min, min(tx_max, tx)), max(ty_min, min(ty_max, ty)))


def covers_viewport(
    view_w: float, view_h: float, margin: float, anchor: tuple[float, float], preview: Preview
) -> bool:
    """Independent check, straight from the transformed corners, that ``preview`` leaves the viewport fully covered."""
    surface_w, surface_h = view_w + 2.0 * margin, view_h + 2.0 * margin
    ax, ay = anchor
    left = ax + preview.factor * (0.0 - ax) + preview.tx
    right = ax + preview.factor * (surface_w - ax) + preview.tx
    top = ay + preview.factor * (0.0 - ay) + preview.ty
    bottom = ay + preview.factor * (surface_h - ay) + preview.ty
    return (left <= margin + 1e-6 and right >= margin + view_w - 1e-6
            and top <= margin + 1e-6 and bottom >= margin + view_h - 1e-6)
