"""Snapping stations to the route.

A station can be close to the route more than once (loops, out-and-back
routes, a route that bends back past the same town). Each separate approach
is a "pass". Every (station, pass) becomes an *anchor*: a point on the route
where a run can start or finish, with the access distance to reach it.
"""

from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from .route import Route
from .routing import Router, RoutingError

SAMPLE_M = 50.0


def _runs(mask: np.ndarray):
    """(start, end) index pairs of contiguous True runs, end exclusive."""
    edges = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def find_passes(route: Route, sx: float, sy: float, buffer_m: float,
                n_candidates: int = 6, sample_m: float = SAMPLE_M):
    """Separate approaches of the route to one station (straight-line).

    Returns a list of dicts: chainage, dist_m (closest approach) and
    candidates: array of chainages near the closest point, used as possible
    joining points when routing on the path network.
    """
    s = np.append(np.arange(0.0, route.length_m, sample_m), route.length_m)
    x, y = route.xy_at(s)
    d = np.hypot(x - sx, y - sy)

    passes = []
    for a, b in _runs(d <= buffer_m):
        k = a + int(np.argmin(d[a:b]))
        dmin = float(d[k])
        # candidate joining points: the closest point plus others in this
        # pass that are not much further away in a straight line
        near = np.arange(a, b)[d[a:b] <= dmin + max(300.0, 0.5 * dmin)]
        if len(near) > n_candidates:
            pick = np.linspace(0, len(near) - 1, n_candidates).round().astype(int)
            near = near[pick]
        cand = np.union1d(s[near], [s[k]])
        passes.append({"chainage": float(s[k]), "dist_m": dmin, "candidates": cand})
    return passes


def build_anchors(route: Route, stations: pd.DataFrame, buffer_m: float,
                  router: Router | None = None, detour_factor: float = 1.3,
                  progress: Callable[[float, str], None] | None = None,
                  batch_size: int = 8) -> pd.DataFrame:
    """One row per (station, pass), sorted by chainage.

    With a router, access_m is the walking distance on the path network to
    the best joining point; without, it is straight-line x detour_factor.
    """
    rows = []
    for _, st in stations.iterrows():
        for p_id, p in enumerate(find_passes(route, st.x, st.y, buffer_m)):
            rows.append({
                "name": st["name"], "code": st["code"], "country": st["country"],
                "lon": st["lon"], "lat": st["lat"], "pass_id": p_id,
                "chainage_m": p["chainage"],
                "straight_m": p["dist_m"],
                "access_m": p["dist_m"] * detour_factor,
                "access_method": "straight line",
                "_cands": p["candidates"],
            })
    anchors = pd.DataFrame(rows)
    if anchors.empty:
        return anchors

    if router is not None:
        _route_access(route, anchors, router, progress, batch_size)

    jl, jt = route.lonlat_at(anchors.chainage_m.to_numpy())
    anchors["join_lon"], anchors["join_lat"] = jl, jt
    anchors = anchors.drop(columns="_cands")
    return anchors.sort_values("chainage_m").reset_index(drop=True)


def _route_access(route, anchors, router, progress, batch_size):
    """Replace straight-line access with walking distance, in place."""
    groups = list(anchors.groupby(["name", "lon", "lat"], sort=False).groups.values())
    batches, cur, cur_targets = [], [], 0
    for idx in groups:
        n_t = sum(len(anchors.at[i, "_cands"]) for i in idx)
        if cur and (len(cur) >= batch_size or
                    (len(cur) + 1) * (cur_targets + n_t) > router.max_matrix_elements):
            batches.append(cur)
            cur, cur_targets = [], 0
        cur.append(idx)
        cur_targets += n_t
    if cur:
        batches.append(cur)

    for b_no, batch in enumerate(batches):
        if progress:
            progress(b_no / len(batches),
                     f"Walking distances from stations ({b_no + 1}/{len(batches)})")
        sources = [(anchors.at[idx[0], "lon"], anchors.at[idx[0], "lat"]) for idx in batch]
        t_chain, t_owner = [], []
        for s_no, idx in enumerate(batch):
            for i in idx:
                for c in anchors.at[i, "_cands"]:
                    t_chain.append(c)
                    t_owner.append((s_no, i))
        tl, tt = route.lonlat_at(np.array(t_chain))
        try:
            dist = router.matrix(sources, list(zip(tl, tt)))
        except (RoutingError, Exception) as e:  # keep straight line, flag it
            for idx in batch:
                anchors.loc[idx, "access_method"] = f"straight line (routing failed: {str(e)[:80]})"
            continue
        best = {}
        for col, (s_no, i) in enumerate(t_owner):
            v = dist[s_no, col]
            if np.isfinite(v) and (i not in best or v < best[i][0]):
                best[i] = (v, t_chain[col])
        for idx in batch:
            for i in idx:
                if i in best:
                    anchors.at[i, "access_m"] = best[i][0]
                    anchors.at[i, "chainage_m"] = best[i][1]
                    anchors.at[i, "access_method"] = "walking route"
                else:
                    anchors.at[i, "access_method"] = "straight line (no walking route found)"
    if progress:
        progress(1.0, "Walking distances done")
