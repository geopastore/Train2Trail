"""Walking routes for the station <-> trail access legs.

Two providers behind one interface:
  * OpenRouteService (ORS), profile foot-hiking: needs a free API key,
    https://openrouteservice.org/dev/#/signup
  * Valhalla public server (FOSSGIS), costing pedestrian: no key, but a
    best-effort community server with no guarantees and a fair-use policy.

Both use OpenStreetMap data. Coordinates are (lon, lat) throughout.
"""

from __future__ import annotations

import time

import numpy as np
import requests

UA = {"User-Agent": "train2trail-app"}


class RoutingError(RuntimeError):
    pass


class Router:
    name = "base"
    max_matrix_elements = 2500   # sources x destinations per request
    min_interval_s = 0.0         # polite spacing between requests

    def __init__(self):
        self._last = 0.0

    def _throttle(self):
        wait = self.min_interval_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def matrix(self, sources, targets) -> np.ndarray:
        """Walking distance (m) from each source to each target; NaN if none."""
        raise NotImplementedError

    def route(self, a, b):
        """Walking route a -> b. Returns (list of (lon, lat), distance_m)."""
        raise NotImplementedError


class ORS(Router):
    name = "OpenRouteService"
    url = "https://api.openrouteservice.org/v2"
    max_matrix_elements = 3000
    min_interval_s = 1.6         # free plan allows ~40 requests / minute

    def __init__(self, api_key: str, profile: str = "foot-hiking"):
        super().__init__()
        if not api_key:
            raise RoutingError("OpenRouteService needs an API key.")
        self.headers = {**UA, "Authorization": api_key,
                        "Content-Type": "application/json"}
        self.profile = profile

    def _post(self, path, body):
        self._throttle()
        r = requests.post(f"{self.url}/{path}", json=body,
                          headers=self.headers, timeout=60)
        if r.status_code != 200:
            raise RoutingError(f"ORS {r.status_code}: {r.text[:300]}")
        return r.json()

    def matrix(self, sources, targets):
        locs = [list(map(float, p)) for p in (*sources, *targets)]
        ns = len(sources)
        js = self._post(f"matrix/{self.profile}", {
            "locations": locs,
            "sources": list(range(ns)),
            "destinations": list(range(ns, len(locs))),
            "metrics": ["distance"],
        })
        return np.array([[np.nan if v is None else v for v in row]
                         for row in js["distances"]], float)

    def route(self, a, b):
        js = self._post(f"directions/{self.profile}/geojson",
                        {"coordinates": [list(map(float, a)), list(map(float, b))]})
        f = js["features"][0]
        return ([tuple(c[:2]) for c in f["geometry"]["coordinates"]],
                float(f["properties"]["summary"]["distance"]))


class Valhalla(Router):
    name = "Valhalla (public)"
    max_matrix_elements = 50
    min_interval_s = 1.0

    def __init__(self, url: str = "https://valhalla1.openstreetmap.de"):
        super().__init__()
        self.url = url.rstrip("/")

    def _post(self, path, body):
        self._throttle()
        r = requests.post(f"{self.url}/{path}", json=body, headers=UA, timeout=60)
        if r.status_code != 200:
            raise RoutingError(f"Valhalla {r.status_code}: {r.text[:300]}")
        return r.json()

    @staticmethod
    def _loc(p):
        return {"lon": float(p[0]), "lat": float(p[1])}

    def matrix(self, sources, targets):
        js = self._post("sources_to_targets", {
            "sources": [self._loc(p) for p in sources],
            "targets": [self._loc(p) for p in targets],
            "costing": "pedestrian", "units": "kilometers",
        })
        res = js["sources_to_targets"]
        if isinstance(res, dict):                       # newer, compact format
            out = np.array(res["distances"], dtype=float)
        else:                                           # classic verbose format
            out = np.array([[np.nan if c.get("distance") is None else c["distance"]
                             for c in row] for row in res], float)
        return out * 1000.0

    def route(self, a, b):
        js = self._post("route", {
            "locations": [self._loc(a), self._loc(b)],
            "costing": "pedestrian",
            "directions_options": {"units": "kilometers"},
        })
        trip = js["trip"]
        coords = []
        for leg in trip["legs"]:
            coords += decode_polyline(leg["shape"], precision=6)
        return coords, float(trip["summary"]["length"]) * 1000.0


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


def make_router(provider: str, api_key: str | None = None) -> Router | None:
    if provider == "ors":
        return ORS(api_key or "")
    if provider == "valhalla":
        return Valhalla()
    return None
