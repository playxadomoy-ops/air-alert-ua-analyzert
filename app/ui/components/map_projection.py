"""Map projections and zoom limits for the movement map. Pure math, no Flet.

Two projections share one small interface so the rest of the map never cares which is active:

* :class:`AffineProjection` - the app's existing equirectangular viewBox projection
  (``pixel = (viewBox point - origin) * scale``). Used by the "Карта" and "Тактична" modes, i.e. everything that is
  drawn from the app's own geometry. It is exactly what the map used before zooming existed.
* :class:`MercatorProjection` - Web Mercator, the projection every raster tile set uses. Used only by "Супутник".
  The app's geometry (oblast borders, icons, routes) is stored in the equirectangular viewBox, which differs from
  Mercator by up to ~16 % across Ukraine, so for imagery every point is re-projected through (lat, lon) instead of
  being stretched over the picture.

Interface: ``to_pixel(viewBox point)``, ``to_viewbox(pixel)``, ``lat_lon_to_pixel``, ``pixel_to_lat_lon``,
``km_per_pixel``, ``pixels_per_unit`` (pixels per viewBox unit at the view centre; what icon sizing uses).
"""
from __future__ import annotations

import math

from app.ukraine_geo import bearing_and_distance_km, project_lat_lon_exact, unproject_to_lat_lon

TILE_SIZE = 256
_EARTH_CIRCUMFERENCE_KM = 40075.017

#: Moderate zoom only. This map is for situational awareness (which settlements a route passes), not for
#: inspecting terrain, so zoom is limited both in doublings and in absolute ground resolution.
MAX_ZOOM_STEPS = 5.0
MIN_METERS_PER_PIXEL = 100.0
#: The view centre can be moved anywhere over Ukraine and a little beyond, never off into empty space.
CENTER_LAT_RANGE = (43.5, 53.0)
CENTER_LON_RANGE = (21.0, 41.0)


def clamp_center(lat: float, lon: float) -> tuple[float, float]:
    """Keep a view centre within the area around Ukraine."""
    return (
        max(CENTER_LAT_RANGE[0], min(CENTER_LAT_RANGE[1], lat)),
        max(CENTER_LON_RANGE[0], min(CENTER_LON_RANGE[1], lon)),
    )


def max_zoom_steps(default_km_per_pixel: float) -> float:
    """Most doublings allowed above the default view: 5 at most, and never finer than ~100 m per pixel (>= 1)."""
    if default_km_per_pixel <= 0:
        return 1.0
    allowed = math.log2(default_km_per_pixel * 1000.0 / MIN_METERS_PER_PIXEL)
    return max(1.0, min(MAX_ZOOM_STEPS, allowed))


def lon_lat_to_world(lon: float, lat: float) -> tuple[float, float]:
    """Web Mercator in normalised world units: x, y in [0, 1) (y grows southwards)."""
    lat = max(-85.0511, min(85.0511, lat))
    x = (lon + 180.0) / 360.0
    s = math.sin(math.radians(lat))
    y = 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)
    return x, y


def world_to_lon_lat(x: float, y: float) -> tuple[float, float]:
    lon = x * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))
    return lon, lat


def _km_per_unit() -> float:
    """Kilometres per viewBox unit (the viewBox is equirectangular, so one value serves the whole country)."""
    a = unproject_to_lat_lon((381.0, 255.0))
    b = unproject_to_lat_lon((382.0, 255.0))
    return bearing_and_distance_km(a, b)[1]


_KM_PER_UNIT = _km_per_unit()


class AffineProjection:
    """``pixel = (viewBox point - origin) * scale``: the map's original projection."""

    kind = "affine"

    def __init__(self, origin_x: float, origin_y: float, scale: float) -> None:
        self.origin_x = origin_x
        self.origin_y = origin_y
        self.scale = scale

    @classmethod
    def centered(cls, lat: float, lon: float, scale: float, width: float, height: float) -> "AffineProjection":
        cx, cy = project_lat_lon_exact(lat, lon)
        return cls(cx - width / 2.0 / scale, cy - height / 2.0 / scale, scale)

    def to_pixel(self, point: tuple[float, float]) -> tuple[float, float]:
        return (point[0] - self.origin_x) * self.scale, (point[1] - self.origin_y) * self.scale

    def to_viewbox(self, pixel: tuple[float, float]) -> tuple[float, float]:
        return pixel[0] / self.scale + self.origin_x, pixel[1] / self.scale + self.origin_y

    def lat_lon_to_pixel(self, lat: float, lon: float) -> tuple[float, float]:
        return self.to_pixel(project_lat_lon_exact(lat, lon))

    def pixel_to_lat_lon(self, pixel: tuple[float, float]) -> tuple[float, float]:
        return unproject_to_lat_lon(self.to_viewbox(pixel))

    @property
    def pixels_per_unit(self) -> float:
        return self.scale

    @property
    def km_per_pixel(self) -> float:
        return _KM_PER_UNIT / self.scale

    @property
    def cache_key(self) -> tuple:
        """Identifies this exact transform (used to reuse cached geometry)."""
        return ("affine", round(self.origin_x, 4), round(self.origin_y, 4), round(self.scale, 6))


class MercatorProjection:
    """Web Mercator at ``scale`` pixels per world unit (``scale = 256 * 2**zoom``), origin = world point at pixel (0, 0)."""

    kind = "mercator"

    def __init__(self, origin_wx: float, origin_wy: float, scale: float) -> None:
        self.origin_wx = origin_wx
        self.origin_wy = origin_wy
        self.scale = scale

    @classmethod
    def centered(cls, lat: float, lon: float, scale: float, width: float, height: float) -> "MercatorProjection":
        wx, wy = lon_lat_to_world(lon, lat)
        return cls(wx - width / 2.0 / scale, wy - height / 2.0 / scale, scale)

    @property
    def cache_key(self) -> tuple:
        return ("mercator", round(self.origin_wx, 9), round(self.origin_wy, 9), round(self.scale, 3))

    @property
    def zoom(self) -> float:
        """Continuous tile zoom level of this view."""
        return math.log2(self.scale / TILE_SIZE)

    def lat_lon_to_pixel(self, lat: float, lon: float) -> tuple[float, float]:
        wx, wy = lon_lat_to_world(lon, lat)
        return (wx - self.origin_wx) * self.scale, (wy - self.origin_wy) * self.scale

    def pixel_to_lat_lon(self, pixel: tuple[float, float]) -> tuple[float, float]:
        lon, lat = world_to_lon_lat(pixel[0] / self.scale + self.origin_wx, pixel[1] / self.scale + self.origin_wy)
        return lat, lon

    def to_pixel(self, point: tuple[float, float]) -> tuple[float, float]:
        lat, lon = unproject_to_lat_lon(point)
        return self.lat_lon_to_pixel(lat, lon)

    def to_viewbox(self, pixel: tuple[float, float]) -> tuple[float, float]:
        return project_lat_lon_exact(*self.pixel_to_lat_lon(pixel))

    @property
    def pixels_per_unit(self) -> float:
        """Pixels per viewBox unit near the view's top-left corner (measured: Mercator's scale varies with latitude)."""
        lat, lon = self.pixel_to_lat_lon((0.0, 0.0))
        x0, y0 = project_lat_lon_exact(lat, lon)
        a = self.to_pixel((x0, y0))
        b = self.to_pixel((x0 + 1.0, y0))
        return math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0

    @property
    def km_per_pixel(self) -> float:
        """Ground kilometres per pixel (evaluated at the top-left corner's latitude; within a few % across a view)."""
        lat, _ = self.pixel_to_lat_lon((0.0, 0.0))
        return _EARTH_CIRCUMFERENCE_KM * math.cos(math.radians(lat)) / self.scale
