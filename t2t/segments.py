"""Enumerate station-to-station sections that match a target distance."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .route import Route


def estimate_time_h(dist_km, ascent_m, flat_pace_min_km=7.0, min_per_100m_gain=6.0):
    """Naismith-style running time estimate, in hours."""
    asc = np.nan_to_num(np.asarray(ascent_m, float), nan=0.0)
    return (np.asarray(dist_km) * flat_pace_min_km + asc / 100 * min_per_100m_gain) / 60


def build_segments(anchors: pd.DataFrame, route: Route,
                   target_km: float = 40, tol_km: float = 5,
                   include_access: bool = True, min_gap_km: float = 1,
                   flat_pace_min_km: float = 7, min_per_100m_gain: float = 6
                   ) -> pd.DataFrame:
    """All anchor pairs (i before j along the route) within target +/- tol.

    A station may pair with itself on a different pass (e.g. a loop that
    starts and finishes at the same station).
    """
    n = len(anchors)
    if n < 2:
        return pd.DataFrame()

    i, j = np.triu_indices(n, k=1)
    a = anchors
    ch = a.chainage_m.to_numpy()
    acc = a.access_m.to_numpy()
    same_anchor = (a.name.to_numpy()[i] == a.name.to_numpy()[j]) & \
                  (a.pass_id.to_numpy()[i] == a.pass_id.to_numpy()[j])

    run_km = (ch[j] - ch[i]) / 1000
    access_km = (acc[i] + acc[j]) / 1000
    total_km = run_km + access_km if include_access else run_km

    ok = (~same_anchor) & (run_km >= min_gap_km) & (np.abs(total_km - target_km) <= tol_km)
    i, j, run_km, access_km, total_km = i[ok], j[ok], run_km[ok], access_km[ok], total_km[ok]
    if not len(i):
        return pd.DataFrame()

    up, dn = route.relief(ch[i], ch[j])
    out = pd.DataFrame({
        "start_station": a.name.to_numpy()[i],
        "start_code": a.code.to_numpy()[i],
        "end_station": a.name.to_numpy()[j],
        "end_code": a.code.to_numpy()[j],
        "run_km": run_km.round(2),
        "access_km": access_km.round(2),
        "total_km": total_km.round(2),
        "ascent_m": np.round(up),
        "descent_m": np.round(dn),
        "est_time_h": estimate_time_h(total_km, up, flat_pace_min_km,
                                      min_per_100m_gain).round(2),
        "start_anchor": i,
        "end_anchor": j,
    })
    out["_diff"] = (out.total_km - target_km).abs()
    out = out.sort_values("_diff").drop(columns="_diff").reset_index(drop=True)
    return out
