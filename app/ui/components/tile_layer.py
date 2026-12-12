"""Raster tile math and the tile source used by the optional "Супутник" mode. Pure functions, no Flet.

Only the tiles that intersect the visible window at the current zoom are ever requested (a handful of 256 px tiles),
never a whole-country image. The client loads each tile asynchronously, so the UI is not blocked, and keeps decoded
tiles in its in-memory image cache; nothing is written to disk and no imagery is bundled with the app.

Tile source
-----------
EOX "Sentinel-2 cloudless", the 2016 mosaic (data from 2016-2017), Web Mercator, tiles up to zoom 13 (~10 m per
pixel). No API key. The 2016 mosaic is licensed CC BY 4.0, which permits commercial use with the attribution below;
the later yearly mosaics are CC BY-NC-SA and are deliberately NOT used. The imagery is HISTORICAL, years old, and
must not be read as current. Terms: https://s2maps.eu/#license
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from app.ui.components.map_projection import MercatorProjection, lon_lat_to_world


@dataclass(frozen=True, slots=True)
class TileSource:
    id: str
    url_template: str  # {z} {x} {y}
    max_zoom: int
    attribution: str
    attribution_url: str
    #: Shown in the UI next to the imagery so nobody mistakes it for a current picture.
    age_note: str


EOX_S2_CLOUDLESS_2016 = TileSource(
    id="eox-s2cloudless-2016",
    url_template="https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg",
    max_zoom=13,
    attribution="Sentinel-2 cloudless - s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016 & 2017)",
    attribution_url="https://s2maps.eu",
    age_note="Архівні знімки 2016-2017 рр.",
)

#: Hard cap on tiles requested for one drawn surface (a phone window needs ~6-24; the surface adds an overscan margin).
#: Tiles are ordered centre-out (see ``visible_tiles``), so if the cap is ever reached it trims the outer margin and
#: never leaves a hole inside the visible window.
MAX_TILES = 48


@dataclass(frozen=True, slots=True)
class Tile:
    z: int
    x: int
    y: int
    left: int
    top: int
    width: int
    height: int
    url: str


def tile_zoom_for(view_zoom: float, max_zoom: int) -> int:
    """Integer tile zoom to fetch for a continuous view zoom: the next level up (so tiles are scaled DOWN a little and
    stay sharp on dense screens), never above the source's maximum (beyond it tiles are simply enlarged)."""
    return max(0, min(max_zoom, math.ceil(view_zoom - 0.25)))


def tile_url(source: TileSource, z: int, x: int, y: int) -> str:
    return source.url_template.format(z=z, x=x, y=y)


def tile_rect(projection: MercatorProjection, z: int, tx: int, ty: int) -> tuple[int, int, int, int]:
    """``(left, top, width, height)`` in whole pixels of tile (z, tx, ty) under ``projection``.

    Edges are rounded from tile BOUNDARIES (not from tile size), so neighbouring tiles of one level meet exactly with
    no hairline gaps, and a tile of any level can be placed under any view (used to keep older tiles under new ones).
    """
    n = 2 ** z
    left = round((tx / n - projection.origin_wx) * projection.scale)
    right = round(((tx + 1) / n - projection.origin_wx) * projection.scale)
    top = round((ty / n - projection.origin_wy) * projection.scale)
    bottom = round(((ty + 1) / n - projection.origin_wy) * projection.scale)
    return left, top, max(1, right - left), max(1, bottom - top)


def visible_tiles(
    projection: MercatorProjection, width: float, height: float, source: TileSource, margin_px: float = 0.0,
    z: int | None = None,
) -> list[Tile]:
    """The tiles covering the ``width`` x ``height`` window (plus ``margin_px``), with integer pixel placement.

    ``z`` forces a tile level (default: the one that suits the view's zoom). The result is ordered by distance from the
    window centre, so a cap (``MAX_TILES``) can only ever drop tiles at the outer edge.
    """
    if z is None:
        z = tile_zoom_for(projection.zoom, source.max_zoom)
    n = 2 ** z
    wx0 = projection.origin_wx - margin_px / projection.scale
    wy0 = projection.origin_wy - margin_px / projection.scale
    wx1 = projection.origin_wx + (width + margin_px) / projection.scale
    wy1 = projection.origin_wy + (height + margin_px) / projection.scale
    tx0, tx1 = max(0, math.floor(wx0 * n)), min(n - 1, math.floor(wx1 * n))
    ty0, ty1 = max(0, math.floor(wy0 * n)), min(n - 1, math.floor(wy1 * n))
    tiles: list[Tile] = []
    for ty in range(ty0, ty1 + 1):
        for tx in range(tx0, tx1 + 1):
            left, top, w, h = tile_rect(projection, z, tx, ty)
            tiles.append(Tile(z, tx, ty, left, top, w, h, tile_url(source, z, tx, ty)))
    cx, cy = width / 2.0, height / 2.0
    tiles.sort(key=lambda t: (t.left + t.width / 2.0 - cx) ** 2 + (t.top + t.height / 2.0 - cy) ** 2)
    return tiles[:MAX_TILES]


def base_tile_zoom(default_view_zoom: float, max_zoom: int) -> int:
    """Coarse level kept drawn UNDER the detailed tiles (one level below what the default view needs).

    It is the same handful of tiles at every zoom, so it is already loaded when the detailed level changes: while new
    detailed tiles are still downloading, imagery is visible instead of an empty window.
    """
    return max(0, tile_zoom_for(default_view_zoom, max_zoom) - 1)


def probe_tile_url(source: TileSource, projection: MercatorProjection, width: float, height: float) -> str:
    """URL of one real tile near the centre of the view, used to check that the tile server is reachable."""
    lat, lon = projection.pixel_to_lat_lon((width / 2.0, height / 2.0))
    z = min(8, source.max_zoom)
    wx, wy = lon_lat_to_world(lon, lat)
    n = 2 ** z
    return tile_url(source, z, min(n - 1, max(0, int(wx * n))), min(n - 1, max(0, int(wy * n))))
