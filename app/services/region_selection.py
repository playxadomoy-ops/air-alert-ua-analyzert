"""Rules tying the PRIMARY oblast to the list of selected (notification) oblasts.

Two separate concepts live in the settings:
  * ``AppSettings.watched_regions`` -- the oblasts the user selected; every one of them generates notifications;
  * ``AppSettings.selected_region`` -- the single PRIMARY oblast whose risk the Home screen shows.

The primary is chosen FROM the selected oblasts. The only thing this module decides is what happens when a
change to the selection would remove the primary: the primary is never reassigned silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Outcome(str, Enum):
    ACCEPT = "accept"            # apply the new selection as it is
    CHOOSE_PRIMARY = "choose"    # the primary would be removed: ask the user for another selected oblast first
    REJECT = "reject"            # the primary is the only selected oblast: it cannot be removed


@dataclass(frozen=True, slots=True)
class SelectionDecision:
    outcome: Outcome
    #: For ``CHOOSE_PRIMARY``: the oblasts the user may pick the new primary from (the remaining selection).
    candidates: list[str] = field(default_factory=list)


def decide_selection_change(current: set[str], primary: str, new: set[str]) -> SelectionDecision:
    """Decide whether ``current`` -> ``new`` may be applied while ``primary`` ("" = never chosen) is set.

    Only a change that actually REMOVES the primary from the selection needs a decision; everything else
    (including a primary that was never in the list, e.g. the untouched Kyiv default) is accepted.
    """
    if not primary or primary not in current or primary in new:
        return SelectionDecision(Outcome.ACCEPT)
    if not new:
        return SelectionDecision(Outcome.REJECT)
    return SelectionDecision(Outcome.CHOOSE_PRIMARY, sorted(new))
