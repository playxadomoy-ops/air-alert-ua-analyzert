"""Generate the data files of the WebView map (``app/map_web/data``) from the app's own bundled geographic data.

    pip install shapely          # build-time only, used for the country outline; not an app dependency
    python tools/build_web_map_data.py

Nothing is drawn by hand: oblasts come from ``app.ukraine_geo.REGION_RINGS``, raions from
``app.data.oblast_districts`` (CC BY 4.0), roads and settlements from ``app.data.map_data`` (see NOTICE_MAP_DATA.md).
The files are plain scripts (``window.X = ...``) because a page opened from ``file://`` may load scripts but not fetch.
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shapely.geometry import MultiPolygon, Polygon, mapping  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from app.data.map_data import load_roads, load_settlements  # noqa: E402
from app.data.oblast_districts import DISTRICT_RINGS  # noqa: E402
from app.ukraine_geo import REGION_RINGS, unproject_to_lat_lon  # noqa: E402

OUT = ROOT / "app" / "map_web" / "data"


def ll(point) -> list[float]:
    lat, lon = unproject_to_lat_lon(point)
    return [round(lon, 4), round(lat, 4)]


def closed(ring) -> list[list[float]]:
    pts = [ll(p) for p in ring]
    return pts if pts[0] == pts[-1] else pts + pts[:1]


def feature(geometry_type: str, coordinates, **properties) -> dict:
    return {"type": "Feature", "properties": properties,
            "geometry": {"type": geometry_type, "coordinates": coordinates}}


def collection(features: list) -> dict:
    return {"type": "FeatureCollection", "features": features}


def label_point(rings) -> list[float]:
    largest = max((Polygon(r) for r in rings if len(r) >= 3), key=lambda p: p.area)
    p = largest.buffer(0).representative_point()
    return ll((p.x, p.y))


def country_outline() -> list:
    polygons = [Polygon(r).buffer(0) for rings in REGION_RINGS.values() for r in rings if len(r) >= 3]
    # grow/shrink by ~1 viewBox unit (~1.7 km) to close the slivers between independently simplified oblasts
    merged = unary_union([p.buffer(1.0) for p in polygons]).buffer(-1.0)
    parts = merged.geoms if isinstance(merged, MultiPolygon) else [merged]
    return [closed(list(mapping(p)["coordinates"][0])) for p in parts]


def _polys(geom) -> list:
    if geom.is_empty:
        return []
    return [g for g in (geom.geoms if hasattr(geom, "geoms") else [geom]) if isinstance(g, Polygon) and not g.is_empty]


def _coords(geom) -> list:
    """GeoJSON MultiPolygon coordinates (exterior + interior rings) of a shapely geometry, in lon/lat."""
    return [[[ll(pt) for pt in ring.coords] for ring in (poly.exterior, *poly.interiors)] for poly in _polys(geom)]


#: Inward shrink (viewBox units, ~100 m) of the geometry used to cut an orange raion out of a yellow oblast fill.
HOLE_SHRINK = 0.06


def clipped_districts(region, by_name) -> dict:
    """Each raion CLIPPED to its own oblast and with the city units cut out.

    The simplified raion and oblast outlines do not coincide: a raion can poke out of its oblast, and every raion
    around Kyiv overlaps Kyiv City by 1-3 %, which has its own level. Clipping uses only the bundled outlines
    (nothing is invented); it stops a raion's fill from painting another oblast or a city.
    """
    oblast = unary_union([Polygon(r).buffer(0) for r in REGION_RINGS[region] if len(r) >= 3])
    cities = [unary_union([Polygon(r).buffer(0) for r in rings if len(r) >= 3])
              for city, rings in REGION_RINGS.items() if city.value.startswith("м. ") and city is not region]
    out = {}
    for name, rings in by_name.items():
        g = unary_union([Polygon(r).buffer(0) for r in rings if len(r) >= 3]).intersection(oblast)
        for city in cities:
            g = g.difference(city)
        out[name] = g
    return out


def dump(name: str, variable: str, value) -> None:
    text = f"window.{variable}={json.dumps(value, ensure_ascii=False, separators=(',', ':'))};\n"
    (OUT / name).write_text(text, encoding="utf-8")
    print(f"{name}: {len(text.encode()) / 1024:.0f} KB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    regions = [feature("MultiPolygon", [[closed(r)] for r in rings if len(r) >= 3], r=region.value)
               for region, rings in REGION_RINGS.items()]
    districts, district_holes, district_names = [], [], []
    for region, by_name in DISTRICT_RINGS.items():
        clipped = clipped_districts(region, by_name)
        for name, rings in by_name.items():
            key = f"{region.value}|{name}"
            districts.append(feature("MultiPolygon", _coords(clipped[name]), r=region.value, k=key))
            district_holes.append(feature("MultiPolygon", _coords(clipped[name].buffer(-HOLE_SHRINK, join_style=2, mitre_limit=2.0).simplify(0.05)),
                                          r=region.value, k=key))
            district_names.append(feature("Point", label_point(rings), r=region.value, n=name))
    roads = [feature("MultiLineString", [[[lon, lat] for lat, lon in line] for line in lines], c=cls)
             for cls, lines in load_roads().items()]
    towns, villages = [], []
    for s in load_settlements().settlements:
        order = {"M": 0, "X": 1, "C": 2}[s.category]
        item = feature("Point", [round(s.lon, 4), round(s.lat, 4)], n=s.name, c=s.category,
                       o=min(s.rank, 999) * 10 + order)
        (villages if s.category == "C" and s.rank == 999 else towns).append(item)
    dump("base.js", "MAP_BASE", {
        "regions": collection(regions), "districts": collection(districts),
        "districtHoles": collection(district_holes),
        "districtNames": collection(district_names), "roads": collection(roads), "towns": collection(towns),
        "country": collection([feature("MultiPolygon", [[ring] for ring in country_outline()])]),
    })
    dump("villages.js", "MAP_VILLAGES", collection(villages))
    icons = {p.stem: "data:image/svg+xml;base64," + base64.b64encode(p.read_bytes()).decode()
             for p in sorted((ROOT / "assets" / "icons").glob("*.svg"))}
    dump("icons.js", "MAP_ICONS", icons)


if __name__ == "__main__":
    main()
