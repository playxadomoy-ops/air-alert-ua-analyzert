"""Heights of the blocks on the "Рух загроз" tab, as pure functions of the page height.

The tab is four things, top to bottom: the map card (the map, with the Стандартна / Тактична / Супутник selector
directly under it), the Активні повідомлення card, and the "Вибрати області" card. The map must stay the largest
element; the messages card takes what is left and scrolls inside itself; on a small screen both shrink to their
minimums and, only if even those do not fit, the tab itself scrolls (it never lets one block overlap another).

Nothing here measures a real renderer: the chrome numbers are the paddings / control heights the cards really use,
and the page overhead is a deliberately cautious estimate, so the tests prove the budget adds up.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ui.theme import colors as theme

#: Space between the blocks of the tab (``MovementView`` spacing, unchanged).
BLOCK_SPACING = 12.0
#: Height above/below the tab that is not the tab's: page padding, header, the dots under the screens.
PAGE_OVERHEAD = 150.0

#: The "Вибрати області" card: card padding (10 v) + the existing 48 px primary button + border.
AREA_BUTTON_H = 48.0
AREA_CARD_PAD_V = 10.0
AREA_CARD_H = AREA_BUTTON_H + 2 * AREA_CARD_PAD_V + 2.0

#: Map card chrome around the map frame: padding + border, title line, selector row, the gaps between them and
#: the (usually visible) "no movement with a known direction" line under the selector.
MAP_CARD_CHROME = 2 * theme.CARD_PADDING + 2.0 + 20.0 + 40.0 + 3 * 10.0 + 16.0
#: Extra height of the zoom / overview hint line when it is shown.
HINT_LINE_H = 32.0

MAP_SHARE = 0.62         # of the height left for map + messages (after the card chrome): the map frame gets this much
MIN_MAP_FRAME_H = 200.0  # the map itself is never smaller than this
MIN_MESSAGES_H = 150.0   # the messages card is never smaller than this (title + a couple of rows)
#: Used before the page height is known.
DEFAULT_MESSAGES_H = 260.0


@dataclass(frozen=True, slots=True)
class TabHeights:
    """Heights, in px, of the map frame and of the messages card for one page height."""

    map_frame: float
    messages: float
    #: ``True`` when even the minimums do not fit: the tab must then scroll instead of overlapping.
    overflows: bool


def tab_heights(page_height: float, inset_v: float = 0.0) -> TabHeights:
    """Block heights for a page ``page_height`` px tall with ``inset_v`` px of vertical system insets."""
    avail = max(0.0, float(page_height) - PAGE_OVERHEAD - max(0.0, float(inset_v)))
    free = avail - AREA_CARD_H - 2 * BLOCK_SPACING            # for the map card and the messages card together
    map_frame = max(MIN_MAP_FRAME_H, (free - MAP_CARD_CHROME) * MAP_SHARE)
    messages = free - MAP_CARD_CHROME - map_frame
    if messages < MIN_MESSAGES_H:
        messages = MIN_MESSAGES_H
        map_frame = max(MIN_MAP_FRAME_H, free - MAP_CARD_CHROME - messages)
    overflows = map_frame + MAP_CARD_CHROME + messages + AREA_CARD_H + 2 * BLOCK_SPACING > avail + 0.5
    return TabHeights(map_frame=round(map_frame, 1), messages=round(messages, 1), overflows=overflows)


def messages_height(page_height: float, inset_v: float, map_card_height: float) -> float:
    """Messages card height given the map card's REAL height (hint lines come and go without redrawing the map)."""
    avail = max(0.0, float(page_height) - PAGE_OVERHEAD - max(0.0, float(inset_v)))
    return round(max(MIN_MESSAGES_H, avail - AREA_CARD_H - 2 * BLOCK_SPACING - map_card_height), 1)
