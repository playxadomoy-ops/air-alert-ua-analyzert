"""Pick a font size at which a short text (a number, a percentage, a clock, a single word) fits a given width.

Why this exists
---------------
Flet 0.28.3 has no ``FittedBox`` and no way to measure rendered text. A big number in a fixed-size tile therefore
either fits by luck or is cut off / pushed over the card edge on a narrower phone (the Home overflow bug). The
only portable fix is to work out the size BEFORE drawing: estimate the text's width from its characters and shrink
the font until the estimate fits the room the tile really has.

The estimate is deliberately a little pessimistic (about 6 % wider than the Roboto metrics Flutter uses on
Android), so the chosen size errs towards "slightly smaller" and never towards "clipped". It is a pure function of
its arguments: it is tested without a device, and it does NOT claim to reproduce a real renderer's metrics.
"""

from __future__ import annotations

import math

#: Advance widths in em, rounded UP from Roboto's regular weight. Anything not listed counts as a letter.
_EM_DIGIT = 0.60
_EM_PERCENT = 0.80
_EM_COLON = 0.28
_EM_PUNCT = 0.30
_EM_SPACE = 0.28
_EM_DASH = 0.38
_EM_LETTER = 0.62
_EM_UPPER = 0.70
#: Heavier weights are a little wider.
_BOLD_FACTOR = 1.04
_HEAVY_FACTOR = 1.08

#: Never go below this: a number smaller than this is not readable on a phone.
MIN_FIT_PX = 9.0


def estimated_width(text: str, size: float, *, weight: str = "regular", letter_spacing: float = 0.0) -> float:
    """Estimated rendered width (px) of ``text`` at font ``size`` (single line, no wrapping).

    ``weight`` is ``"regular"``, ``"bold"`` (w600-w700) or ``"heavy"`` (w800+).
    """
    if not text or size <= 0:
        return 0.0
    em = 0.0
    for ch in text:
        if ch.isdigit():
            em += _EM_DIGIT
        elif ch == "%":
            em += _EM_PERCENT
        elif ch == ":":
            em += _EM_COLON
        elif ch in ".,;!'’":
            em += _EM_PUNCT
        elif ch == " ":
            em += _EM_SPACE
        elif ch in "-–—·":
            em += _EM_DASH
        elif ch.isupper():
            em += _EM_UPPER
        else:
            em += _EM_LETTER
    factor = {"bold": _BOLD_FACTOR, "heavy": _HEAVY_FACTOR}.get(weight, 1.0)
    return em * size * factor + letter_spacing * len(text)


def fit_font_size(
    text: str,
    max_width: float,
    preferred: float,
    *,
    min_size: float = MIN_FIT_PX,
    weight: str = "regular",
    letter_spacing: float = 0.0,
) -> float:
    """The largest size <= ``preferred`` (rounded down to 0.5 px) whose estimated width fits ``max_width``.

    Never returns more than ``preferred`` and never less than ``min_size`` (if even ``min_size`` does not fit, the
    caller's ellipsis/wrap settings are the last line of defence). A non-finite or non-positive ``max_width`` gives
    ``min_size``.
    """
    if not math.isfinite(preferred) or preferred <= 0:
        return min_size
    if not math.isfinite(max_width) or max_width <= 0:
        return min(preferred, min_size)
    needed = estimated_width(text, preferred, weight=weight, letter_spacing=letter_spacing)
    if needed <= max_width:
        return preferred
    # Width is linear in size apart from the letter-spacing term, so scale and then verify downwards.
    size = preferred * max_width / needed
    size = math.floor(size * 2) / 2
    while size > min_size and estimated_width(text, size, weight=weight, letter_spacing=letter_spacing) > max_width:
        size -= 0.5
    return max(min_size, min(preferred, size))


def longest_word(text: str) -> str:
    """The longest whitespace-separated word of ``text`` (``""`` for empty text): what must fit on one line."""
    words = text.split()
    return max(words, key=len) if words else ""
