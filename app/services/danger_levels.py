"""Spoken wording of the danger levels, and the state needed to announce their CANCELLATION correctly. Pure logic.

Mapping onto the data the app already has (no new alert source):

* RED    -- the official air-raid alert of a selected oblast;
* YELLOW -- that oblast's analytical risk from the server is MEDIUM or higher;
* ORANGE -- an active Orange early warning (``orange_warning``).

Starts are announced by the existing paths (``NotificationPolicy``, ``OrangeCoordinator``); only the wording lives
here. :class:`LevelTracker` adds the cancellations. "All levels cleared" is only ever said when nothing is active AND
every oblast that was in danger is explicitly reported clear: missing or stale data is never an all-clear, and an
Orange warning expiring by itself (old data) is not one either.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

RED_TEXT = "Увага! Червоний рівень небезпеки! Повітряна тривога! Негайно спустіться в укриття!"
MISSILE_RED_TEXT = "Увага! Червоний рівень небезпеки! Ракетна загроза! Негайно спустіться в укриття!"
YELLOW_TEXT = "Увага! Жовтий рівень небезпеки! Пройдіть до найближчого укриття!"
ORANGE_TEXT = "Увага! Помаранчевий рівень небезпеки! Повітряна ціль прямує у ваш район!"
ALL_CLEAR_TEXT = "Увага! Відбій усіх рівнів небезпеки. Загроза минула."
RED_OVER_YELLOW_STAYS_TEXT = ("Увага! Відбій червоного рівня небезпеки. Жовтий рівень небезпеки зберігається. "
                              "Не виходьте з укриття!")
RED_OVER_ORANGE_STAYS_TEXT = ("Увага! Відбій червоного рівня небезпеки. Помаранчевий рівень небезпеки зберігається. "
                              "Не виходьте з укриття!")
YELLOW_OVER_ORANGE_STAYS_TEXT = ("Увага! Відбій жовтого рівня небезпеки. Помаранчевий рівень небезпеки зберігається. "
                                 "Не виходьте з укриття!")


def orange_text(destination: str = "", direction: str = "") -> str:
    """The Orange sentence; destination / direction are added only when the source data states them."""
    parts = [ORANGE_TEXT]
    if direction.strip():
        parts.append(f"Напрямок руху: {direction.strip()}.")
    if destination.strip():
        parts.append(f"Пункт призначення: {destination.strip()}.")
    return " ".join(parts)


@dataclass(frozen=True, slots=True)
class Cancellation:
    full: bool
    title: str
    voice_text: str
    #: Oblasts whose RED / YELLOW just ended: a new alert there must be announced again, however soon.
    red_ended: tuple = ()
    yellow_ended: tuple = ()


class LevelTracker:
    """Tracks every level independently. ``observe`` is called with the COMPLETE current state after each update."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Forget everything (other server / other selection): the next observation is only a baseline."""
        self.red: frozenset = frozenset()
        self.yellow: frozenset = frozenset()
        self.orange = False
        self._owed: set = set()          # oblasts that were in danger and have not had an all-clear yet
        self._watched: Optional[frozenset] = None

    @property
    def active(self) -> bool:
        return bool(self.red or self.yellow or self.orange)

    def observe(self, red: Iterable, yellow: Iterable, orange: bool, confirmed_clear: Iterable,
                watched: Iterable = ()) -> Optional[Cancellation]:
        watched = frozenset(watched)
        if watched != self._watched:
            self.reset()
            self._watched = watched
        old_red, old_yellow = self.red, self.yellow
        self.red, self.yellow, self.orange = frozenset(red), frozenset(yellow), bool(orange)
        self._owed |= self.red | self.yellow
        ended = dict(red_ended=tuple(old_red - self.red), yellow_ended=tuple(old_yellow - self.yellow))

        if not self.active:
            if self._owed and self._owed <= set(confirmed_clear):
                self._owed.clear()
                return Cancellation(True, "Відбій усіх рівнів небезпеки", ALL_CLEAR_TEXT, **ended)
            return None
        if old_red and not self.red:
            if self.yellow:
                return Cancellation(False, "Відбій червоного рівня", RED_OVER_YELLOW_STAYS_TEXT, **ended)
            if self.orange:
                return Cancellation(False, "Відбій червоного рівня", RED_OVER_ORANGE_STAYS_TEXT, **ended)
        if old_yellow and not self.yellow and not self.red and self.orange:
            return Cancellation(False, "Відбій жовтого рівня", YELLOW_OVER_ORANGE_STAYS_TEXT, **ended)
        return None
