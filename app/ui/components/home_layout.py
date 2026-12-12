"""Sizes of the Home cards, as pure functions of the available width.

The design values below are the ORIGINAL Home design (the interface the app had before the Nov 23 "UI fixes"
release changed the card layout): a clock box on the left of the status card, two 84 x 64 indicator tiles on the
right, 15 px status words, a 32 px clock, 30 px counters. They are restored unchanged.

Why the original overflowed, and what is different now
------------------------------------------------------
The original card put the clock box and both indicator columns in one non-wrapping row. Each indicator column was
as wide as its widest child, and the status word (15 px bold, e.g. "Активна загроза") is ~130 px wide, so the row
wanted ~410 px inside a ~290 px card on a 360 dp phone: the right-hand indicator and the percentage were pushed
over the edge. Here each indicator column has a FIXED width (the tile plus a little slack), its text wraps inside
that width, and every size is computed so that the whole row fits the width the card really has. On a phone wide
enough for the original sizes nothing changes; on a narrower one the clock and the tiles shrink together,
proportionally, instead of overflowing.

Nothing here measures a real renderer. The numbers come from :mod:`app.ui.fit_text` estimates, which are
deliberately pessimistic; the tests prove the budgets add up, not how a specific phone draws them.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ui.fit_text import MIN_FIT_PX, fit_font_size, longest_word
from app.ui.text_scale import scaled_size
from app.ui.theme import colors as theme

# --- The original design values -------------------------------------------------------------------------------
TILE_W = 84.0
TILE_H = 64.0
CLOCK_FONT = 32.0
CLOCK_LETTER_SPACING = 1.5
CLOCK_PAD_H = 18.0
CLOCK_PAD_V = 14.0
CLOCK_BORDER = 1.5
PERCENT_FONT = 26.0
STATUS_FONT = 15.0
LABEL_FONT = 10.0
#: Padding of the status card (the original design used 20; ``theme.CARD_PADDING`` is 16 and applies to others).
STATUS_CARD_PADDING = 20.0
#: Extra width of an indicator column beyond its tile, so a label can be a little wider than the tile.
COLUMN_EXTRA = 10.0
#: Minimum gap between the clock box and the indicators / between the two indicators.
CLOCK_GAP = 8.0
INDICATOR_GAP = 10.0

STAT_TILE_PAD_H = 18.0
STAT_TILE_PAD_V = 14.0
STAT_VALUE_FONT = 30.0
STAT_LABEL_FONT = 14.0
STAT_TILE_SPACING = 12.0

STATISTICS_PAD_H = 18.0
STATISTICS_TILE_PAD = 12.0
STATISTICS_VALUE_FONT = 22.0
STATISTICS_TILE_SPACING = 10.0

#: Smallest the status row may be scaled to (the clock stays legible; tiles stay big enough for "100%").
_MIN_SHRINK = 0.55
_BORDER = 1.0


def page_inner_width(page_width: float) -> float:
    """Width available to a full-width card on a page ``page_width`` px wide (page padding removed)."""
    return max(0.0, float(page_width) - 2 * theme.PAGE_PADDING)


def card_inner_width(page_width: float, padding: float, border: float = _BORDER) -> float:
    """Width available to a card's content: the page's inner width minus the card's padding and border."""
    return max(0.0, page_inner_width(page_width) - 2 * padding - 2 * border)


def element_scale(element_percent: int) -> float:
    """Heights and paddings follow the interface-element preference; widths never do (they are budgeted)."""
    return max(0.5, element_percent / 100.0)


@dataclass(frozen=True, slots=True)
class StatusCardMetrics:
    """Every size of the Home status card for one width / text size / element size."""

    shrink: float
    clock_font: float
    clock_pad_h: float
    clock_pad_v: float
    tile_w: float
    tile_h: float
    column_w: float
    percent_font: float
    status_font: float
    label_font: float
    #: Total width the row needs at these sizes (always <= the inner width unless the phone is absurdly narrow).
    required_width: float


def _clock_box_width(clock_text: str, font: float, pad_h: float) -> float:
    from app.ui.fit_text import estimated_width

    return estimated_width(clock_text, font, weight="bold", letter_spacing=CLOCK_LETTER_SPACING) + 2 * pad_h + 2 * CLOCK_BORDER


def status_card_metrics(
    inner_width: float,
    *,
    text_percent: int = 100,
    element_percent: int = 100,
    clock_text: str = "00:00",
    percent_text: str = "100%",
    status_text: str = "Активна загроза",
    label_text: str = "статус загрози",
) -> StatusCardMetrics:
    """Sizes for the status card on ``inner_width`` px of content width.

    ``percent_text`` / ``status_text`` / ``label_text`` are the longest values the card can show, so a size is
    chosen once and does not jump when the value changes.
    """
    elem = element_scale(element_percent)
    pref_clock = scaled_size(CLOCK_FONT, text_percent)
    shrink = 1.0
    chosen = None
    while shrink >= _MIN_SHRINK - 1e-9:
        clock_font = max(MIN_FIT_PX, pref_clock * shrink)
        pad_h = max(8.0, CLOCK_PAD_H * shrink)
        tile_w = max(46.0, TILE_W * shrink)
        column_w = tile_w + COLUMN_EXTRA
        needed = _clock_box_width(clock_text, clock_font, pad_h) + CLOCK_GAP + 2 * column_w + INDICATOR_GAP
        chosen = (shrink, clock_font, pad_h, tile_w, column_w, needed)
        if needed <= inner_width:
            break
        shrink = round(shrink - 0.01, 4)
    assert chosen is not None
    shrink, clock_font, pad_h, tile_w, column_w, needed = chosen

    percent_font = fit_font_size(percent_text, tile_w - 12, scaled_size(PERCENT_FONT, text_percent) * min(1.0, 0.6 + shrink * 0.4),
                                 weight="heavy")
    status_font = fit_font_size(longest_word(status_text), column_w - 2, scaled_size(STATUS_FONT, text_percent), weight="bold")
    label_font = fit_font_size(longest_word(label_text), column_w - 2, scaled_size(LABEL_FONT, text_percent), weight="bold")
    return StatusCardMetrics(
        shrink=shrink,
        clock_font=round(clock_font, 1),
        clock_pad_h=round(pad_h, 1),
        clock_pad_v=round(CLOCK_PAD_V * elem * min(1.0, 0.5 + shrink * 0.5), 1),
        tile_w=round(tile_w, 1),
        tile_h=round(TILE_H * elem, 1),
        column_w=round(column_w, 1),
        percent_font=percent_font,
        status_font=status_font,
        label_font=label_font,
        required_width=round(needed, 1),
    )


def stat_tile_value_font(
    page_width: float, text: str, *, text_percent: int = 100, preferred: float = STAT_VALUE_FONT
) -> float:
    """Font size of a big counter inside one of the two stat tiles (``StatsPanel``) so ``text`` stays in the tile."""
    page = page_inner_width(page_width)
    tile_outer = (page - STAT_TILE_SPACING) / 2.0
    tile_inner = tile_outer - 2 * STAT_TILE_PAD_H - 2 * _BORDER
    return fit_font_size(text, tile_inner, scaled_size(preferred, text_percent), weight="bold")


def statistics_value_font(
    page_width: float, text: str, *, text_percent: int = 100, preferred: float = STATISTICS_VALUE_FONT
) -> float:
    """Font size of a value inside the expanded Статистика panel's tiles."""
    inner = card_inner_width(page_width, STATISTICS_PAD_H)
    tile_outer = (inner - STATISTICS_TILE_SPACING) / 2.0
    tile_inner = tile_outer - 2 * STATISTICS_TILE_PAD
    return fit_font_size(text, tile_inner, scaled_size(preferred, text_percent), weight="bold")
