"""The dedicated full-screen "Карта руху загроз" page.

It is a real Flet ``View`` pushed on ``page.views`` (not a card, not a dialog): Android's system back button pops
it through ``page.on_view_pop``, and the arrow in the page's own top bar does the same. The page is wrapped in a
``SafeArea`` so the map never sits under the status bar or the system navigation, and the map is sized to the
usable screen (page size minus the safe-area insets) instead of to a card.

The map shown here is the SAME kind of control as on the movement tab (``MovementMap``) with the same callbacks, so
zoom, pan, mode, settlement labels, oblast/district borders, routes and threat markers all behave the same. One
instance is created on first use and kept by :class:`MovementView`, so its zoom, position and mode are still there
the next time the page is opened.
"""

from __future__ import annotations

from typing import Optional

import flet as ft

from app.ui.theme import colors as theme

ROUTE = "/movement-map"
#: Smallest map the page will ask for (a damaged/unknown screen size must never produce a zero-size canvas).
_MIN_SIDE = 240.0


def screen_insets(page: ft.Page) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) system insets of the screen in px, ``(0, 0, 0, 0)`` when the platform reports none."""
    media = getattr(page, "media", None)
    padding = getattr(media, "padding", None) if media is not None else None
    if padding is None:
        return (0.0, 0.0, 0.0, 0.0)

    def value(side: str) -> float:
        raw = getattr(padding, side, 0) or 0
        return float(raw) if isinstance(raw, (int, float)) and raw > 0 else 0.0

    return (value("left"), value("top"), value("right"), value("bottom"))


def compute_viewport(
    page_width: Optional[float], page_height: Optional[float], insets: tuple[float, float, float, float] = (0, 0, 0, 0)
) -> tuple[float, float]:
    """Pixel size of the full-screen map: the whole page minus the safe-area insets, never below a sane minimum."""
    width = float(page_width or 360.0)
    height = float(page_height or 640.0)
    left, top, right, bottom = insets
    return (max(_MIN_SIDE, width - left - right), max(_MIN_SIDE, height - top - bottom))


def viewport_for(page: ft.Page) -> tuple[float, float]:
    return compute_viewport(page.width, page.height, screen_insets(page))


def is_open(page: ft.Page) -> bool:
    """True while the full-screen map page is the top view."""
    return bool(page.views) and page.views[-1].route == ROUTE


def build_view(map_control: ft.Control) -> ft.View:
    """The page itself: edge-to-edge (no page padding), dark background, the map inside a safe area."""
    return ft.View(
        route=ROUTE,
        padding=0,
        spacing=0,
        bgcolor=theme.BACKGROUND,
        controls=[ft.SafeArea(content=map_control, expand=True)],
    )


def open_fullscreen_map(page: ft.Page, movement_view) -> bool:
    """Push the full-screen map page. Returns ``False`` (and does nothing) if it is already open."""
    if is_open(page):
        return False
    fullscreen_map = movement_view.build_fullscreen_map(lambda: close_fullscreen_map(page, movement_view))
    movement_view.prepare_fullscreen(*viewport_for(page))
    page.views.append(build_view(fullscreen_map))
    page.update()
    return True


def close_fullscreen_map(page: ft.Page, movement_view) -> bool:
    """Pop the full-screen page (back button / arrow). Returns ``False`` if it was not open."""
    if not is_open(page):
        return False
    page.views.pop()
    movement_view.finish_fullscreen()
    page.update()
    return True


def refit_open_map(page: ft.Page, movement_view) -> None:
    """The window changed size (rotation, split screen) while the page is open: resize the map to the new screen."""
    fm = getattr(movement_view, "fullscreen_map", None)
    if fm is not None and is_open(page):
        fm.set_viewport(*viewport_for(page))
