import numpy as np
import pandas as pd
import pytest

from t2t.stations import load_stations

ROUTE_STATIONS = ["Reading", "Tilehurst", "Pangbourne", "Goring & Streatley",
                  "Cholsey", "Didcot Parkway"]


def make_gpx(lonlat, ele=True, step_m=20, kind="trk"):
    """Densified synthetic GPX through the given (lon, lat) vertices."""
    pts = []
    for (lo0, la0), (lo1, la1) in zip(lonlat[:-1], lonlat[1:]):
        d = np.hypot((lo1 - lo0) * 111_000 * np.cos(np.radians(la0)), (la1 - la0) * 111_000)
        n = max(2, int(d / step_m))
        for t in np.linspace(0, 1, n, endpoint=False):
            pts.append((lo0 + t * (lo1 - lo0), la0 + t * (la1 - la0)))
    pts.append(lonlat[-1])
    rows = []
    for k, (lo, la) in enumerate(pts):
        e = f"<ele>{60 + 40 * np.sin(k / 150):.1f}</ele>" if ele else ""
        tag = "trkpt" if kind == "trk" else "rtept"
        rows.append(f'<{tag} lat="{la:.6f}" lon="{lo:.6f}">{e}</{tag}>')
    body = "".join(rows)
    if kind == "trk":
        body = f"<trk><name>Test path</name><trkseg>{body}</trkseg></trk>"
    else:
        body = f"<rte><name>Test path</name>{body}</rte>"
    return ('<?xml version="1.0"?><gpx version="1.1" creator="test" '
            f'xmlns="http://www.topografix.com/GPX/1/1">{body}</gpx>')


@pytest.fixture(scope="session")
def stations():
    return load_stations()


@pytest.fixture(scope="session")
def thames_vertices(stations):
    gb = stations[stations.country == "GB"].set_index("name")
    # path runs ~700 m north of each station
    return [(gb.loc[n, "lon"], gb.loc[n, "lat"] + 0.0063) for n in ROUTE_STATIONS]
