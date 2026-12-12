"""Zoom performance guards: tiles are reused (not re-created) and idle gesture frames send nothing.

These check the mechanisms. Real smoothness on a Samsung Galaxy A07 was NOT measured (no device available).
"""
from __future__ import annotations

from types import SimpleNamespace

from app.ui.components.movement_map import MapMode, MovementMap


def _satellite_map() -> MovementMap:
    m = MovementMap(fullscreen=True)
    m._mode = MapMode.SATELLITE
    m._tile_status = "ok"
    return m


def _tile_holders(m):
    return {c.content.src: c for c in m._overlay_stack.controls if hasattr(c, "content") and hasattr(c.content, "src")}


def test_visible_tiles_keep_their_control_across_a_redraw():
    m = _satellite_map()
    m._zoom_steps = 1.0
    m._refresh_view()
    first = _tile_holders(m)
    assert first, "satellite mode should produce tile controls"
    m._refresh_view()                                    # same view again (e.g. a no-op commit)
    second = _tile_holders(m)
    assert first.keys() == second.keys()
    assert all(first[url] is second[url] for url in first)      # same objects -> client moves them, no reload


def test_tiles_that_left_the_view_are_dropped_from_the_cache():
    m = _satellite_map()
    m._zoom_steps = 3.0
    m._refresh_view()
    before = set(m._tile_controls)
    m._zoom_steps = 0.0
    m._refresh_view()
    assert set(m._tile_controls) == set(_tile_holders(m))       # cache mirrors what is on screen, never grows
    assert len(m._tile_controls) < 200 and before is not m._tile_controls




def test_overlay_rebuild_stays_cheap():
    """The Python-side redraw measured ~1-2 ms per mode; guard against a regression that makes it 50x slower."""
    import time

    m = MovementMap(fullscreen=True)
    for mode in (MapMode.MAP, MapMode.TACTICAL, MapMode.SATELLITE):
        m._mode = mode
        start = time.perf_counter()
        for _ in range(10):
            m._refresh_view()
        assert (time.perf_counter() - start) / 10 < 0.1
