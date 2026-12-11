import gpxpy
import numpy as np

from t2t.export import section_gpx
from t2t.route import read_route, with_elevation
from t2t.routing import FallbackRouter, Router, RoutingError, decode_polyline
from t2t.segments import build_segments
from t2t.snap import build_anchors, find_passes
from t2t.stations import stations_in_buffer

from conftest import ROUTE_STATIONS, make_gpx


def test_route_length_and_relief(thames_vertices):
    r = read_route(make_gpx(thames_vertices))
    assert 25_000 < r.length_m < 45_000
    assert r.cum_up[-1] > 0
    up, dn = r.relief(0.0, r.length_m)
    assert np.isclose(up, r.cum_up[-1])


def test_rte_and_no_elevation(thames_vertices):
    r = read_route(make_gpx(thames_vertices, ele=False, kind="rte"))
    assert r.ele is None and r.length_m > 25_000
    assert any("elevation" in w for w in r.warnings)


def test_stations_and_segments(stations, thames_vertices):
    r = read_route(make_gpx(thames_vertices))
    near = stations_in_buffer(stations, r, 1500)
    assert set(ROUTE_STATIONS) <= set(near.name)
    assert (near.dist_m <= 1500).all()
    a = build_anchors(r, near, 1500, router=None, detour_factor=1.3)
    assert a.chainage_m.is_monotonic_increasing
    segs = build_segments(a, r, target_km=15, tol_km=5)
    assert len(segs) and (abs(segs.total_km - 15) <= 5).all()
    assert (segs.run_km > 0).all()
    # GPX of best option parses and starts / ends at the stations
    seg = segs.iloc[0]
    s, e = a.loc[seg.start_anchor], a.loc[seg.end_anchor]
    g = gpxpy.parse(section_gpx(r, seg.to_dict(), s.to_dict(), e.to_dict()))
    pts = g.tracks[0].segments[0].points
    assert np.isclose(pts[0].latitude, s.lat) and np.isclose(pts[-1].longitude, e.lon)
    assert len(g.waypoints) == 2


def test_out_and_back_gives_two_passes(stations, thames_vertices):
    v = thames_vertices[:3]
    r = read_route(make_gpx(v + v[::-1][1:]))
    gb = stations.set_index("name")
    x, y = r.to_xy.transform(gb.loc["Tilehurst", "lon"], gb.loc["Tilehurst", "lat"])
    assert len(find_passes(r, x, y, 1500)) == 2


def test_polyline_decoder():
    # Google's documented example, precision 5
    pts = decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5)
    assert np.allclose(pts, [(-120.2, 38.5), (-120.95, 40.7), (-126.453, 43.252)])


class FakeRouter(Router):
    """Walking distance = 1.5 x straight line; counts requests."""
    name = "Fake"
    max_matrix_elements = 3000

    def __init__(self):
        super().__init__()
        self.calls = 0

    def _matrix(self, sources, targets):
        self.calls += 1
        s, t = np.array(sources), np.array(targets)
        dx = (s[:, None, 0] - t[None, :, 0]) * 111_000 * np.cos(np.radians(51.5))
        dy = (s[:, None, 1] - t[None, :, 1]) * 111_000
        return 1.5 * np.hypot(dx, dy)

    def _elevation(self, pts):
        return np.array([100 + 1000 * (la - 51.4) for _, la in pts])


class QuotaRouter(Router):
    """Always answers 'quota exceeded'."""
    name = "Quota"

    def __init__(self):
        super().__init__()
        self.calls = 0

    def _matrix(self, sources, targets):
        self.calls += 1
        raise RoutingError("429 quota", 429)


def test_routed_anchors_batch_calls(stations, thames_vertices):
    r = read_route(make_gpx(thames_vertices))
    near = stations_in_buffer(stations, r, 1500)
    fr = FakeRouter()
    a = build_anchors(r, near, 1500, router=FallbackRouter([fr]))
    assert (a.access_method == "walking route (Fake)").all()
    assert fr.calls <= int(np.ceil(near.name.nunique() / 8))  # batched, not per pair
    assert (a.access_m >= a.straight_m * 1.4).all()


def test_fallback_skips_exhausted_provider(stations, thames_vertices):
    r = read_route(make_gpx(thames_vertices))
    near = stations_in_buffer(stations, r, 3000)
    q, fr = QuotaRouter(), FakeRouter()
    a = build_anchors(r, near, 3000, router=FallbackRouter([q, fr]), batch_size=2)
    assert q.calls == 1                      # asked once, then skipped
    assert (a.access_method == "walking route (Fake)").all()


def test_small_matrix_limit_splits_requests(stations, thames_vertices):
    r = read_route(make_gpx(thames_vertices))
    near = stations_in_buffer(stations, r, 1500)
    fr = FakeRouter()
    fr.max_matrix_elements = 3
    a = build_anchors(r, near, 1500, router=FallbackRouter([fr]))
    big = FakeRouter()
    b = build_anchors(r, near, 1500, router=FallbackRouter([big]))
    assert fr.calls > big.calls
    assert np.allclose(a.access_m, b.access_m)


def test_elevation_lookup(thames_vertices):
    r = read_route(make_gpx(thames_vertices, ele=False))
    assert r.ele is None
    r2 = with_elevation(r, FallbackRouter([FakeRouter()]).elevation)
    assert r2.ele is not None and r2.cum_up[-1] > 0 and r.ele is None


def test_pick_sub_route_reverse_and_loop(thames_vertices):
    from t2t.pick import is_loop, sub_route

    route = read_route(make_gpx(thames_vertices))
    assert not is_loop(route)
    fwd = sub_route(route, 2000, 8000)
    rev = sub_route(route, 8000, 2000, reverse=True)
    assert abs(fwd.length_m - 6000) < 1 and abs(rev.length_m - 6000) < 1
    assert np.isclose(fwd.lon[0], rev.lon[-1]) and np.isclose(fwd.lat[-1], rev.lat[0])
    # ascent one way is descent the other way
    assert abs(fwd.cum_up[-1] - rev.cum_down[-1]) < 6

    loop = read_route(make_gpx(thames_vertices[:3] + thames_vertices[:3][::-1][1:]
                               + [thames_vertices[0]]))
    # out-and-back is closed: start == end
    assert is_loop(loop)
    c = 3000.0
    whole = sub_route(loop, c, None)
    assert abs(whole.length_m - loop.length_m) < 1
    assert np.isclose(whole.lon[0], whole.lon[-1]) and np.isclose(whole.lat[0], whole.lat[-1])
    gpx = gpxpy.parse(section_gpx(
        whole, {"start_station": "A", "end_station": "A", "run_km": 1, "access_km": 0,
                "total_km": 1, "ascent_m": None},
        {"name": "A", "lon": whole.lon[0], "lat": whole.lat[0], "chainage_m": 0.0,
         "join_lon": whole.lon[0], "join_lat": whole.lat[0]},
        {"name": "A", "lon": whole.lon[0], "lat": whole.lat[0],
         "chainage_m": whole.length_m, "join_lon": whole.lon[0],
         "join_lat": whole.lat[0]}))
    assert len(gpx.tracks[0].segments[0].points) > 10


def test_sections_unique_stations():
    """No section starts and ends at the same station, and each pair is listed once,
    even when the route passes a station twice (loop / out-and-back)."""
    import numpy as np
    import pandas as pd
    from t2t.route import read_route
    from t2t.snap import build_anchors
    from t2t.stations import drop_duplicate_stations, stations_in_buffer

    # out-and-back: east 10 km then back west, so every station is passed twice
    lons = list(np.linspace(-1.0, -0.86, 40)) + list(np.linspace(-0.86, -1.0, 40))
    pts = "".join(f'<trkpt lat="51.5" lon="{x:.5f}"/>' for x in lons)
    gpx = (f'<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
           f'{pts}</trkseg></trk></gpx>').encode()
    r = read_route(gpx, name="oab")
    st = pd.DataFrame({"name": ["A", "B", "C", "B"], "code": ["1", "2", "3", "9"],
                       "country": ["GB"] * 4, "lat": [51.503, 51.497, 51.502, 51.4971],
                       "lon": [-0.98, -0.94, -0.91, -0.9401]})
    st = drop_duplicate_stations(st)
    assert len(st) == 3                         # the second "B" is the same station
    a = build_anchors(r, stations_in_buffer(st, r, 1500), 1500)
    assert len(a) == 6                          # 3 stations x 2 passes
    segs = build_segments(a, r, target_km=8)    # no tolerance: everything, sorted
    assert not (segs.start_station == segs.end_station).any()
    assert not segs.duplicated(["start_station", "end_station"]).any()
    diffs = (segs.total_km - 8).abs().to_numpy()
    assert (np.diff(diffs) >= -1e-9).all()      # closest to the target first


def test_sections_window(stations, thames_vertices):
    """With a fixed window, only sections within target ± window are listed."""
    from t2t.route import read_route
    from t2t.snap import build_anchors
    from t2t.stations import stations_in_buffer
    from conftest import make_gpx
    r = read_route(make_gpx(thames_vertices).encode(), name="t")
    a = build_anchors(r, stations_in_buffer(stations, r, 3000), 3000)
    allsegs = build_segments(a, r, target_km=15)
    segs = build_segments(a, r, target_km=15, tol_km=10)
    assert len(segs) and len(segs) <= len(allsegs)
    assert ((segs.total_km - 15).abs() <= 10).all()
