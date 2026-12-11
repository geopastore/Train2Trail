"""GPX export of a station -> trail -> station option."""

from __future__ import annotations

import gpxpy.gpx
import numpy as np

from .route import Route


def section_gpx(route: Route, seg: dict, start: dict, end: dict,
                leg_in: list | None = None, leg_out: list | None = None) -> str:
    """Build one GPX track: access leg in, trail section, access leg out.

    start / end: anchor rows (name, code, lon, lat, chainage_m, join_lon, join_lat).
    leg_in / leg_out: walking routes as (lon, lat) lists; if None, a straight
    line between station and joining point is used.
    """
    if leg_in is None:
        leg_in = [(start["lon"], start["lat"]), (start["join_lon"], start["join_lat"])]
    if leg_out is None:
        leg_out = [(end["join_lon"], end["join_lat"]), (end["lon"], end["lat"])]

    lon, lat, ele, _ = route.slice(start["chainage_m"], end["chainage_m"])

    g = gpxpy.gpx.GPX()
    g.creator = "train2trail"
    title = f"{seg['start_station']} to {seg['end_station']}"
    g.name = title
    g.description = (f"{seg['total_km']} km total ({seg['run_km']} km on the route, "
                     f"{seg['access_km']} km station access)"
                     + (f", ascent {seg['ascent_m']} m" if seg.get('ascent_m') is not None
                        else ""))

    for st, label in ((start, "Start"), (end, "Finish")):
        g.waypoints.append(gpxpy.gpx.GPXWaypoint(
            latitude=st["lat"], longitude=st["lon"],
            name=f"{label}: {st['name']} station", symbol="Train"))

    trk = gpxpy.gpx.GPXTrack(name=title)
    seg_gpx = gpxpy.gpx.GPXTrackSegment()
    pts = seg_gpx.points

    # leg_in: elevation unknown (no DEM); the route section keeps its own
    for lo, la in leg_in:
        pts.append(gpxpy.gpx.GPXTrackPoint(latitude=la, longitude=lo))
    for k in range(len(lon)):
        e = None if ele is None or not np.isfinite(ele[k]) else round(float(ele[k]), 1)
        pts.append(gpxpy.gpx.GPXTrackPoint(latitude=float(lat[k]), longitude=float(lon[k]),
                                           elevation=e))
    for lo, la in leg_out:
        pts.append(gpxpy.gpx.GPXTrackPoint(latitude=la, longitude=lo))

    trk.segments.append(seg_gpx)
    g.tracks.append(trk)
    return g.to_xml()


def safe_filename(seg: dict) -> str:
    s = f"{seg['start_station']}_to_{seg['end_station']}_{seg['total_km']}km"
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in s) + ".gpx"
