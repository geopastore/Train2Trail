"""Train2Trail: find station-to-station sections of a GPX route.

Run locally:  streamlit run app.py
"""

import hashlib
import itertools
import math
import re
import time
from contextlib import contextmanager
from pathlib import Path

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from t2t.export import safe_filename, section_gpx
from t2t import gpx_picker as picker
from t2t.plot import BASEMAPS, elevation_profile, make_map
from t2t.route import read_route, with_elevation
from t2t.routing import make_router
from t2t.pick import is_loop, loop_gap_m, sub_route
from t2t.segments import build_segments, estimate_time_h
from t2t.snap import build_anchors
from t2t.stations import load_stations, stations_in_buffer

ASSETS = Path(__file__).parent / "assets"
LOGO = ASSETS / "logo.png"   # full logo: top of the sidebar and README
LOGO_HD = ASSETS / "logo_hd.png"   # sharp full-colour copy: landing page
ICON = ASSETS / "icon.png"   # optional square mark: browser tab + page corner

st.set_page_config(page_title="Train2Trail",
                   page_icon=str(ICON if ICON.exists() else LOGO)
                   if (ICON.exists() or LOGO.exists()) else "🚆",
                   layout="wide",
                   # The upload and all the settings are in the main page; the
                   # sidebar only holds extras (base map, manual), so on a
                   # phone it starts closed.
                   initial_sidebar_state="auto")
if ICON.exists():
    st.logo(str(ICON), size="large")

ACCESS_MODES = {
    "Walking route on roads and paths": "auto",
    "Straight line (instant)": "straight",
}
CACHE_TTL_S = 24 * 3600
WINDOW_KM = 10          # Find sections: list sections within target ± this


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


@st.cache_resource
def _shared():
    """One cache for every visitor of the app: an API answer is paid for once."""
    return {}


def cache_get(key):
    hit = _shared().get(key)
    if hit and time.time() - hit[0] < CACHE_TTL_S:
        return hit[1]
    return None


def cache_put(key, value):
    c = _shared()
    if len(c) > 1000:                                  # drop the oldest entries
        for k in sorted(c, key=lambda k: c[k][0])[:200]:
            c.pop(k, None)
    c[key] = (time.time(), value)


_BUSY = itertools.count()


@contextmanager
def busy(message, progress=False):
    """A clearly visible 'working' card with a spinning wheel (and a bar)."""
    ph = st.empty()
    with ph.container(key=f"busy_{next(_BUSY)}"):
        st.markdown(f'<div class="t2t-busy"><div class="t2t-wheel"></div>'
                    f'<div>{message}</div></div>', unsafe_allow_html=True)
        bar = st.progress(0.0) if progress else None
    try:
        yield bar
    finally:
        ph.empty()


def secret_ors_key():
    try:
        return st.secrets.get("ORS_API_KEY", "")
    except Exception:          # no secrets file at all
        return ""


def service_id(mode, api_key):
    if mode == "straight":
        return "straight"
    return "ors+valhalla" if (mode == "auto" and api_key) else "valhalla"


def add_elevation(route, route_id, relief_thr, mode, api_key):
    """Look up elevation once per route (shared by all visitors)."""
    if route.ele is not None:
        return route
    key = ("ele", route_id, relief_thr)
    hit = cache_get(key)
    if hit is not None:
        return hit
    router = make_router("auto" if mode == "straight" else mode, api_key)
    try:
        with busy("Looking up the elevation of your route…"):
            out = with_elevation(route, router.elevation, relief_threshold_m=relief_thr)
    except Exception:
        return route                       # keep going without ascent
    cache_put(key, out)
    return out


def get_anchors(route, route_id, buffer_m, mode, api_key, detour):
    """Anchors are the step that calls the routing matrix: shared cache."""
    sid = service_id(mode, api_key)
    key = ("anchors", route_id, buffer_m, sid, detour if sid == "straight" else None)
    hit = cache_get(key)
    if hit is not None:
        return hit
    near = stations_in_buffer(get_stations(), route, buffer_m)
    router = make_router(mode, api_key)
    msg = (f"Fetching the stations near your route ({len(near)} found) and their "
           "walking routes to the trail… This can take up to a minute."
           if router else "Fetching the stations near your route…")
    with busy(msg, progress=bool(router)) as bar:
        anchors = build_anchors(route, near, buffer_m, router=router, detour_factor=detour,
                                progress=(lambda f, t: bar.progress(f, t)) if bar else None)
    # only keep complete answers, so a temporary failure is retried next time
    if anchors.empty or not anchors.access_method.str.startswith("straight line (").any():
        cache_put(key, anchors)
    return anchors


def get_legs(mode, api_key, start, end):
    """Walking geometry for the two access legs of the selected option."""
    if mode == "straight":
        return None, None
    sid = service_id(mode, api_key)
    router = None
    out = []
    for a, b in (((start.lon, start.lat), (start.join_lon, start.join_lat)),
                 ((end.join_lon, end.join_lat), (end.lon, end.lat))):
        k = ("leg", sid, round(a[0], 6), round(a[1], 6), round(b[0], 6), round(b[1], 6))
        leg = cache_get(k)
        if leg is None:
            router = router or make_router(mode, api_key)
            try:
                with busy("Drawing the walks to and from the stations…"):
                    leg = router.route(a, b)[0]
                cache_put(k, leg)
            except Exception:
                failed_legs = True
        out.append(leg)
    if "failed_legs" in locals():
        st.caption("⚠️ The routing service did not answer, so the access legs "
                   "are drawn as straight lines. Try again later.")
    return tuple(out)


def fmt_h(h):
    return f"{int(h)}:{int(round((h % 1) * 60)):02d}"


def pick_page(route, route_id, anchors, mode, api_key, basemap, pace, climb, relief_thr):
    """Pick-my-own-stations mode: tick two stations (or one for a round loop)."""
    # one number per station, in order along the route; a station the route
    # passes more than once keeps its number and gets one row per pass
    first = anchors.groupby(["name", "lon", "lat"], sort=False).chainage_m.min()
    order = first.sort_values().index
    numbers = {k: n + 1 for n, k in enumerate(order)}
    no = [numbers[(r["name"], r.lon, r.lat)] for _, r in anchors.iterrows()]

    st.markdown(f"**{len(numbers)} stations** near your route"
                + (f" ({len(anchors)} passes along the route)"
                   if len(anchors) > len(numbers) else ""))

    loop_ok = is_loop(route)
    c = st.columns(2)
    round_loop = c[0].toggle(
        "Round loop: start and finish at the same station", disabled=not loop_ok,
        help="Run the whole loop from one station back to it. Tick one station."
             if loop_ok else
             f"Only for routes that end where they start. This one ends "
             f"{loop_gap_m(route) / 1000:.1f} km from its start.")
    reverse = c[1].toggle("Run in the opposite direction",
                          help="By default you run in the direction of the GPX.")
    need = 1 if round_loop else 2

    table = pd.DataFrame({
        "#": no,
        "Station": anchors.name,
        "km along route": (anchors.chainage_m / 1000).round(1),
        "Walk to trail km": (anchors.access_m / 1000).round(2),
    })
    left, right = st.columns([5, 6], gap="medium")
    with left:
        st.caption("Tick **one station** for a round loop." if round_loop else
                   "Tick **two stations**: the run goes between them.")
        event = st.dataframe(table, hide_index=True, on_select="rerun",
                             selection_mode="multi-row",
                             height=min(520, 35 * (len(table) + 1) + 3),
                             key=f"pick_{route_id}_{len(anchors)}_{need}")
        rows = list(event.selection.rows)

    picked_keys = {(anchors.loc[r, "name"], anchors.loc[r, "lon"], anchors.loc[r, "lat"])
                   for r in rows}
    if len(rows) != need:
        with right:
            if len(rows) > need:
                st.warning(f"Tick only {need} station{'s' if need > 1 else ''}. "
                           "Untick the extra ones.")
            st_folium(make_map(route, anchors, basemap=basemap, numbers=numbers,
                               picked=picked_keys),
                      height=480, use_container_width=True, returned_objects=[],
                      key=f"pickmap_{len(rows)}")
        return

    # build the section as its own route
    if round_loop:
        s = e = anchors.loc[rows[0]]
        sec = sub_route(route, s.chainage_m, None, reverse, relief_thr)
    else:
        a, b = sorted((anchors.loc[r] for r in rows), key=lambda r: r.chainage_m)
        if a.chainage_m == b.chainage_m:
            with right:
                st.warning("These two rows join the route at the same point. "
                           "Pick two different places.")
            return
        s, e = (b, a) if reverse else (a, b)
        sec = sub_route(route, a.chainage_m, b.chainage_m, reverse, relief_thr)

    run_km = sec.length_m / 1000
    access_km = (s.access_m + e.access_m) / 1000
    total_km = run_km + access_km
    up = float(sec.cum_up[-1]) if sec.cum_up is not None else float("nan")
    dn = float(sec.cum_down[-1]) if sec.cum_down is not None else float("nan")
    hours = float(estimate_time_h(total_km, up, pace, climb))
    seg = {"start_station": s["name"], "end_station": e["name"],
           "run_km": round(run_km, 2), "access_km": round(access_km, 2),
           "total_km": round(total_km, 2),
           "ascent_m": None if up != up else int(round(up)),
           "descent_m": None if dn != dn else int(round(dn))}

    with left:
        m = st.columns(3)
        m[0].metric("Total", f"{total_km:.1f} km")
        m[1].metric("On the route", f"{run_km:.1f} km")
        m[2].metric("Walks to/from stations", f"{access_km:.1f} km")
        m = st.columns(3)
        if seg["ascent_m"] is not None:
            m[0].metric("Ascent", f"{seg['ascent_m']:,} m")
            m[1].metric("Descent", f"{seg['descent_m']:,} m")
        m[2].metric("Estimated time", fmt_h(hours))

    with right:
        legs = get_legs(mode, api_key, s, e)
        st_folium(make_map(route, anchors, legs=legs, basemap=basemap, numbers=numbers,
                           picked=picked_keys, section=(sec.lon, sec.lat, s, e)),
                  height=440, use_container_width=True, returned_objects=[],
                  key=f"pickmap_sel_{'_'.join(map(str, rows))}_{reverse}_{round_loop}")
        start = {**s.to_dict(), "chainage_m": 0.0}
        end = {**e.to_dict(), "chainage_m": sec.length_m}
        gpx = section_gpx(sec, seg, start, end, *legs)
        label = (f"{s['name']} round loop" if round_loop
                 else f"{s['name']} → {e['name']}")
        st.download_button(f"⬇️ Download GPX: {label}", gpx,
                           file_name=safe_filename(seg), mime="application/gpx+xml",
                           type="primary", on_click="ignore", width="stretch")
        if mode == "straight":
            st.caption("The walks to and from the stations are straight lines. For real walking "
                   "routes, choose *Walking route on roads and paths* in the settings.")

    fig = elevation_profile(sec)
    if fig is not None:
        st.plotly_chart(fig, width="stretch")


# ---------------------------------------------------------------------------
# texts, style
# ---------------------------------------------------------------------------
MANUAL = Path(__file__).parent / "docs" / "advanced.md"
LEAD = (
    "Have a route you want to run? A long-distance path, a race course, an FKT "
    "or your own planned adventure? **Upload your own GPX** and Train2Trail "
    "finds the **train stations near it**, so you can run part of it from one "
    "station to another, with <u>no car needed.</u>")
STEPS = (
    "1. **Upload your GPX route.**\n"
    "2. **Choose how to pick the stations:** let the app find sections of the "
    "distance you want to run, or choose the stations yourself.\n"
    "3. **Download the section as GPX**, station → trail → station, ready for "
    "your watch.")
INTRO = (
    "It was first built for race and FKT recces: run a section of a trail, "
    "getting on and off the train as close to the path as possible.")
CREDITS = (
    "Stations currently available: Great Britain and Italy.\n\n"
    "Created by G. Pastore ([guidopastore93@gmail.com]"
    "(mailto:guidopastore93@gmail.com)) with Claude AI. "
    "Please report any bugs to the developer.")
PHOTO_CREDIT = ("Background photos: [Il chiodo e il Martello]"
                "(https://www.instagram.com/ilchiodoeilmartello/)")
HOME_URL = "https://geopastore.github.io/"

# Background photo per page, served from static/ (enableStaticServing).
BACKGROUNDS = {"welcome": "bg_start.jpg", "choose": "bg_start.jpg",
               "auto": "bg_auto.jpg", "pick": "bg_pick.jpg"}


def apply_style(page):
    """Frosted alpine: faded photo behind the page, frosted white panels on top."""
    bg = BACKGROUNDS.get(page, "bg_start.jpg")
    # no sidebar on the first two pages: everything is in the middle
    no_side = ("""[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
[data-testid="stExpandSidebarButton"] { display: none !important; }"""
               if page in ("welcome", "choose") else "")
    st.markdown(f"""<style>
{no_side}
.stApp {{
  background: linear-gradient(rgba(246,248,250,.30), rgba(246,248,250,.30)),
              url("app/static/{bg}") center / cover fixed;
}}
[data-testid="stHeader"] {{ background: transparent; }}
/* the button that reopens the sidebar: easy to spot, mainly on phones */
[class*="st-key-busy_"] {{
  background: #fff4ea; border: 2px solid #fe7600; border-radius: 14px;
  padding: 1rem 1.2rem; box-shadow: 0 6px 20px rgba(254,118,0,.18);
}}
.t2t-busy {{ display: flex; align-items: center; gap: .9rem;
  font-size: 1.1rem; font-weight: 600; color: #0b2545; }}
.t2t-wheel {{ flex: 0 0 auto; width: 2.2rem; height: 2.2rem; border-radius: 50%;
  border: 4px solid rgba(254,118,0,.25); border-top-color: #fe7600;
  animation: t2t-spin .8s linear infinite; }}
@keyframes t2t-spin {{ to {{ transform: rotate(360deg); }} }}
[class*="st-key-busy_"] [data-testid="stProgress"] > div > div > div > div {{ background-color: #fe7600; }}
[data-testid="stExpandSidebarButton"] {{
  background: #fe7600; color: #fff !important; border-radius: 10px;
  box-shadow: 0 2px 8px rgba(11,37,69,.25);
}}
[data-testid="stExpandSidebarButton"] svg {{ color: #fff; fill: #fff; }}
[data-testid="stMainBlockContainer"] {{
  background: rgba(255,255,255,.88);
  backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px);
  border-radius: 18px; margin-top: 3.2rem; max-width: 1240px; margin-bottom: 2rem;
  padding: 2rem 2.4rem 2.2rem;
  box-shadow: 0 6px 30px rgba(11,37,69,.12);
}}
[data-testid="stSidebar"] > div:first-child {{
  background: linear-gradient(rgba(255,255,255,.86), rgba(255,255,255,.86)),
              url("app/static/bg_sidebar.jpg") center / cover;
}}
h1, h2, h3, h4 {{ color: #0b2545; letter-spacing: -.01em; }}
[data-testid="stForm"], [data-testid="stExpander"] details {{
  background: rgba(255,255,255,.72); border-radius: 12px;
}}
[data-testid="stMetric"] {{
  background: rgba(11,37,69,.045); border-radius: 12px; padding: .6rem .8rem;
}}
/* the two mode cards: same height, button at the bottom */
[data-testid="stColumn"]:has(.st-key-mode_auto) > div,
[data-testid="stColumn"]:has(.st-key-mode_pick) > div {{ height: 100%; }}
[data-testid="stLayoutWrapper"]:has(> .st-key-mode_auto),
[data-testid="stLayoutWrapper"]:has(> .st-key-mode_pick) {{ flex: 1 1 auto; }}
.st-key-mode_auto, .st-key-mode_pick {{
  height: 100%; background: rgba(255,255,255,.95); border-radius: 14px;
  border: 1px solid #e6e2da !important; padding: 1.1rem 1.2rem 1.2rem;
  transition: box-shadow .15s, transform .15s;
}}
.st-key-mode_auto:hover, .st-key-mode_pick:hover {{
  box-shadow: 0 6px 18px rgba(11,37,69,.14); transform: translateY(-1px);
}}
.st-key-mode_auto > div:last-child, .st-key-mode_pick > div:last-child {{ margin-top: auto; }}
.t2t-home {{
  display: flex; align-items: center; gap: .55rem; text-decoration: none !important;
  color: #0b2545 !important; font-weight: 600; font-size: .9rem;
  padding: .45rem .8rem; border-radius: 10px; border: 1px solid #d9dde3;
  background: rgba(255,255,255,.9); width: fit-content;
}}
.t2t-home:hover {{ border-color: #fe7600; }}
.t2t-home img {{ width: 22px; height: 22px; image-rendering: pixelated; }}
/* welcome page */
.st-key-logo_box {{ align-items: center; }}
.st-key-logo_box img {{ width: 190px !important; max-width: 100% !important;
  display: block; margin: 0 auto; }}
.st-key-logo_box [data-testid="stFullScreenFrame"] {{
  width: 100%; display: flex; justify-content: center; }}
.t2t-lead {{ font-size: 1.3rem; line-height: 1.55; color: #0b2545; margin: .3rem 0 1rem; }}
.t2t-lead strong {{ color: #c85a00; }}
.t2t-lead u {{ text-decoration-color: #fe7600; text-decoration-thickness: 2px;
  text-underline-offset: 3px; }}
.st-key-upload_box {{
  background: rgba(255,255,255,.97); border: 2px solid #fe7600; border-radius: 16px;
  padding: 1.3rem 1.4rem 1.2rem; box-shadow: 0 8px 26px rgba(254,118,0,.16);
}}
.st-key-upload_box h3 {{ text-align: center; margin-top: 0; }}
/* the big "how much do you want to run" slider */
.st-key-target_box {{
  background: rgba(254,118,0,.07); border-radius: 14px; padding: .9rem 1.1rem .4rem;
}}
.st-key-target_box [data-testid="stWidgetLabel"] p {{
  font-size: 1.3rem !important; font-weight: 700; color: #0b2545;
}}
.st-key-target_box [data-testid="stSliderThumbValue"] {{ font-size: 1.15rem; font-weight: 700; }}
.st-key-target_box [role="slider"] {{ width: 1.7rem; height: 1.7rem; }}
.st-key-target_box [data-baseweb="slider"] > div > div {{ height: .5rem; }}
/* phones: lighter rendering (blur and fixed backgrounds are heavy on mobile
   browsers and can make them drop the page), bigger start menu */
@media (max-width: 640px) {{
  html, body, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {{
    overflow-x: hidden; max-width: 100vw;
  }}
  .stApp {{ background-attachment: scroll; }}
  [data-testid="stMainBlockContainer"] {{
    backdrop-filter: none; -webkit-backdrop-filter: none;
    background: rgba(255,255,255,.93); margin: 3rem 0 0; max-width: 100%;
    padding: 1.4rem 1rem 1.6rem; border-radius: 14px 14px 0 0; box-shadow: none;
  }}
  .st-key-mode_auto, .st-key-mode_pick {{ padding: 1.3rem 1.2rem 1.4rem; }}
  .st-key-mode_auto h3, .st-key-mode_pick h3 {{ font-size: 1.5rem; }}
  .st-key-mode_auto p, .st-key-mode_pick p {{ font-size: 1.05rem; }}
  .st-key-mode_auto button, .st-key-mode_pick button {{
    min-height: 3.4rem; font-size: 1.15rem;
  }}
  .st-key-mode_auto button p, .st-key-mode_pick button p {{ font-size: 1.15rem; }}
  .st-key-mode_auto:hover, .st-key-mode_pick:hover {{ transform: none; }}
  .t2t-lead {{ font-size: 1.15rem; }}
  .st-key-logo_box img {{ width: 130px !important; }}
  h1 {{ font-size: 1.9rem !important; }}
  .st-key-upload_box {{ padding: 1.1rem 1rem 1rem; }}
}}
</style>""", unsafe_allow_html=True)


def home_link():
    st.markdown(f'<a class="t2t-home" href="{HOME_URL}" target="_blank">'
                '<img src="app/static/geopastore.png" alt="">'
                'geopastore.github.io</a>', unsafe_allow_html=True)


def sidebar_footer():
    st.divider()
    home_link()
    st.caption(PHOTO_CREDIT)


def read_upload():
    """Parse the uploaded GPX (local work only, no web request)."""
    upload = picker.current()
    if upload is None:
        return None, None, None
    data = upload.getvalue()
    if not upload.name.lower().endswith((".gpx", ".xml")):
        return None, None, f"“{upload.name}” is not a GPX file. Choose a file ending in .gpx."
    try:
        return (get_route(data, upload.name, st.session_state.get("relief_thr", 5.0)),
                hashlib.sha1(data).hexdigest(), None)
    except Exception as e:
        return None, None, f"Could not read this file: {e}"


def go_to(mode=None, new_file=False):
    st.session_state["app_mode"] = mode
    st.session_state.pop("run", None)
    if new_file:
        picker.clear()
    st.rerun()


def route_metrics(route):
    c = st.columns(3)
    c[0].metric("Route length", f"{route.length_m / 1000:.1f} km")
    if route.cum_up is not None:
        c[1].metric("Total ascent", f"{route.cum_up[-1]:,.0f} m")
    c[2].metric("Points", f"{len(route.lon):,}")


route, route_id, read_error = read_upload()
app_mode = st.session_state.get("app_mode") if route is not None else None
page = "welcome" if route is None else (app_mode or "choose")
apply_style(page)

# ---------------------------------------------------------------------------
# page 1: what the app does, and the GPX upload in the middle
# ---------------------------------------------------------------------------
if page == "welcome":
    if LOGO.exists():
        with st.container(key="logo_box"):
            # width="stretch", not a pixel width: a pixel width makes Streamlit
            # shrink the file on the server, which blurs it on sharp screens.
            # The size on screen is set in CSS (.st-key-logo_box).
            st.image(str(LOGO_HD if LOGO_HD.exists() else LOGO), width="stretch")
    st.title("Train2Trail: run your route from station to station")
    lead = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", LEAD)
    st.markdown(f'<div class="t2t-lead">{lead}</div>', unsafe_allow_html=True)
    st.markdown(STEPS)
    _, mid, _ = st.columns([1, 3, 1])
    with mid, st.container(key="upload_box"):
        st.markdown("### Upload your GPX route")
        # Custom picker instead of st.file_uploader: on phones the file picker
        # can drop the connection and st.file_uploader then loses the file
        # (streamlit/streamlit#11419). See t2t/gpx_picker.py.
        picker.gpx_picker()
        if read_error:
            st.error(read_error)
        st.caption("A .gpx file: a track or a route. It stays private: it is only "
                   "used to find the stations.")
    st.caption(INTRO)
    st.markdown(CREDITS)
    home_link()
    st.caption(PHOTO_CREDIT)
    st.stop()

# ---------------------------------------------------------------------------
# page 2: route loaded, choose how to pick the stations
# ---------------------------------------------------------------------------
if page == "choose":
    st.success(f"Route loaded: **{route.name}**, {route.length_m / 1000:.1f} km",
               icon="✅")
    st.markdown("### How do you want to choose the stations?")
    a, b = st.columns(2, gap="medium")
    with a, st.container(key="mode_auto"):
        st.markdown(
            "### 🔎 Find sections for me\n"
            "Say how much of your route you want to run. The app lists the "
            "station-to-station sections closest to that distance.")
        if st.button("Find sections for me", type="primary", width="stretch"):
            go_to("auto")
    with b, st.container(key="mode_pick"):
        st.markdown(
            "### 📍 Pick my own stations\n"
            "See every station near your route and choose two of them, or one "
            "for a round loop. The app gives the distance and the GPX.")
        if st.button("Pick my own stations", type="primary", width="stretch"):
            go_to("pick")
    st.markdown(f"#### {route.name}")
    route_metrics(route)
    st_folium(make_map(route, basemap=list(BASEMAPS)[0]), height=380,
              use_container_width=True, returned_objects=[], key="map_choose")
    with st.expander("Use a different GPX file"):
        picker.gpx_picker()
    st.markdown(CREDITS)
    home_link()
    st.caption(PHOTO_CREDIT)
    st.stop()

AUTO = app_mode == "auto"

# ---------------------------------------------------------------------------
# sidebar (extras only)
# ---------------------------------------------------------------------------
with st.sidebar:
    if LOGO.exists():
        st.image(str(LOGO), width="stretch")
    basemap = st.selectbox("Base map", list(BASEMAPS))
    if MANUAL.exists():
        with st.expander("📖 Manual: settings explained"):
            st.markdown(MANUAL.read_text(encoding="utf-8"))
    sidebar_footer()

# ---------------------------------------------------------------------------
# page 3: settings in the main page
# ---------------------------------------------------------------------------
nav = st.columns(2)
if nav[0].button("← " + ("Pick my own stations instead" if AUTO
                         else "Find sections for me instead"), width="stretch"):
    go_to("pick" if AUTO else "auto")
if nav[1].button("⟲ Use another GPX file", width="stretch"):
    go_to(None, new_file=True)

st.header(("🔎 Find sections: " if AUTO else "📍 Pick stations: ") + route.name)
max_km = max(2, math.ceil(route.length_m / 1000))
target_km, include_access, min_gap_km = 30, True, 1.0
with st.form("params"):
    if AUTO:
        with st.container(key="target_box"):
            target_km = st.slider(
                "How much of the route do you want to run? (km)", 1, max_km,
                min(30, max_km), key=f"target_{route_id}",
                help=f"The app lists the station-to-station sections within ± "
                     f"{WINDOW_KM} km of this distance, closest first. The slider "
                     "stops at the length of your route.")
    buffer_km = st.slider("Station search radius (km)", 0.5, 10.0, 3.0, 0.5,
                          help="Look for stations within this straight-line distance "
                               "of your route.")
    with st.expander("More settings"):
        if AUTO:
            include_access = st.checkbox(
                "Include the walk to and from the stations in the distance", True,
                help="On: the distance is station → trail → station, so the walks from "
                     "and back to the stations count towards your target. Off: only "
                     "the kilometres on the route count.")
        mode_label = st.radio("Station ↔ trail access", list(ACCESS_MODES),
                              help="Walking route: the real walk on roads and paths "
                                   "(the app picks the routing service). Straight line: "
                                   "instant, an estimate.")
        mode = ACCESS_MODES[mode_label]
        # The app picks the routing service itself: OpenRouteService when a
        # key is in the Streamlit secrets, else the public Valhalla server.
        api_key = secret_ors_key()
        if AUTO:
            min_gap_km = st.number_input(
                "Ignore pairs closer than (km)", 0.0, 50.0, 1.0,
                help="Skip station pairs less than this far apart along the route.")
        pace = st.number_input("Flat pace (min/km)", 3.0, 20.0, 7.0, 0.5,
                               help="Your running pace on flat ground.")
        climb = st.number_input("Extra minutes per 100 m climb", 0.0, 30.0, 6.0, 0.5,
                                help="Time added for every 100 m of ascent.")
        detour = st.number_input("Straight-line detour factor", 1.0, 3.0, 1.3, 0.1,
                                 help="Straight-line access only: the straight "
                                      "distance is multiplied by this.")
        relief_thr = st.number_input(
            "Elevation noise threshold (m)", 0.0, 30.0, 5.0, 1.0, key="relief_thr",
            help="Ups and downs smaller than this are treated as GPS noise.")
    submitted = st.form_submit_button("🔎 Find sections" if AUTO else "📍 List stations",
                                      type="primary", width="stretch", key="go")

# The search (and every web request it makes) starts only when the button is
# pressed, and only for the route and mode that were loaded when it was pressed.
if submitted and route_id:
    st.session_state["run"] = (app_mode, route_id)


run = st.session_state.get("run") == (app_mode, route_id)
if run:
    route = add_elevation(route, route_id, relief_thr, mode, api_key)

st.caption(f"Your route: **{route.length_m / 1000:.1f} km**"
           + (f", **{route.cum_up[-1]:,.0f} m** of ascent" if route.cum_up is not None
              else "") + f", {len(route.lon):,} points.")
for w in route.warnings:
    if not run and w.startswith("The GPX has no elevation data"):
        w = "The GPX has no elevation data. It is looked up when you press the button."
    st.caption(f"⚠️ {w}")

if not run:
    st_folium(make_map(route, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.info("Set the distances above and press **"
            + ("Find sections" if AUTO else "List stations") + "**.")
    st.stop()

anchors = get_anchors(route, route_id, buffer_km * 1000, mode, api_key, detour)
if anchors.empty or (AUTO and len(anchors) < 2):
    st.warning(("No stations" if anchors.empty else "Fewer than two station approaches")
               + f" within {buffer_km} km of the route. Try a larger station "
               "search radius.")
    st_folium(make_map(route, anchors, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.stop()

failed = anchors.access_method.str.startswith("straight line (")
used = sorted({m[len("walking route ("):-1] for m in anchors.access_method
               if m.startswith("walking route (")})
if used:
    st.caption("🥾 Station access measured along roads and paths with "
               + " and ".join(used) + ".")
if failed.any():
    st.caption(f"⚠️ {failed.sum()} station(s) use straight-line access (× detour "
               "factor) because the routing service did not answer. Try again later.")

if not AUTO:
    pick_page(route, route_id, anchors, mode, api_key, basemap, pace, climb, relief_thr)
    st.stop()

segs = build_segments(anchors, route, target_km, WINDOW_KM, include_access,
                      min_gap_km, pace, climb)

st.markdown(f"**{anchors.name.nunique()} stations** within {buffer_km:g} km of the "
            f"route · **{len(segs)} sections** within {target_km} ± {WINDOW_KM} km, "
            "closest first")

if segs.empty:
    st.warning(f"No sections between two different stations within {target_km} ± "
               f"{WINDOW_KM} km. Try another distance or a larger station search "
               "radius.")
    st_folium(make_map(route, anchors, basemap=basemap), height=480,
              use_container_width=True, returned_objects=[])
    st.stop()

MAX_ROWS = 50
table = pd.DataFrame({
    "From": segs.start_station,
    "To": segs.end_station,
    "Total km": segs.total_km,
    "On route km": segs.run_km,
    "Access km": segs.access_km,
    "Ascent m": segs.ascent_m.astype("Int64"),
    "Descent m": segs.descent_m.astype("Int64"),
    "Time": segs.est_time_h.map(fmt_h),
}).head(MAX_ROWS)

left, right = st.columns([6, 5], gap="medium")
with left:
    st.caption("Tick an option to show it on the map and download it."
               + (f" Showing the {MAX_ROWS} closest." if len(segs) > MAX_ROWS else ""))
    event = st.dataframe(table, hide_index=True, on_select="rerun",
                         selection_mode="single-row",
                         height=min(520, 35 * (len(table) + 1) + 3),
                         key=f"table_{route_id}_{len(segs)}")
    rows = event.selection.rows

with right:
    if rows:
        seg = segs.iloc[rows[0]]
        s, e = anchors.loc[seg.start_anchor], anchors.loc[seg.end_anchor]
        legs = get_legs(mode, api_key, s, e)
        st_folium(make_map(route, anchors, seg, legs, basemap=basemap), height=440,
                  use_container_width=True, returned_objects=[],
                  key=f"map_{rows[0]}")
        gpx = section_gpx(route, seg.to_dict(), s.to_dict(), e.to_dict(), *legs)
        st.download_button(f"⬇️ Download GPX: {seg.start_station} → {seg.end_station}",
                           gpx, file_name=safe_filename(seg.to_dict()),
                           mime="application/gpx+xml", type="primary",
                           on_click="ignore", width="stretch")
        if mode == "straight":
            st.caption("The walks to and from the stations are straight lines. For real "
                       "walking routes, choose *Walking route on roads and paths* in the "
                       "settings.")
    else:
        st_folium(make_map(route, anchors, basemap=basemap), height=440,
                  use_container_width=True, returned_objects=[], key="map_overview")

fig = elevation_profile(route,
                        *(anchors.loc[[seg.start_anchor, seg.end_anchor], "chainage_m"]
                          if rows else (None, None)))
if fig is not None:
    st.plotly_chart(fig, width="stretch")

st.caption(
    "Stations: [uk-railway-stations](https://github.com/davwheat/uk-railway-stations) and "
    "[Trainline EU stations](https://github.com/trainline-eu/stations), ODbL. "
    "Maps and routing: © OpenStreetMap contributors. Times are rough estimates. "
    "Check the timetable and that the station is open before you travel.")
