"""Regression: "GestureDetector should have at least one event handler defined" (red error on the map screen).

Flet 0.28.3 (gesture_detector.dart) draws that error for a GestureDetector with none of its handler flags set. These
tests apply the same rule to the control tree of the REAL ``main()``. No Flutter engine is involved.
"""
import asyncio
from types import SimpleNamespace

import flet as ft
import pytest

from app.ui.components.movement_map import MovementMap

from .test_interface_settings_and_wiring import _run_main

_HANDLERS = [
    "onHover", "onEnter", "onExit", "onTap", "onTapDown", "onTapUp", "onSecondaryTap", "onSecondaryTapDown",
    "onSecondaryTapUp", "onLongPressStart", "onLongPressEnd", "onSecondaryLongPressStart",
    "onSecondaryLongPressEnd", "onDoubleTap", "onDoubleTapDown", "onHorizontalDragStart", "onHorizontalDragUpdate",
    "onHorizontalDragEnd", "onVerticalDragStart", "onVerticalDragUpdate", "onVerticalDragEnd", "onPanStart",
    "onPanUpdate", "onPanEnd", "onScaleStart", "onScaleUpdate", "onScaleEnd", "onMultiTap", "onMultiLongPress",
    "onScroll", "mouseCursor",
]


@pytest.fixture(autouse=True)
def _unmounted_updates(monkeypatch):
    """The mocked page never mounts controls, so ``update()`` has nowhere to send; only the tree is inspected."""
    monkeypatch.setattr(ft.Control, "update", lambda self: None)


def _walk(control):
    yield control
    for child in control._get_children():
        yield from _walk(child)


def _assert_no_empty_detector(*roots):
    detectors = [c for r in roots for c in _walk(r) if isinstance(c, ft.GestureDetector)]
    assert detectors, "nothing was checked"
    empty = [d for d in detectors if not any(d._get_attr(name) for name in _HANDLERS)]
    assert not empty, f"GestureDetector without handlers around: {[type(d.content).__name__ for d in empty]}"


def _try_to_zoom(card):
    """Everything a user could do to zoom the card: press any zoom button on it, pinch any viewer on it."""
    for c in list(_walk(card)):
        if isinstance(c, ft.IconButton) and c.tooltip == "Збільшити":
            asyncio.run(c.on_click(None))
        if isinstance(c, ft.InteractiveViewer):
            def ev(scale):
                return SimpleNamespace(pointer_count=2, scale=scale,
                                       local_focal_point=SimpleNamespace(x=100.0, y=80.0))
            for handler, scale in ((c.on_interaction_start, 1.0), (c.on_interaction_update, 2.0),
                                   (c.on_interaction_end, 1.0)):
                asyncio.run(handler.handler(ev(scale)) if hasattr(handler, "handler") else handler(ev(scale)))


def _app():
    _, page, made, tasks, _ = _run_main()
    view = made["MovementView"]
    dots = [c for r in page.controls for c in _walk(r)
            if isinstance(c, ft.GestureDetector) and isinstance(c.content, ft.Container) and c.content.width == 8]
    assert len(dots) == 3
    return page, view, dots


def test_zooming_on_the_movement_screen_never_leaves_an_empty_detector():
    page, view, dots = _app()
    dots[1].on_tap_up(None)                       # "Рух загроз"
    _try_to_zoom(view.movement_map)
    _assert_no_empty_detector(*page.controls, view)


def test_even_a_zoom_lock_notification_cannot_strip_the_swipe_detector():
    page, view, dots = _app()
    dots[1].on_tap_up(None)
    view.movement_map.zoom_in()                   # programmatic only: the card has no UI for it
    _assert_no_empty_detector(*page.controls, view)
    for dot in (dots[0], dots[1], dots[2], dots[1]):
        dot.on_tap_up(None)
        _assert_no_empty_detector(*page.controls, view)


def test_every_detector_keeps_a_handler_through_fullscreen_round_trips():
    page, view, dots = _app()
    dots[1].on_tap_up(None)
    for _ in range(3):
        view.movement_map._handle_map_tap_up(SimpleNamespace(local_x=100.0, local_y=80.0))
        fm = view.fullscreen_map
        _assert_no_empty_detector(*page.controls, view, fm)
        fm.zoom_in()
        _assert_no_empty_detector(*page.controls, view, fm)
        fm.reset_view()
        fm.zoom_in()
        page.on_view_pop(None)
        _assert_no_empty_detector(*page.controls, view)
        assert view.movement_map.zoom_steps == 0.0


def test_the_card_has_no_viewer_and_no_zoom_buttons_but_still_opens_fullscreen():
    opened = []
    card = MovementMap(on_open_fullscreen=lambda: opened.append(True))
    controls = list(_walk(card))
    assert not any(isinstance(c, ft.InteractiveViewer) for c in controls)
    assert card._zoom_in_button not in controls and card._zoom_out_button not in controls
    assert card._surface_stack.clip_behavior == ft.ClipBehavior.HARD_EDGE      # the overscan must not spill out
    card._gesture_detector.on_tap_up(SimpleNamespace(local_x=1.0, local_y=1.0))
    assert opened == [True]
    for change in (lambda: card.resize(412), lambda: card.set_card_height(300), lambda: card.set_overview(True),
                   card.suspend, card.resume):
        change()
        assert card._gesture_detector.content is card._surface_stack
        _assert_no_empty_detector(card)


def test_fullscreen_keeps_pinch_drag_and_zoom_buttons():
    fm = MovementMap(fullscreen=True)
    controls = list(_walk(fm))
    viewer = fm._gesture_detector.content
    assert isinstance(viewer, ft.InteractiveViewer) and viewer.scale_enabled
    assert fm._zoom_in_button in controls and fm._zoom_out_button in controls
    assert viewer.on_interaction_start and viewer.on_interaction_update and viewer.on_interaction_end
    fm.zoom_in()
    assert fm._viewer.pan_enabled
    _assert_no_empty_detector(fm)
