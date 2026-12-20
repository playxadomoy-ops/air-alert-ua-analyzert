"""
One small, reusable builder for "a real icon asset with a subtle glow" --
used everywhere this app shows a threat/status glyph outside the map
itself (the movement list, dialogs, status panels), so they all get the
exact same treatment instead of each call site building its own
Image+BoxShadow combination slightly differently.
"""

from __future__ import annotations

import flet as ft

from app.ui.components.icon_sizing import GLYPH_MAX_PX, GLYPH_MIN_PX, clamp


def icon_glyph(asset_path: str, color: str, size: int = 24) -> ft.Control:
    """A real PNG icon (see ``app.ui.icon_assets``) at list/dialog size
    (20-28px), with the slight glow this project's dark theme calls for.

    ``color`` is the icon's own accent color (e.g.
    ``theme.THREAT_ICON_UAV``) -- used only for the glow tint, so the
    glow always matches the icon it surrounds rather than a fixed,
    generic shadow color.
    """
    # Whatever a call site asks for, the box stays within sane limits, and is clipped to itself: the SVG files
    # have only a viewBox (no width/height), so if a client ever drew one at its 100 px intrinsic size it would
    # be cut off at this box instead of spilling over neighbouring rows.
    size = int(clamp(size, GLYPH_MIN_PX, GLYPH_MAX_PX))
    return ft.Container(
        width=size,
        height=size,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        shadow=ft.BoxShadow(
            spread_radius=0,
            blur_radius=size * 0.5,
            color=ft.Colors.with_opacity(0.45, color),
        ),
        content=ft.Image(src=asset_path, width=size, height=size, fit=ft.ImageFit.CONTAIN),
    )
