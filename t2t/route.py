"""Route ingestion: GPX -> projected polyline with chainage and relief."""

from __future__ import annotations

from dataclasses import dataclass, field

import gpxpy
import numpy as np
import pyproj
from shapely.geometry import LineString


@dataclass
class Route:
    name: str
    lon: np.ndarray
    lat: np.ndarray
    ele: np.ndarray | None          # None when the GPX has no elevation
    x: np.ndarray
    y: np.ndarray
    chainage: np.ndarray            # cumulative distance along the route, m
    to_xy: pyproj.Transformer       # lon/lat -> local metric
    to_ll: pyproj.Transformer       # local metric -> lon/lat
    cum_up: np.ndarray | None = None
    cum_down: np.ndarray | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def length_m(self) -> float:
        return float(self.chainage[-1])

    @property
    def line(self) -> LineString:
        return LineString(np.column_stack([self.x, self.y]))

    # -- positions along the route -------------------------------------
    def xy_at(self, c):
        c = np.clip(c, 0, self.length_m)
        return np.interp(c, self.chainage, self.x), np.interp(c, self.chainage, self.y)

    def lonlat_at(self, c):
        x, y = self.xy_at(c)
        return self.to_ll.transform(x, y)

    def relief(self, c0, c1):
        """Ascent and descent (m) between chainages c0 < c1 (vectorised)."""
        if self.cum_up is None:
            nan = np.full(np.shape(c0), np.nan)
            return nan, nan
        up = np.interp(c1, self.chainage, self.cum_up) - np.interp(c0, self.chainage, self.cum_up)
        dn = np.interp(c1, self.chainage, self.cum_down) - np.interp(c0, self.chainage, self.cum_down)
        return up, dn

    def slice(self, c0: float, c1: float):
        """Route points between two chainages, with interpolated end points.

        Returns (lon, lat, ele, chainage) arrays; ele is None if unavailable.
        """
        inside = (self.chainage > c0) & (self.chainage < c1)
        ch = np.concatenate([[c0], self.chainage[inside], [c1]])
        lon = np.interp(ch, self.chainage, self.lon)
        lat = np.interp(ch, self.chainage, self.lat)
        ele = None if self.ele is None else np.interp(ch, self.chainage, self.ele)
        return lon, lat, ele, ch


def _hysteresis_cum(ele: np.ndarray, threshold: float):
    """Cumulative ascent/descent with a hysteresis threshold against GPS noise."""
    n = len(ele)
    up = np.zeros(n)
    dn = np.zeros(n)
    ref = ele[0]
    u = d = 0.0
    for k in range(1, n):
        diff = ele[k] - ref
        if diff >= threshold:
            u += diff
            ref = ele[k]
        elif diff <= -threshold:
            d -= diff
            ref = ele[k]
        up[k] = u
        dn[k] = d
    return up, dn


def _gpx_points(gpx: gpxpy.gpx.GPX):
    pts = [p for t in gpx.tracks for s in t.segments for p in s.points]
    if len(pts) < 2:  # planned routes are often exported as <rte>, not <trk>
        pts = [p for r in gpx.routes for p in r.points]
    return pts


def read_route(data: bytes | str, name: str = "route",
               relief_threshold_m: float = 5.0,
               gap_warning_m: float = 500.0) -> Route:
    """Parse a GPX (tracks, or routes if there are no tracks)."""
    if isinstance(data, bytes):
        data = data.decode("utf-8", errors="replace")
    gpx = gpxpy.parse(data)
    pts = _gpx_points(gpx)
    if len(pts) < 2:
        raise ValueError("The GPX contains fewer than two track or route points.")

    lon = np.array([p.longitude for p in pts], float)
    lat = np.array([p.latitude for p in pts], float)
    ele = np.array([np.nan if p.elevation is None else p.elevation for p in pts], float)

    # drop consecutive duplicates
    keep = np.ones(len(lon), bool)
    keep[1:] = (np.diff(lon) != 0) | (np.diff(lat) != 0)
    lon, lat, ele = lon[keep], lat[keep], ele[keep]

    # local azimuthal equidistant projection: metric anywhere in the world
    aeqd = pyproj.CRS.from_proj4(
        f"+proj=aeqd +lat_0={lat.mean():.6f} +lon_0={lon.mean():.6f} "
        "+datum=WGS84 +units=m +no_defs")
    to_xy = pyproj.Transformer.from_crs(4326, aeqd, always_xy=True)
    to_ll = pyproj.Transformer.from_crs(aeqd, 4326, always_xy=True)
    x, y = to_xy.transform(lon, lat)
    x, y = np.asarray(x), np.asarray(y)

    step = np.concatenate([[0.0], np.hypot(np.diff(x), np.diff(y))])
    chainage = np.cumsum(step)

    warnings = []
    big = step > gap_warning_m
    if big.any():
        warnings.append(
            f"{int(big.sum())} step(s) longer than {gap_warning_m:.0f} m "
            f"(largest {step.max():.0f} m). This is normal for planned routes, "
            "but may mean gaps in a recorded track.")

    finite = np.isfinite(ele)
    cum_up = cum_down = None
    if finite.sum() >= 2:
        if not finite.all():
            ele = np.interp(chainage, chainage[finite], ele[finite])
        cum_up, cum_down = _hysteresis_cum(ele, relief_threshold_m)
    else:
        ele = None
        warnings.append("The GPX has no elevation data: ascent is not available.")

    if gpx.tracks and gpx.tracks[0].name:
        name = gpx.tracks[0].name
    elif gpx.routes and gpx.routes[0].name:
        name = gpx.routes[0].name

    return Route(name=name, lon=lon, lat=lat, ele=ele, x=x, y=y,
                 chainage=chainage, to_xy=to_xy, to_ll=to_ll,
                 cum_up=cum_up, cum_down=cum_down, warnings=warnings)


def with_elevation(route: Route, elevation_fn, max_points: int = 2000,
                   relief_threshold_m: float = 5.0) -> Route:
    """Return a copy of `route` with elevation looked up from a DEM service.

    The route is sampled at <= max_points evenly spaced positions (one or two
    API calls), and the result is interpolated back onto every route point.
    elevation_fn: list of (lon, lat) -> array of metres.
    """
    from dataclasses import replace

    n = min(max_points, len(route.chainage))
    s = np.linspace(0.0, route.length_m, n)
    lon, lat = route.lonlat_at(s)
    z = np.asarray(elevation_fn(list(zip(lon, lat))), float)
    ok = np.isfinite(z)
    if ok.sum() < 2:
        raise ValueError("elevation service returned no usable values")
    ele = np.interp(route.chainage, s[ok], z[ok])
    up, dn = _hysteresis_cum(ele, relief_threshold_m)
    warnings = [w for w in route.warnings if "elevation" not in w]
    warnings.append("Elevation was missing from the GPX and was looked up from a "
                    "terrain model.")
    return replace(route, ele=ele, cum_up=up, cum_down=dn, warnings=warnings)
