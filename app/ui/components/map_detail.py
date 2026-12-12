"""Which boundaries the map draws at a given scale. Display only: says nothing about alert precision."""
from enum import Enum

#: Ground distance per screen pixel at which each level starts.
MEDIUM_KM_PER_PX = 1.5
CLOSE_KM_PER_PX = 0.6


class Detail(Enum):
    FAR = 0      # no internal borders
    MEDIUM = 1   # district borders
    CLOSE = 2    # district borders, quieter (settlements take over)


def detail_for(km_per_px: float) -> Detail:
    if km_per_px <= CLOSE_KM_PER_PX:
        return Detail.CLOSE
    return Detail.MEDIUM if km_per_px <= MEDIUM_KM_PER_PX else Detail.FAR
