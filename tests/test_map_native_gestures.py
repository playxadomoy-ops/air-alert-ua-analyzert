"""Pan/pinch run in Flutter's InteractiveViewer; Python mirrors them and redraws afterwards.
These check the Python side only. They say nothing about frame rate on a phone."""
import asyncio
import inspect
import json
from types import SimpleNamespace

import flet as ft
import pytest
from flet.core.interactive_viewer import InteractiveViewerInteractionUpdateEvent

import app.ui.components.movement_map as mm
from app.ui.components.movement_map import MapMode, MovementMap

VIEW = (360.0, 740.0)


def _map(mode=MapMode.MAP, steps=2):
    m = MovementMap(fullscreen=True)
    m.set_viewport(*VIEW)
    m.set_map_mode(mode)
    for _ in range(steps):
        m.zoom_in()
    return m


def _ev(x, y, scale=1.0, pc=2):
    """A REAL Flet event object, so field names cannot silently drift."""
    data = json.dumps({"pc": pc, "lfp_x": x, "lfp_y": y, "fp_x": x, "fp_y": y, "s": scale})
    return InteractiveViewerInteractionUpdateEvent(
        SimpleNamespace(target="1", name="u", data=data, control=None, page=None))


@pytest.mark.parametrize("mode", list(MapMode))
def test_mirror_never_leaves_the_drawn_surface_and_draws_nothing_while_fingers_move(mode):
    m = _map(mode)
    key = m._projection.cache_key
    m._handle_scale_start(_ev(180, 370))
    for i in range(60):
        m._handle_scale_update(_ev(180 + 20 * i, 370 - 15 * i, 0.95 ** i))
        s, tx, ty = m._native
        for t, size in ((tx, VIEW[0]), (ty, VIEW[1])):
            assert -s * m._margin + t <= 1e-6 and s * (size + m._margin) + t >= size - 1e-6
        assert m._projection.cache_key == key
    m._handle_scale_end(None)
    assert m._projection.cache_key != key and m._native == (1.0, 0.0, 0.0)


@pytest.mark.parametrize("scale", [0.7, 1.0, 1.8])
def test_point_under_the_fingers_ends_up_under_them(scale):
    m = _map()
    lat, lon = m._projection.pixel_to_lat_lon(m.view_to_surface(150, 300))
    m._handle_scale_start(_ev(150, 300))
    m._handle_scale_update(_ev(190, 330, scale))
    m._handle_scale_end(None)
    assert m.surface_to_view(*m._projection.lat_lon_to_pixel(lat, lon)) == pytest.approx((190, 330), abs=1.0)


def test_a_second_gesture_before_the_redraw_accumulates():
    m = _map()
    pending = []
    page = SimpleNamespace(run_task=pending.append)
    type_ = type(m)
    original = type_.page
    type_.page = property(lambda self: page)
    try:
        for _ in range(2):
            m._handle_scale_start(_ev(100, 100, pc=1))
            m._handle_scale_update(_ev(130, 100, pc=1))
            m._handle_scale_end(None)
    finally:
        type_.page = original
    assert len(pending) == 2 and m._native[1] == pytest.approx(60.0)


@pytest.mark.parametrize("action", ["zoom_in", "reset_view", "suspend"])
def test_buttons_and_hiding_drop_a_gesture_in_progress(action):
    m = _map()
    m._handle_scale_start(_ev(100, 100))
    m._handle_scale_update(_ev(140, 100, 1.3))
    getattr(m, action)()
    assert m._gesture is None and m._native == (1.0, 0.0, 0.0)


def test_viewer_configuration_and_ordered_handlers():
    m = MovementMap(fullscreen=True)
    v = m._viewer
    assert v.scale_enabled and not v.pan_enabled and v.min_scale == 1.0
    m.zoom_in()
    assert v.pan_enabled and v.min_scale == pytest.approx(0.5, abs=0.2)
    assert isinstance(m._gesture_detector.content, ft.InteractiveViewer)
    for h in (v.on_interaction_start, v.on_interaction_update, v.on_interaction_end):
        assert inspect.iscoroutinefunction(h)


@pytest.mark.parametrize("scale, delay", [(1.0, 0.15), (1.4, 0.35), (0.8, 0.35)])
def test_a_pinch_waits_longer_than_a_drag_before_redrawing(monkeypatch, scale, delay):
    m, pending, slept = _map(), [], []
    monkeypatch.setattr(type(m), "page", property(lambda self: SimpleNamespace(run_task=pending.append)))

    async def sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(mm.asyncio, "sleep", sleep)
    m._handle_scale_start(_ev(100, 100))
    m._handle_scale_update(_ev(130, 100, scale))
    m._handle_scale_end(None)
    monkeypatch.setattr(m, "_commit_gesture", lambda token: None)
    asyncio.run(pending[0]())
    assert slept == [delay]


@pytest.mark.parametrize("size", [(360.0, 740.0), (740.0, 360.0), (330.0, 420.0)])
def test_map_content_sits_in_its_own_repaint_layer_at_full_surface_size(size):
    m = _map()
    m.set_viewport(*size)
    layer, world = m._repaint_layer, m._world_layer
    assert world.content is layer and layer.controls == [m._overlay_stack]
    assert layer.item_extent == world.height == m._overlay_stack.height
    assert world.width == m._overlay_stack.width
    assert world.ignore_interactions and layer.padding == ft.padding.all(0)
