"""Loaders for the bundled map data: settlement labels and main roads.

Both files are built reproducibly by ``tools/build_map_data.py`` from data whose provenance and licences are in
``app/data/NOTICE_MAP_DATA.md``. Nothing here is hand-typed; a missing or damaged file yields an empty dataset (the
map then simply has no labels/roads) rather than an error.
"""
from __future__ import annotations

import gzip
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

_DIR = Path(__file__).resolve().parent
SETTLEMENTS_PATH = _DIR / "ua_label_settlements.tsv.gz"
ROADS_PATH = _DIR / "ua_main_roads.json.gz"

#: Settlement categories, most to least important: city, town (смт/селище), village.
CATEGORY_ORDER = {"M": 0, "X": 1, "C": 2}
_BUCKET_DEG = 0.25


@dataclass(frozen=True, slots=True)
class Settlement:
    name: str
    category: str  # "M" city, "X" town, "C" village
    lat: float
    lon: float
    #: index in the project's curated list of frequently named places (0 = most important), 999 if not on it
    rank: int = 999

    @property
    def sort_key(self) -> tuple[int, int, str]:
        """Label priority: curated places first (by curated order), then cities, towns, villages."""
        return (self.rank, CATEGORY_ORDER.get(self.category, 3), self.name)


class SettlementIndex:
    """All settlements with a coarse lat/lon bucket index for fast "what is in this window" queries."""

    def __init__(self, settlements: list[Settlement]) -> None:
        self.settlements = settlements
        self._buckets: dict[tuple[int, int], list[Settlement]] = {}
        for s in settlements:
            self._buckets.setdefault(self._key(s.lat, s.lon), []).append(s)

    @staticmethod
    def _key(lat: float, lon: float) -> tuple[int, int]:
        return int(lat // _BUCKET_DEG), int(lon // _BUCKET_DEG)

    def in_bounds(self, lat_min: float, lat_max: float, lon_min: float, lon_max: float) -> list[Settlement]:
        """Settlements inside the lat/lon rectangle."""
        k0, k1 = self._key(lat_min, lon_min), self._key(lat_max, lon_max)
        found: list[Settlement] = []
        for i in range(k0[0], k1[0] + 1):
            for j in range(k0[1], k1[1] + 1):
                for s in self._buckets.get((i, j), ()):
                    if lat_min <= s.lat <= lat_max and lon_min <= s.lon <= lon_max:
                        found.append(s)
        return found

    def __len__(self) -> int:
        return len(self.settlements)


def _read_settlements(path: Path) -> list[Settlement]:
    out: list[Settlement] = []
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            next(fh, None)  # header
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) != 5:
                    continue
                try:
                    out.append(Settlement(parts[0], parts[1], float(parts[2]), float(parts[3]), int(parts[4])))
                except ValueError:
                    continue
    except (OSError, EOFError):
        return []
    return out


_lock = threading.Lock()
_settlement_index: Optional[SettlementIndex] = None
_roads: Optional[dict[str, list[list[tuple[float, float]]]]] = None


def load_settlements() -> SettlementIndex:
    """The settlement index (loaded once, ~0.1 s; thread-safe)."""
    global _settlement_index
    with _lock:
        if _settlement_index is None:
            _settlement_index = SettlementIndex(_read_settlements(SETTLEMENTS_PATH))
        return _settlement_index


def load_roads() -> dict[str, list[list[tuple[float, float]]]]:
    """Main roads as ``{"M": [...], "S": [...], "R": [...]}``; each road a list of (lat, lon) points."""
    global _roads
    with _lock:
        if _roads is None:
            try:
                with gzip.open(ROADS_PATH, "rt", encoding="utf-8") as fh:
                    raw = json.load(fh).get("classes", {})
                _roads = {k: [[(p[0], p[1]) for p in line] for line in lines] for k, lines in raw.items()}
            except (OSError, EOFError, ValueError, AttributeError):
                _roads = {}
        return _roads


def is_loaded() -> bool:
    """True once both datasets have been read (so drawing them will not block)."""
    return _settlement_index is not None and _roads is not None


def start_preload(on_ready: Optional[Callable[[], None]] = None) -> None:
    """Read both datasets on a background thread, then call ``on_ready`` (from that thread).

    The map shows immediately and gains its roads and labels when this finishes, instead of the first draw waiting
    for ~0.1 s on a desktop (noticeably longer on a phone).
    """
    def run() -> None:
        load_settlements()
        load_roads()
        if on_ready is not None:
            on_ready()

    threading.Thread(target=run, name="map-data-preload", daemon=True).start()
