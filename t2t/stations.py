"""Station list: load the prebuilt file and filter to the route's buffer zone."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import shapely

from .route import Route

DATA = Path(__file__).resolve().parent.parent / "data" / "stations.csv"


def load_stations(path: Path | str = DATA) -> pd.DataFrame:
    """Columns: name, code, country, lat, lon (built by scripts/build_stations.py)."""
    df = pd.read_csv(path, dtype={"code": str})
    df = df.dropna(subset=["lat", "lon"]).reset_index(drop=True)
    return drop_duplicate_stations(df)


def drop_duplicate_stations(df: pd.DataFrame, within_m: float = 1000) -> pd.DataFrame:
    """One row per station: the sources list a few stations twice (two codes,
    same name, same place). Same name and country within `within_m` = same."""
    keep = np.ones(len(df), bool)
    dup = df.duplicated(["name", "country"], keep=False)
    for _, g in df[dup].groupby(["name", "country"]):
        kept = []
        for i, r in g.iterrows():
            for k in kept:
                dy = (r.lat - df.at[k, "lat"]) * 111_000
                dx = (r.lon - df.at[k, "lon"]) * 111_000 * np.cos(np.radians(r.lat))
                if np.hypot(dx, dy) <= within_m:
                    keep[i] = False
                    break
            else:
                kept.append(i)
    return df[keep].reset_index(drop=True)


def stations_in_buffer(stations: pd.DataFrame, route: Route,
                       buffer_m: float) -> pd.DataFrame:
    """Stations whose straight-line distance to the route is <= buffer_m.

    Adds columns x, y (local metric) and dist_m (straight-line distance).
    """
    # cheap lon/lat bounding-box prefilter (1 deg lat ~ 111 km)
    pad_lat = buffer_m / 111_000 + 0.01
    pad_lon = pad_lat / max(np.cos(np.radians(np.abs(route.lat).max())), 0.2)
    bb = ((stations.lon >= route.lon.min() - pad_lon) &
          (stations.lon <= route.lon.max() + pad_lon) &
          (stations.lat >= route.lat.min() - pad_lat) &
          (stations.lat <= route.lat.max() + pad_lat))
    st = stations[bb].copy()
    if st.empty:
        return st.assign(x=[], y=[], dist_m=[])

    x, y = route.to_xy.transform(st.lon.to_numpy(), st.lat.to_numpy())
    st["x"], st["y"] = x, y
    st["dist_m"] = shapely.distance(shapely.points(x, y), route.line)
    return st[st.dist_m <= buffer_m].sort_values("dist_m").reset_index(drop=True)
