<p align="center"><img src="assets/logo.png" alt="Train2Trail" width="320"></p>

# Train2Trail 🚆🏃

Upload a GPX route and find **station-to-station sections** of the length you
want to run. Get there by train, run the trail, and take the train home. Each
option downloads as one GPX file: **station → trail → station**.

Covers **Great Britain** and **Italy**.

Upload your own GPX on the start page, then choose one of two ways:

* **Find sections for me**: say how much of the route you want to run and get
  the station-to-station sections within ± 10 km of it, closest first (start and finish
  always two different stations, each pair listed once).
* **Pick my own stations**: list the stations near the route and tick two of
  them, or one for a **round loop** on a closed route. You get the distance,
  ascent, a time estimate and the GPX, in either direction.

The app sends no requests to the routing services until you press the
button (**Find sections** or **List stations**). The settings are explained
in [docs/advanced.md](docs/advanced.md), which is also shown in the app's
sidebar.

## How it works

1. **Station search radius**: stations within a straight-line distance of the
   route are kept.
2. **Access**: each station is joined to the route either
   * by a straight line × detour factor (instant), or
   * by a real **walking route** on roads and paths (OpenStreetMap):
     OpenRouteService `foot-hiking` when a key is set, automatically falling
     back to the public Valhalla server (no key, no sign-up) if ORS fails or
     its daily quota runs out. There is one batched request per few stations,
     not one per pair. Results are shared between visitors for 24 h, so
     the same route and radius is only computed once a day.
   If the route passes the same station twice (loops, out-and-back), each pass
   is a separate option.
   GPX files without elevation get it from the same services (one request).
3. **Sections**: every pair of two different stations whose total distance
   (on the route + access) is within target ± 10 km, sorted by how close it is. When the route
   passes a station twice, the pass closest to the target is kept. Ascent uses
   a noise threshold. Time is a Naismith-style estimate.
4. Tick an option in the table to see it on the map and download its GPX.
   In *Pick my own stations*, step 3 is skipped: the section between the
   stations you tick is cut out of the route (reversed or wrapped around a
   loop if needed) and measured directly.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Tests: `pip install pytest && pytest -q tests`

## Deploy (free) on Streamlit Community Cloud

1. Push this repo to GitHub (public).
2. Go to https://share.streamlit.io, sign in with GitHub, click **Create app**,
   then pick the repo, branch `main` and file `app.py`.
3. Optional: in the app's **Settings → Secrets**, add
   `ORS_API_KEY = "..."` (free key from https://account.heigit.org/signup).
   Without it, the app uses Valhalla. Users don't choose the service.
   **Never commit the key to GitHub.**

## Project layout

```
app.py                    Streamlit UI
t2t/route.py              GPX (tracks or routes) -> local projection, chainage, ascent
t2t/stations.py           station list, search-radius filter
t2t/snap.py               passes of the route near each station, access distances
t2t/routing.py            OpenRouteService / Valhalla walking routes
t2t/segments.py           station-pair enumeration and scoring
t2t/pick.py               hand-picked sections: reverse direction, round loops
docs/advanced.md          settings manual (shown in the app)
t2t/export.py             GPX writer
t2t/plot.py               folium map (OpenTopoMap etc.) and elevation profile
scripts/build_stations.py rebuilds data/stations.csv
legacy/Train2Trail.R      original R prototype
```

## Data and attribution

* GB stations: [davwheat/uk-railway-stations](https://github.com/davwheat/uk-railway-stations), ODbL 1.0
* IT stations: [trainline-eu/stations](https://github.com/trainline-eu/stations), ODbL 1.0
  (rows with an Italian UIC code; a few closed stations may still be listed)
* Base maps: © OpenStreetMap contributors; OpenTopoMap (CC-BY-SA); CyclOSM; Esri
* Routing: OpenRouteService (HeiGIT), Valhalla (FOSSGIS public server)

OpenTopoMap and the Valhalla server are run by volunteers, so please use them
fairly. OpenTopoMap tiles only go up to zoom 17; the map scales those tiles up
beyond that instead of showing blank tiles.
