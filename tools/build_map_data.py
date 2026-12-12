"""Build the compact map data bundled with the mobile app. Reproducible; nothing is typed in or invented.

Inputs
    --settlements  the server's KATOTTG/OpenStreetMap gazetteer (``server/parser/data/ua_settlements.tsv.gz``)
    --roads        Natural Earth ``ne_10m_roads.geojson`` (public domain)
Outputs (in ``app/data/``)
    ua_label_settlements.tsv.gz   name, category (M city / X town / C village), lat, lon, curated rank
    ua_main_roads.json.gz         main-road polylines clipped to Ukraine and simplified (~1 km)

Rules (mirroring the server's own loader, see server/parser/data/NOTICE.md)
    * settlement level 4 (and the two special-status cities) with coordinates only;
    * places that share IDENTICAL coordinates with another place are dropped (upstream matching gave one OSM object
      to several same-named villages; the data cannot say which is right);
    * ``rank`` is the index in the project's own curated list of frequently named places when the name matches a
      register settlement within 25 km, else 999. Curated places with no register match are kept as cities (their
      coordinates are the project's existing curated ones).

Usage:  python tools/build_map_data.py --settlements <tsv.gz> --roads <ne_10m_roads.geojson>
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.data.ukraine_cities import CITY_COORDINATES  # noqa: E402
from app.ukraine_geo import project_lat_lon, region_at_point  # noqa: E402

OUT_DIR = ROOT / "app" / "data"
_CAT = {"C": "C", "X": "X", "M": "M", "K": "M"}


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    dy = (a[0] - b[0]) * 111.0
    dx = (a[1] - b[1]) * 111.0 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dx, dy)


def build_settlements(src: Path) -> list[tuple]:
    rows = list(csv.DictReader(gzip.open(src, "rt", encoding="utf-8"), delimiter="\t"))
    keep = [r for r in rows if r["category"] in _CAT and r["lat"] and r["lon"] and r["level"] in ("1", "4")
            and not (r["level"] == "1" and r["category"] != "K")]
    shared = Counter((r["lat"], r["lon"]) for r in keep)
    keep = [r for r in keep if shared[(r["lat"], r["lon"])] == 1]
    curated = {name: (idx, coords) for idx, (name, coords) in enumerate(CITY_COORDINATES.items())}
    by_name: dict[str, list[dict]] = {}
    for r in keep:
        by_name.setdefault(r["name"].lower(), []).append(r)
    out: list[tuple] = []
    matched: set[str] = set()
    ranks: dict[str, tuple[int, tuple[float, float]]] = {}
    for name, (idx, coords) in curated.items():
        best = None
        for r in by_name.get(name, []):
            d = _km(coords, (float(r["lat"]), float(r["lon"])))
            if d <= 25 and (best is None or d < best[0]):
                best = (d, r)
        if best:
            ranks[best[1]["code"]] = (idx, coords)
            matched.add(name)
    for r in keep:
        idx, coords = ranks.get(r["code"], (999, None))
        # The project's convention (server/parser/gazetteer.py): a curated pin wins over the register's centre point.
        lat, lon = coords if coords else (float(r["lat"]), float(r["lon"]))
        out.append((r["name"], _CAT[r["category"]], round(lat, 4), round(lon, 4), idx))
    for name, (idx, coords) in curated.items():
        if name not in matched:
            out.append((name[:1].upper() + name[1:], "M", round(coords[0], 4), round(coords[1], 4), idx))
    out.sort(key=lambda t: (t[4], {"M": 0, "X": 1, "C": 2}[t[1]], t[0], t[2], t[3]))
    return out


def _inside_ukraine(lat: float, lon: float) -> bool:
    return region_at_point(project_lat_lon(lat, lon)) is not None


def _rdp(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(points) < 3:
        return points
    (x1, y1), (x2, y2) = points[0], points[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = math.hypot(dx, dy) or 1e-12
    idx, dmax = 0, 0.0
    for i in range(1, len(points) - 1):
        d = abs(dy * points[i][0] - dx * points[i][1] + x2 * y1 - y2 * x1) / norm
        if d > dmax:
            idx, dmax = i, d
    if dmax <= eps:
        return [points[0], points[-1]]
    return _rdp(points[: idx + 1], eps)[:-1] + _rdp(points[idx:], eps)


def build_roads(src: Path) -> dict:
    feats = json.load(open(src, encoding="utf-8"))["features"]
    classes = {"M": [], "S": [], "R": []}
    cls_of = {"Major Highway": "M", "Secondary Highway": "S", "Road": "R", "Unknown": "R"}
    for f in feats:
        cls = cls_of.get(f["properties"].get("type"))
        geom = f["geometry"]
        if cls is None:
            continue
        lines = geom["coordinates"] if geom["type"] == "MultiLineString" else [geom["coordinates"]]
        for line in lines:
            pts = [(lat, lon) for lon, lat in line]
            if not any(43.5 <= p[0] <= 53 and 21 <= p[1] <= 41 for p in pts):
                continue
            run: list[tuple[float, float]] = []
            for a, b in zip(pts, pts[1:]):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                if _inside_ukraine(*mid):
                    if not run:
                        run = [a]
                    run.append(b)
                elif run:
                    _flush(classes[cls], run)
                    run = []
            if run:
                _flush(classes[cls], run)
    for k in classes:
        classes[k].sort()
    return {"v": 1, "source": "Natural Earth 1:10m roads (public domain)", "classes": classes}


def _flush(bucket: list, run: list[tuple[float, float]]) -> None:
    simple = _rdp(run, 0.008)
    if len(simple) >= 2:
        bucket.append([[round(la, 3), round(lo, 3)] for la, lo in simple])


def _write_gz(path: Path, data: bytes) -> None:
    with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        gz.write(data)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--settlements", required=True, type=Path)
    ap.add_argument("--roads", required=True, type=Path)
    args = ap.parse_args()
    settlements = build_settlements(args.settlements)
    text = "name\tcat\tlat\tlon\trank\n" + "\n".join("\t".join(str(c) for c in row) for row in settlements) + "\n"
    _write_gz(OUT_DIR / "ua_label_settlements.tsv.gz", text.encode("utf-8"))
    roads = build_roads(args.roads)
    _write_gz(OUT_DIR / "ua_main_roads.json.gz", json.dumps(roads, ensure_ascii=False, separators=(",", ":")).encode())
    print("settlements:", len(settlements), Counter(r[1] for r in settlements))
    rows = list(csv.DictReader(gzip.open(args.settlements, "rt", encoding="utf-8"), delimiter="\t"))
    with_coords = [r for r in rows if r["level"] == "4" and r["lat"] and r["lon"]]
    print("level-4 rows:", sum(1 for r in rows if r["level"] == "4"), "| with coordinates:", len(with_coords))
    print("roads:", {k: len(v) for k, v in roads["classes"].items()})


if __name__ == "__main__":
    main()
