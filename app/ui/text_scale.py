"""Scale the text of a control tree by a percentage, always relative to each Text's ORIGINAL size.

Flet 0.28.3 has no page-wide text scale factor and every ``ft.Text`` here carries an explicit ``size``, so a size
preference has to be applied control by control. The first time a Text is seen its original size is remembered on
the control; every later call computes from that remembered size, so repeated changes (110% -> 90% -> 100%) never
drift or compound, and 100% restores the exact original sizes.
"""

from __future__ import annotations

from typing import Optional

import flet as ft

_BASE_ATTR = "_ui_base_size"
#: Smallest size a Text is ever given, whatever the percentage.
MIN_TEXT_PX = 9.0


def scaled_size(base: float, percent: int) -> float:
    """``base`` scaled by ``percent`` (rounded to 0.5 px), never below :data:`MIN_TEXT_PX`."""
    return max(MIN_TEXT_PX, round(base * percent / 100.0 * 2) / 2)


def _children(control: object) -> list:
    found: list = []
    for attr in ("content", "controls"):
        sub = getattr(control, attr, None)
        if sub is None:
            continue
        found.extend(sub if isinstance(sub, (list, tuple)) else [sub])
    return found


def apply_text_scale(root: Optional[ft.Control], percent: int) -> None:
    """Set every ``ft.Text`` under ``root`` to its remembered original size times ``percent``. Does not call ``update()``."""
    if root is None:
        return
    stack, seen = [root], set()
    while stack:
        control = stack.pop()
        if id(control) in seen:
            continue
        seen.add(id(control))
        if isinstance(control, ft.Text):
            base = getattr(control, _BASE_ATTR, None)
            if base is None:
                base = control.size if isinstance(control.size, (int, float)) else 14.0
                setattr(control, _BASE_ATTR, float(base))
            control.size = scaled_size(float(base), percent)
        stack.extend(_children(control))


def base_size(text: ft.Text) -> Optional[float]:
    """The remembered original size of ``text`` (``None`` if it was never scaled)."""
    return getattr(text, _BASE_ATTR, None)


def remember_base_size(text: ft.Text, size: Optional[float] = None) -> None:
    """Record ``size`` (default: the text's current size) as its ORIGINAL size.

    Components that later set a Text's ``size`` themselves (e.g. to fit a number into a tile) call this first, so a
    later :func:`apply_text_scale` still scales from the design size and not from a size that was already shrunk.
    """
    value = size if size is not None else (text.size if isinstance(text.size, (int, float)) else 14.0)
    setattr(text, _BASE_ATTR, float(value))
