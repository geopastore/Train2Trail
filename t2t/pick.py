"""Sections between stations the user picks by hand.

The picked section is returned as its own Route (chainage from 0), so the
existing GPX export, relief and profile code works for it unchanged, also
when it runs against the GPX direction or wraps around a loop.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from .route import Route, _hysteresis_cum

LOOP_GAP_M = 1000.0   # start and end closer than this: the route is a loop


def loop_gap_m(route: Route) -> float:
    """Straight-line distance between the first and last point of the route."""
    return float(np.hypot(route.x[-1] - route.x[0], route.y[-1] - route.y[0]))


def is_loop(route: Route) -> bool:
    return loop_gap_m(route) <= LOOP_GAP_M


def sub_route(route: Route, c0: float, c1: float | None = None,
              reverse: bool = False, relief_threshold_m: float = 5.0) -> Route:
    """The route between chainages c0 and c1 as a new Route.

    c1=None means a round loop: from c0 to the end of the route, then from
    the start back to c0. reverse=True runs it the other way.
    """
    if c1 is None:
        lon1, lat1, ele1, _ = route.slice(c0, route.length_m)
        lon2, lat2, ele2, _ = route.slice(0.0, c0)
        lon = np.concatenate([lon1, lon2[1:]])
        lat = np.concatenate([lat1, lat2[1:]])
        ele = None if ele1 is None else np.concatenate([ele1, ele2[1:]])
    else:
        a, b = sorted((c0, c1))
        lon, lat, ele, _ = route.slice(a, b)
    if reverse:
        lon, lat = lon[::-1], lat[::-1]
        ele = None if ele is None else ele[::-1]

    x, y = route.to_xy.transform(lon, lat)
    x, y = np.asarray(x), np.asarray(y)
    step = np.concatenate([[0.0], np.hypot(np.diff(x), np.diff(y))])
    keep = np.ones(len(x), bool)
    keep[1:] = step[1:] > 0                 # drop duplicate joins
    lon, lat, x, y, step = lon[keep], lat[keep], x[keep], y[keep], step[keep]
    ele = None if ele is None else ele[keep]
    chainage = np.cumsum(step)

    up = dn = None
    if ele is not None:
        up, dn = _hysteresis_cum(ele, relief_threshold_m)
    return replace(route, lon=lon, lat=lat, ele=ele, x=x, y=y, chainage=chainage,
                   cum_up=up, cum_down=dn, warnings=[])
