"""Walking routes and elevation for the station <-> trail access legs.

Providers (both use OpenStreetMap data, coordinates are (lon, lat)):
  * OpenRouteService (ORS), profile foot-hiking. Needs a free API key from
    https://account.heigit.org/signup . Standard plan per day: Matrix 500,
    Directions 2000, Elevation 2000; 40 requests/minute.
  * Valhalla public server (FOSSGIS), costing pedestrian. No key and no
    sign-up; a volunteer-run, best-effort server under a fair-use policy.

FallbackRouter tries them in order: ORS first when a key is available, then
Valhalla. A provider that answers 401/403/429 (bad key, quota used up) is
skipped for the rest of the session.
"""

from __future__ import annotations

import time

import numpy as np
import requests

UA = {"User-Agent": "train2trail-app"}


class RoutingError(RuntimeError):
    def __init__(self, msg, status=None):
        super().__init__(msg)
        self.status = status


class Router:
    name = "base"
    max_matrix_elements = 2500   # sources x targets per request
    max_elevation_points = 2000
    min_interval_s = 0.0         # polite spacing between requests

    def __init__(self):
        self._last = 0.0

    def _throttle(self):
        wait = self.min_interval_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _post(self, url, body, headers):
        self._throttle()
        try:
            r = requests.post(url, json=body, headers=headers, timeout=60)
        except requests.RequestException as e:
            raise RoutingError(f"{self.name}: {e}") from e
        if r.status_code != 200:
            raise RoutingError(f"{self.name} {r.status_code}: {r.text[:200]}",
                               r.status_code)
        return r.json()

    # -- provider-specific ---------------------------------------------------
    def _matrix(self, sources, targets) -> np.ndarray:
        raise NotImplementedError

    def route(self, a, b):
        """Walking route a -> b. Returns (list of (lon, lat), distance_m)."""
        raise NotImplementedError

    def _elevation(self, pts) -> np.ndarray:
        raise NotImplementedError

    # -- generic -------------------------------------------------------------
    def rows(self, sources, target_lists):
        """Distance (m) from each source to its own targets: list of arrays.

        One combined matrix request when it fits the provider's limit,
        otherwise one (or more) requests per source.
        """
        all_t = [t for ts in target_lists for t in ts]
        if len(sources) * len(all_t) <= self.max_matrix_elements:
            m = self._matrix(sources, all_t)
            out, k = [], 0
            for i, ts in enumerate(target_lists):
                out.append(m[i, k:k + len(ts)])
                k += len(ts)
            return out
        out = []
        step = max(1, self.max_matrix_elements)
        for s, ts in zip(sources, target_lists):
            parts = [self._matrix([s], ts[k:k + step])[0] for k in range(0, len(ts), step)]
            out.append(np.concatenate(parts) if parts else np.array([]))
        return out

    def elevation(self, pts) -> np.ndarray:
        """Elevation (m) for a list of (lon, lat) points."""
        n = self.max_elevation_points
        return np.concatenate([self._elevation(pts[k:k + n]) for k in range(0, len(pts), n)])


class ORS(Router):
    name = "OpenRouteService"
    url = "https://api.openrouteservice.org"
    max_matrix_elements = 3000
    max_elevation_points = 2000
    min_interval_s = 1.6         # 40 requests / minute

    def __init__(self, api_key: str, profile: str = "foot-hiking"):
        super().__init__()
        if not api_key:
            raise RoutingError("OpenRouteService needs an API key.")
        self.headers = {**UA, "Authorization": api_key,
                        "Content-Type": "application/json"}
        self.profile = profile

    def _matrix(self, sources, targets):
        locs = [list(map(float, p)) for p in (*sources, *targets)]
        ns = len(sources)
        js = self._post(f"{self.url}/v2/matrix/{self.profile}", {
            "locations": locs,
            "sources": list(range(ns)),
            "destinations": list(range(ns, len(locs))),
            "metrics": ["distance"],
        }, self.headers)
        return np.array([[np.nan if v is None else v for v in row]
                         for row in js["distances"]], float)

    def route(self, a, b):
        js = self._post(f"{self.url}/v2/directions/{self.profile}/geojson",
                        {"coordinates": [list(map(float, a)), list(map(float, b))]},
                        self.headers)
        f = js["features"][0]
        return ([tuple(c[:2]) for c in f["geometry"]["coordinates"]],
                float(f["properties"]["summary"]["distance"]))

    def _elevation(self, pts):
        js = self._post(f"{self.url}/elevation/line", {
            "format_in": "geojson", "format_out": "geojson",
            "geometry": {"type": "LineString",
                         "coordinates": [[float(x), float(y)] for x, y in pts]},
        }, self.headers)
        z = np.array([c[2] for c in js["geometry"]["coordinates"]], float)
        if len(z) != len(pts):
            raise RoutingError("ORS elevation returned a different number of points")
        return z


class Valhalla(Router):
    name = "Valhalla"
    max_matrix_elements = 50
    max_elevation_points = 1000
    min_interval_s = 1.0

    def __init__(self, url: str = "https://valhalla1.openstreetmap.de"):
        super().__init__()
        self.url = url.rstrip("/")

    @staticmethod
    def _loc(p):
        return {"lon": float(p[0]), "lat": float(p[1])}

    def _matrix(self, sources, targets):
        js = self._post(f"{self.url}/sources_to_targets", {
            "sources": [self._loc(p) for p in sources],
            "targets": [self._loc(p) for p in targets],
            "costing": "pedestrian", "units": "kilometers",
        }, UA)
        res = js["sources_to_targets"]
        if isinstance(res, dict):                       # compact format
            out = np.array([[np.nan if v is None else v for v in row]
                            for row in res["distances"]], float)
        else:                                           # verbose format
            out = np.array([[np.nan if c.get("distance") is None else c["distance"]
                             for c in row] for row in res], float)
        return out * 1000.0

    def route(self, a, b):
        js = self._post(f"{self.url}/route", {
            "locations": [self._loc(a), self._loc(b)],
            "costing": "pedestrian",
            "directions_options": {"units": "kilometers"},
        }, UA)
        trip = js["trip"]
        coords = []
        for leg in trip["legs"]:
            coords += decode_polyline(leg["shape"], precision=6)
        return coords, float(trip["summary"]["length"]) * 1000.0

    def _elevation(self, pts):
        js = self._post(f"{self.url}/height",
                        {"shape": [{"lon": float(x), "lat": float(y)} for x, y in pts],
                         "range": False}, UA)
        return np.array([np.nan if h is None else h for h in js["height"]], float)


class FallbackRouter:
    """Try several routers in order; remember the one that answered."""

    def __init__(self, routers):
        self.routers = list(routers)
        self.dead = set()
        self.last_used = None
        self.errors = []

    @property
    def name(self):
        return " → ".join(r.name for r in self.routers)

    def _call(self, method, *args):
        for r in self.routers:
            if r.name in self.dead:
                continue
            try:
                out = getattr(r, method)(*args)
                self.last_used = r.name
                return out
            except (RoutingError, KeyError, ValueError, TypeError, IndexError) as e:
                self.errors.append(str(e)[:200])
                if getattr(e, "status", None) in (401, 403, 429):
                    self.dead.add(r.name)       # bad key / quota: stop asking
        raise RoutingError("; ".join(self.errors[-len(self.routers):]) or "no router")

    def rows(self, sources, target_lists):
        return self._call("rows", sources, target_lists)

    def route(self, a, b):
        return self._call("route", a, b)

    def elevation(self, pts):
        return self._call("elevation", pts)


def decode_polyline(s: str, precision: int = 6):
    """Decode a Google-style encoded polyline into (lon, lat) tuples."""
    coords, idx, lat, lon = [], 0, 0, 0
    factor = 10 ** precision
    while idx < len(s):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += delta
            else:
                lon += delta
        coords.append((lon / factor, lat / factor))
    return coords


def make_router(mode: str, ors_key: str | None = None) -> FallbackRouter | None:
    """mode: 'auto' (ORS if key, then Valhalla), 'valhalla', or 'straight'."""
    if mode == "straight":
        return None
    routers = [ORS(ors_key)] if (mode == "auto" and ors_key) else []
    routers.append(Valhalla())
    return FallbackRouter(routers)
