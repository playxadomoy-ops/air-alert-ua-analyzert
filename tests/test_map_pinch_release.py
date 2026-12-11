"""Releasing a pinch must not change the scale again.

Drives a REAL ``flet.Page`` over a connection that records every message in order. No Flutter engine is involved:
this proves what is sent to the client, not what a phone renders.
"""
import asyncio
import json
from types import SimpleNamespace

import flet as ft
import pytest
from flet.core.interactive_viewer import InteractiveViewerInteractionUpdateEvent
from flet.core.protocol import PageCommandsBatchResponsePayload

from app.ui.components.movement_map import MapMode, MovementMap


class Recorder:
    def __init__(self):
        self.sent, self._n = [], 0
        self.pubsubhub = SimpleNamespace()

    def send_commands(self, session_id, commands):
        results = []
        for command in commands:
            if command.name == "add":
                ids = [f"_{self._n + i}" for i in range(len(command.commands))]
                self._n += len(ids)
                results.append(" ".join(ids))
        self.sent.append(("batch", commands))
        return PageCommandsBatchResponsePayload(results=results, error="")

    def send_command(self, session_id, command):
        self.sent.append((command.name, command))
        return SimpleNamespace(result="", error="")


def _ev(x, y, scale=1.0, pointers=2):
    data = json.dumps({"pc": pointers, "lfp_x": x, "lfp_y": y, "fp_x": x, "fp_y": y, "s": scale})
    return InteractiveViewerInteractionUpdateEvent(
        SimpleNamespace(target="1", name="u", data=data, control=None, page=None))


def _mounted(mode=MapMode.MAP, steps=0):
    conn = Recorder()
    page = ft.Page(conn, "s", asyncio.new_event_loop())
    m = MovementMap(fullscreen=True)
    m.set_viewport(360, 740)
    page.add(m)
    m.set_map_mode(mode)
    for _ in range(steps):
        m.zoom_in()
    page.run_task = lambda handler, *a: m._commit_gesture(m._commit_token)   # no real delay
    conn.sent.clear()
    return m, conn


def _pinch(m, scale):
    m._handle_scale_start(_ev(180, 370))
    for i in range(1, 11):
        m._handle_scale_update(_ev(180, 370, scale ** (i / 10)))
    m._handle_scale_end(None)


@pytest.mark.parametrize("mode", list(MapMode))
@pytest.mark.parametrize("scale", [1.37, 2.6, 0.8])
def test_release_keeps_the_exact_scale_and_sends_no_viewer_command(mode, scale):
    m, conn = _mounted(mode, steps=1)
    before, old_viewer = m._projection.pixels_per_unit, m._viewer
    _pinch(m, scale)
    assert m._projection.pixels_per_unit == pytest.approx(before * scale, rel=1e-9)
    assert [kind for kind, _ in conn.sent if kind != "batch"] == []          # no reset / zoom command
    assert m._viewer is not old_viewer and m._gesture_detector.content is m._viewer
    # the first message that changes the picture also removes the transformed viewer
    first = conn.sent[0][1]
    assert any(c.name == "remove" and old_viewer.uid in c.values for c in first)
    assert any(c.name == "add" for c in first)


def test_reused_layers_stay_attached_over_repeated_gestures():
    m, _ = _mounted()
    for scale in (1.5, 1.3, 0.9, 1.2):
        _pinch(m, scale)
        for control in (m._viewer, m._surface_stack, m._world_layer, m._overlay_stack, m._canvas):
            assert control.page is m.page and control.uid in m.page.index
        m._world_layer.update()                      # what a threat update does
    m.zoom_in()
    m.zoom_out()


def test_buttons_without_a_gesture_keep_the_same_viewer():
    m, _ = _mounted()
    viewer = m._viewer
    m.zoom_in()
    m.zoom_out()
    assert m._viewer is viewer


def test_leftover_finger_at_default_zoom_does_not_move_the_map():
    """After a pinch from the default view one finger stays down; the client does not pan then."""
    m, _ = _mounted()
    m.page.run_task = lambda *a: None
    m._handle_scale_start(_ev(180, 370))
    m._handle_scale_update(_ev(180, 370, 1.5))
    m._handle_scale_end(None)
    pinched = m._native
    m._handle_scale_start(_ev(200, 300, pointers=1))
    m._handle_scale_update(_ev(260, 380, 1.0, pointers=1))
    assert m._native == pinched


def test_card_inside_the_movement_tab_where_the_parent_updates_first():
    """From the default zoom the tab turns page scrolling off, which sends the map before the map's own update."""
    from app.ui.views.movement_view import MovementView

    conn = Recorder()
    page = ft.Page(conn, "s", asyncio.new_event_loop())
    view = MovementView()
    page.add(view)
    m = view.movement_map
    page.run_task = lambda handler, *a: m._commit_gesture(m._commit_token)
    old_viewer = m._viewer
    conn.sent.clear()
    _pinch(m, 1.8)
    assert m.is_zoomed and [kind for kind, _ in conn.sent if kind != "batch"] == []
    assert any(c.name == "remove" and old_viewer.uid in c.values for c in conn.sent[0][1])
    assert m._viewer.page is page and m._world_layer.page is page and m._viewer.pan_enabled
