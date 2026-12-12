from types import SimpleNamespace as E

import pytest

from app.ui.components.movement_map import MovementMap


def ev(x=200.0, y=200.0, s=1.0, n=2):
    return E(local_focal_point_x=x, local_focal_point_y=y, scale=s, pointer_count=n)


def pinch(m, s):
    m._handle_scale_start(ev())
    m._handle_scale_update(ev(s=s))
    m._handle_scale_end(E())        # no page: commits at once


def test_release_keeps_scale_and_clears_preview():
    m = MovementMap(fullscreen=True)
    pinch(m, 1.7)
    assert 2 ** m.zoom_steps == pytest.approx(1.7)
    assert m._mover.scale is None and m._mover.offset is None


def test_buttons_continue_from_pinch():
    m = MovementMap(fullscreen=True)
    pinch(m, 2.0)
    m.zoom_in()
    assert m.zoom_steps == pytest.approx(2.0)


def test_card_has_tap_only():
    d = MovementMap()._gesture_detector
    assert d.on_tap_up and not d.on_scale_start
