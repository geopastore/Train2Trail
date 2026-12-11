"""Map (folium / Leaflet) and elevation profile (plotly)."""

from __future__ import annotations

import folium
import numpy as np
import plotly.graph_objects as go
import shapely

from .route import Route

# OpenTopoMap only renders tiles up to zoom 17. max_native_zoom=17 makes
# Leaflet upscale z17 tiles beyond that instead of requesting tiles that do
# not exist (the blank map you get otherwise). No API key is needed, but the
# server is volunteer-run: fair use only, attribution required.
BASEMAPS = {
    "OpenTopoMap": dict(
        tiles="https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
        attr='Map data: &copy; <a href="https://www.openstreetmap.org/copyright">'
             'OpenStreetMap</a> contributors, SRTM | Map style: &copy; '
             '<a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)',
        max_native_zoom=17, max_zoom=19, subdomains="abc"),
    "CyclOSM (paths)": dict(
        tiles="https://{s}.tile-cyclosm.openstreetmap.fr/cyclosm/{z}/{x}/{y}.png",
        attr='<a href="https://www.cyclosm.org">CyclOSM</a> | Map data: &copy; '
             '<a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        max_native_zoom=20, max_zoom=20, subdomains="abc"),
    "OpenStreetMap": dict(
        tiles="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        attr='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        max_native_zoom=19, max_zoom=19),
    "Esri World Topo": dict(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri", max_native_zoom=19, max_zoom=19),
}

RED, GREY, BLUE, BLACK = "#d7301f", "#555555", "#2b6cb0", "#111111"


def _simplified_latlon(route: Route, lon, lat, tol_m=8.0):
    """Thin a line for display (Douglas-Peucker in metres)."""
    if len(lon) < 500:
        return list(zip(lat, lon))
    x, y = route.to_xy.transform(lon, lat)
    ls = shapely.simplify(shapely.linestrings(np.column_stack([x, y])), tol_m)
    sx, sy = shapely.get_coordinates(ls).T
    slo, sla = route.to_ll.transform(sx, sy)
    return list(zip(sla, slo))


def make_map(route: Route, anchors=None, seg=None, legs=None,
             basemap: str = "OpenTopoMap") -> folium.Map:
    m = folium.Map(tiles=None, control_scale=True)
    for name, kw in BASEMAPS.items():
        folium.TileLayer(name=name, show=(name == basemap), overlay=False,
                         control=True, **kw).add_to(m)

    full = _simplified_latlon(route, route.lon, route.lat)
    folium.PolyLine(full, color=GREY if seg is not None else RED,
                    weight=3, opacity=0.7, tooltip=route.name).add_to(m)

    if anchors is not None and len(anchors):
        fg = folium.FeatureGroup(name="Stations in buffer zone")
        for _, a in anchors.drop_duplicates(["name", "lon", "lat"]).iterrows():
            folium.CircleMarker(
                (a.lat, a.lon), radius=5, color=BLUE, fill=True, fill_opacity=0.9,
                tooltip=f"{a['name']} ({a['code']}) – access {a.access_m / 1000:.1f} km"
            ).add_to(fg)
        fg.add_to(m)

    bounds = [[route.lat.min(), route.lon.min()], [route.lat.max(), route.lon.max()]]
    if seg is not None:
        s, e = anchors.loc[seg["start_anchor"]], anchors.loc[seg["end_anchor"]]
        lon, lat, _, _ = route.slice(s.chainage_m, e.chainage_m)
        sec = _simplified_latlon(route, lon, lat)
        folium.PolyLine(sec, color=RED, weight=5, opacity=0.9,
                        tooltip=f"{seg['run_km']} km on the route").add_to(m)
        leg_in, leg_out = legs or (None, None)
        for st, leg in ((s, leg_in), (e, leg_out)):
            pts = leg or [(st.lon, st.lat), (st.join_lon, st.join_lat)]
            folium.PolyLine([(la, lo) for lo, la in pts], color=BLACK, weight=3,
                            dash_array="6 6", tooltip="Access leg").add_to(m)
        for st, label in ((s, "Start"), (e, "Finish")):
            folium.Marker((st.lat, st.lon),
                          tooltip=f"{label}: {st['name']} ({st['code']})",
                          icon=folium.Icon(color="green" if label == "Start" else "red",
                                           icon="train", prefix="fa")).add_to(m)
        allla = [p[0] for p in sec] + [s.lat, e.lat]
        alllo = [p[1] for p in sec] + [s.lon, e.lon]
        bounds = [[min(allla), min(alllo)], [max(allla), max(alllo)]]

    folium.LayerControl(collapsed=True).add_to(m)
    m.fit_bounds(bounds, padding=(20, 20))
    return m


def elevation_profile(route: Route, c0: float | None = None, c1: float | None = None):
    if route.ele is None:
        return None
    step = max(1, len(route.chainage) // 3000)
    km, ele = route.chainage[::step] / 1000, route.ele[::step]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=km, y=ele, mode="lines", name="Route",
                             line=dict(color="#9a9a9a", width=1.5),
                             hovertemplate="%{x:.1f} km, %{y:.0f} m<extra></extra>"))
    if c0 is not None:
        _, _, e, ch = route.slice(c0, c1)
        st = max(1, len(ch) // 3000)
        fig.add_trace(go.Scatter(x=ch[::st] / 1000, y=e[::st], mode="lines",
                                 name="Selected section", fill="tozeroy",
                                 line=dict(color=RED, width=2.5),
                                 fillcolor="rgba(215,48,31,0.15)",
                                 hovertemplate="%{x:.1f} km, %{y:.0f} m<extra></extra>"))
    lo, hi = np.nanmin(route.ele), np.nanmax(route.ele)
    pad = max(20, 0.08 * (hi - lo))
    fig.update_layout(height=230, margin=dict(l=10, r=10, t=10, b=10),
                      xaxis_title="Distance along route (km)", yaxis_title="Elevation (m)",
                      yaxis_range=[lo - pad, hi + pad], showlegend=False,
                      plot_bgcolor="white")
    fig.update_xaxes(showgrid=True, gridcolor="#eee")
    fig.update_yaxes(showgrid=True, gridcolor="#eee")
    return fig
