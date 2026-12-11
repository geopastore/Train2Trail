"""Train2Trail: find station-to-station sections of a GPX route.

Run locally:  streamlit run app.py
"""

import hashlib
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from t2t.export import safe_filename, section_gpx
from t2t.plot import BASEMAPS, elevation_profile, make_map
from t2t.route import read_route
from t2t.routing import RoutingError, make_router
from t2t.segments import build_segments
from t2t.snap import build_anchors
from t2t.stations import load_stations, stations_in_buffer

ASSETS = Path(__file__).parent / "assets"
LOGO = ASSETS / "logo.png"   # full logo: top of the sidebar and README
ICON = ASSETS / "icon.png"   # optional square mark: browser tab + page corner

st.set_page_config(page_title="Train2Trail",
                   page_icon=str(ICON if ICON.exists() else LOGO)
                   if (ICON.exists() or LOGO.exists()) else "🚆",
                   layout="wide")
if ICON.exists():
    st.logo(str(ICON), size="large")

ACCESS_MODES = {
    "Straight line (instant)": "straight",
    "Walking route – OpenRouteService (API key)": "ors",
    "Walking route – Valhalla public server (no key)": "valhalla",
}


# ---------------------------------------------------------------------------
# cached building blocks
# ---------------------------------------------------------------------------
@st.cache_resource
def get_stations():
    return load_stations()


@st.cache_resource(max_entries=5)
def get_route(data: bytes, filename: str, relief_threshold_m: float):
    return read_route(data, name=filename.rsplit(".", 1)[0],
                      relief_threshold_m=relief_threshold_m)


def secret_ors_key():
    try:
        return st.secrets.get("ORS_API_KEY", "")
    except Exception:          # no secrets file at all
        return ""


def get_anchors(route, route_id, buffer_m, provider, api_key, detour):
    """Anchors are the only step that may call a routing API: cache per session."""
    cache = st.session_state.setdefault("anchor_cache", {})
    key = (route_id, buffer_m, provider, detour if provider == "straight" else None)
    if key in cache:
        return cache[key]
    near = stations_in_buffer(get_stations(), route, buffer_m)
    router = None if provider == "straight" else make_router(provider, api_key)
    bar = st.progress(0.0, "Snapping stations to the route") if router else None
    anchors = build_anchors(route, near, buffer_m, router=router, detour_factor=detour,
                            progress=(lambda f, t: bar.progress(f, t)) if bar else None)
    if bar:
        bar.empty()
    cache[key] = anchors
    return anchors


def get_legs(provider, api_key, start, end):
    """Walking geometry for the two access legs of the selected option."""
    if provider == "straight":
        return None, None
    cache = st.session_state.setdefault("leg_cache", {})
    router = make_router(provider, api_key)
    out = []
    for a, b in (((start.lon, start.lat), (start.join_lon, start.join_lat)),
                 ((end.join_lon, end.join_lat), (end.lon, end.lat))):
        k = (provider, round(a[0], 6), round(a[1], 6), round(b[0], 6), round(b[1], 6))
        if k not in cache:
            try:
                cache[k] = router.route(a, b)[0]
            except (RoutingError, Exception) as e:
                st.warning(f"Could not route an access leg ({e}); using a straight line.")
                cache[k] = None
        out.append(cache[k])
    return tuple(out)


def fmt_h(h):
    return f"{int(h)}:{int(round((h % 1) * 60)):02d}"


# ---------------------------------------------------------------------------
# sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    if LOGO.exists():
        st.image(str(LOGO), use_container_width=True)
    else:
        st.title("🚆 Train2Trail")
    upload = st.file_uploader("GPX route", type=["gpx"])

    with st.form("params"):
        target_km = st.slider("Distance you want to run (km)", 5, 120, 30)
        tol_km = st.slider("Tolerance (± km)", 1, 20, 5)
        buffer_km = st.slider("Buffer zone (km)", 0.5, 10.0, 3.0, 0.5,
                              help="Keep stations within this straight-line distance "
                                   "of the route.")
        include_access = st.checkbox("Count station access in the distance", True)
        mode_label = st.radio("Station ↔ trail access", list(ACCESS_MODES))
        provider = ACCESS_MODES[mode_label]

        api_key = secret_ors_key()
        if provider == "ors" and not api_key:
            api_key = st.text_input("OpenRouteService API key", type="password",
                                    help="Free at openrouteservice.org. Used only "
                                         "for this session; never stored.")

        with st.expander("Advanced"):
            min_gap_km = st.number_input("Ignore pairs closer than (km)", 0.0, 50.0, 1.0)
            pace = st.number_input("Flat pace (min/km)", 3.0, 20.0, 7.0, 0.5)
            climb = st.number_input("Extra minutes per 100 m climb", 0.0, 30.0, 6.0, 0.5)
            detour = st.number_input("Straight-line detour factor", 1.0, 3.0, 1.3, 0.1,
                                     help="Only for straight-line access.")
            relief_thr = st.number_input("Elevation noise threshold (m)", 0.0, 30.0, 5.0, 1.0)
        submitted = st.form_submit_button("Find sections", type="primary",
                                          use_container_width=True)

    basemap = st.selectbox("Base map", list(BASEMAPS))

if submitted:
    st.session_state["run"] = True


# ---------------------------------------------------------------------------
# main page
# ---------------------------------------------------------------------------
if upload is None:
    st.header("Run a trail from station to station")
    st.markdown(
        "1. Upload a GPX route (a long-distance path, a planned route, a recorded track).\n"
        "2. Choose how far you want to run and how far from the route stations may be "
        "(**buffer zone**).\n"
        "3. Press **Find sections**, tick an option in the table to see it on the map, "
        "and download its GPX: station → trail → station.\n\n"
        "Stations: Great Britain and Italy.")
    st.stop()

data = upload.getvalue()
route_id = hashlib.sha1(data).hexdigest()
try:
    route = get_route(data, upload.name, relief_thr)
except Exception as e:
    st.error(f"Could not read this GPX: {e}")
    st.stop()

st.subheader(route.name)
c = st.columns(3)
c[0].metric("Route length", f"{route.length_m / 1000:.1f} km")
if route.cum_up is not None:
    c[1].metric("Total ascent", f"{route.cum_up[-1]:,.0f} m")
c[2].metric("Points", f"{len(route.lon):,}")
for w in route.warnings:
    st.caption(f"⚠️ {w}")

if not st.session_state.get("run"):
    st_folium(make_map(route, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.info("Set your options in the sidebar and press **Find sections**.")
    st.stop()

if provider == "ors" and not api_key:
    st.warning("Enter an OpenRouteService API key, or choose another access mode.")
    st.stop()

anchors = get_anchors(route, route_id, buffer_km * 1000, provider, api_key, detour)
if anchors.empty or anchors.name.nunique() < 1 or len(anchors) < 2:
    st.warning(f"Fewer than two station approaches within {buffer_km} km of the route. "
               "Try a larger buffer zone.")
    st_folium(make_map(route, anchors, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.stop()

failed = anchors.access_method.str.startswith("straight line (")
if failed.any():
    st.caption(f"⚠️ {failed.sum()} station(s) fell back to straight-line access "
               f"({anchors.access_method[failed].iloc[0]}).")

segs = build_segments(anchors, route, target_km, tol_km, include_access,
                      min_gap_km, pace, climb)

st.markdown(f"**{anchors.name.nunique()} stations** in the buffer zone · "
            f"**{len(segs)} sections** of {target_km} ± {tol_km} km")

if segs.empty:
    st.warning("No sections match. Widen the tolerance or the buffer zone.")
    st_folium(make_map(route, anchors, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.stop()

MAX_ROWS = 300
table = pd.DataFrame({
    "From": segs.start_station,
    "To": segs.end_station,
    "Total km": segs.total_km,
    "On route km": segs.run_km,
    "Access km": segs.access_km,
    "Ascent m": segs.ascent_m,
    "Descent m": segs.descent_m,
    "Time": segs.est_time_h.map(fmt_h),
}).head(MAX_ROWS)

left, right = st.columns([6, 5], gap="medium")
with left:
    st.caption("Tick an option to show it on the map and download it."
               + (f" Showing the best {MAX_ROWS}." if len(segs) > MAX_ROWS else ""))
    event = st.dataframe(table, hide_index=True, on_select="rerun",
                         selection_mode="single-row",
                         height=min(520, 35 * (len(table) + 1) + 3),
                         key=f"table_{route_id}_{len(segs)}")
    rows = event.selection.rows

with right:
    if rows:
        seg = segs.iloc[rows[0]]
        s, e = anchors.loc[seg.start_anchor], anchors.loc[seg.end_anchor]
        legs = get_legs(provider, api_key, s, e)
        st_folium(make_map(route, anchors, seg, legs, basemap=basemap), height=440,
                  use_container_width=True, returned_objects=[],
                  key=f"map_{rows[0]}")
        gpx = section_gpx(route, seg.to_dict(), s.to_dict(), e.to_dict(), *legs)
        st.download_button(f"⬇️ Download GPX: {seg.start_station} → {seg.end_station}",
                           gpx, file_name=safe_filename(seg.to_dict()),
                           mime="application/gpx+xml", type="primary",
                           on_click="ignore", use_container_width=True)
        if provider == "straight":
            st.caption("Access legs are straight lines in this mode. Choose a walking-route "
                       "mode to get them along roads and paths.")
    else:
        st_folium(make_map(route, anchors, basemap=basemap), height=440,
                  use_container_width=True, returned_objects=[], key="map_overview")

fig = elevation_profile(route,
                        *(anchors.loc[[seg.start_anchor, seg.end_anchor], "chainage_m"]
                          if rows else (None, None)))
if fig is not None:
    st.plotly_chart(fig, use_container_width=True)

st.caption(
    "Stations: [uk-railway-stations](https://github.com/davwheat/uk-railway-stations) and "
    "[Trainline EU stations](https://github.com/trainline-eu/stations), ODbL. "
    "Maps and routing: © OpenStreetMap contributors. Times are rough estimates. "
    "Check the timetable and that the station is open before you travel.")
