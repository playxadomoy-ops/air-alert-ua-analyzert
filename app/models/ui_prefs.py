"""User interface preferences ("Налаштування інтерфейсу"): icon sizes, text size, element size, Home section order.

Deliberately tiny and strict. Every value is a *bounded* choice, never a free coordinate, so no combination of
stored values can push an element off-screen or make it unreadable:

* sizes are whole-number PERCENTAGES of the built-in sizes, limited to a fixed range and a fixed step;
* the Home screen order is a permutation of a fixed list of section keys -- a section can move but never disappear.

Anything stored that does not satisfy these rules (wrong type, out of range, a missing or duplicated section, a
corrupt blob) is replaced by the default for that one field. A bad value never raises and never affects the
other fields.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any

#: Home screen sections that can be re-ordered, top to bottom, in their original order. This is the default.
HOME_SECTIONS: tuple[str, ...] = ("status", "statistics", "map", "tiles", "messages")

#: Settings labels (Ukrainian) for each Home section key.
HOME_SECTION_LABELS: dict[str, str] = {
    "status": "Статус тривоги та ризик",
    "statistics": "Статистика",
    "map": "Карта областей",
    "tiles": "Лічильники",
    "messages": "Останні повідомлення",
}

#: (minimum, maximum, step, default) in percent for each size preference.
MOVEMENT_ICON_RANGE = (70, 150, 10, 100)
GENERAL_ICON_RANGE = (80, 140, 10, 100)
#: Text is capped at 120%: the Home cards are laid out to stay inside a narrow phone at that size (tested).
TEXT_SIZE_RANGE = (85, 120, 5, 100)
#: Interface ELEMENTS: the height of the coloured indicators, the padding of the Home tiles and the size of the map
#: buttons. Widths are deliberately not part of this (they are fitted to the phone), so it can never cause overflow.
ELEMENT_SIZE_RANGE = (90, 120, 5, 100)


def _valid_percent(value: Any, spec: tuple[int, int, int, int]) -> int:
    """``value`` snapped to the step if it is a finite in-range number, else the default (never raises)."""
    low, high, step, default = spec
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if isinstance(value, float) and not math.isfinite(value):
        return default
    if value < low or value > high:
        return default
    snapped = low + round((value - low) / step) * step
    return int(max(low, min(high, snapped)))


def _valid_order(value: Any) -> tuple[str, ...]:
    """``value`` if it lists every Home section exactly once, else the default order."""
    if not isinstance(value, (list, tuple)):
        return HOME_SECTIONS
    items = tuple(value)
    if len(items) != len(HOME_SECTIONS) or set(items) != set(HOME_SECTIONS):
        return HOME_SECTIONS
    return items


@dataclass(frozen=True, slots=True)
class UiPrefs:
    """Persisted interface preferences. Immutable: change one with :func:`dataclasses.replace`."""

    #: Size of the threat-type icons on the movement map and in the active-messages list (percent of default).
    movement_icon_percent: int = MOVEMENT_ICON_RANGE[3]
    #: Size of the other status icons (alert dialogs) (percent of default).
    general_icon_percent: int = GENERAL_ICON_RANGE[3]
    #: Size of the text on the Home and movement screens (percent of default). Settings text is never scaled.
    text_size_percent: int = TEXT_SIZE_RANGE[3]
    #: Top-to-bottom order of the Home sections; always a permutation of :data:`HOME_SECTIONS`.
    home_section_order: tuple[str, ...] = field(default_factory=lambda: HOME_SECTIONS)
    #: Size of the interface elements (indicator tiles, tile padding, map buttons) (percent of default).
    element_size_percent: int = ELEMENT_SIZE_RANGE[3]

    @property
    def is_default(self) -> bool:
        return self == UiPrefs()

    def to_dict(self) -> dict:
        return {
            "movement_icon_percent": self.movement_icon_percent,
            "general_icon_percent": self.general_icon_percent,
            "text_size_percent": self.text_size_percent,
            "home_section_order": list(self.home_section_order),
            "element_size_percent": self.element_size_percent,
        }

    @staticmethod
    def from_dict(data: Any) -> "UiPrefs":
        """Rebuild from stored data, replacing each invalid field (or the whole blob) with its default."""
        if not isinstance(data, dict):
            return UiPrefs()
        return UiPrefs(
            movement_icon_percent=_valid_percent(data.get("movement_icon_percent"), MOVEMENT_ICON_RANGE),
            general_icon_percent=_valid_percent(data.get("general_icon_percent"), GENERAL_ICON_RANGE),
            text_size_percent=_valid_percent(data.get("text_size_percent"), TEXT_SIZE_RANGE),
            home_section_order=_valid_order(data.get("home_section_order")),
            # Absent in settings saved before this preference existed -> the default.
            element_size_percent=_valid_percent(data.get("element_size_percent"), ELEMENT_SIZE_RANGE),
        )

    def moved(self, section: str, delta: int) -> "UiPrefs":
        """A copy with ``section`` moved ``delta`` places (clamped at the ends); unknown sections change nothing."""
        order = list(self.home_section_order)
        if section not in order:
            return self
        index = order.index(section)
        target = max(0, min(len(order) - 1, index + delta))
        order.insert(target, order.pop(index))
        return dataclasses.replace(self, home_section_order=tuple(order))
