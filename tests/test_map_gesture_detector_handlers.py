"""Regression: "GestureDetector should have at least one event handler defined" (red error on the map screen).

Flet 0.28.3 (gesture_detector.dart) draws that error for a GestureDetector with none of its handler flags set. These
tests apply the same rule to the control tree of the REAL ``main()``. No Flutter engine is involved.
"""
from types import SimpleNamespace

import flet as ft
import pytest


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


def _app():
    _, page, made, tasks, _ = _run_main()
    view = made["MovementView"]
    dots = [c for r in page.controls for c in _walk(r)
            if isinstance(c, ft.GestureDetector) and isinstance(c.content, ft.Container) and c.content.width == 8]
    assert len(dots) == 3
    return page, view, dots


def test_the_app_never_has_an_empty_detector_through_screen_swipes_and_fullscreen():
    page, view, dots = _app()
    for dot in (dots[1], dots[0], dots[2], dots[1]):
        dot.on_tap_up(None)
        _assert_no_empty_detector(*page.controls, view)
    for _ in range(3):
        view.movement_map._handle_console(SimpleNamespace(message='AAMAP:{"t":"open"}'))
        _assert_no_empty_detector(*page.controls, view, view.fullscreen_map)
        page.on_view_pop(None)
        _assert_no_empty_detector(*page.controls, view)
