**Two ways to choose the stations.** After you upload your GPX, choose one;
the buttons at the top of the page switch to the other way or load another
GPX.
- *Find sections for me*: say how much of the route you want to run. The app
  lists the station-to-station sections within ± 10 km of that distance,
  closest first (up to 50). Start and finish are always two different stations, and each
  pair of stations is listed once.
- *Pick my own stations*: press *List stations*, then tick two stations in the
  table. Stations are numbered in order along the route, and the same numbers
  appear on the map. A station the route passes twice (a loop, or an
  out-and-back) has one row per pass, so check *km along route*.
  - *Round loop*: tick one station and run the whole loop back to it. This is
    only available when the route ends within 1 km of where it starts.
  - *Run in the opposite direction*: by default you run in the direction of
    the GPX. Switch this on to run the other way.

**How much of the route do you want to run?** (Find sections only). Your
target distance. The slider stops at the length of your route.

**Station search radius.** Only stations within this straight-line distance of
the route are considered. A larger radius finds more stations but can add
longer walks.

The other settings are under *More settings*.

**Include the walk to and from the stations** (Find sections only). On: the distance is
station → trail → station, so the walks count towards your target. Off: only
the kilometres on the route count, and the walks come on top.

**Station ↔ trail access.**
- *Walking route on roads and paths*: real walking distance. The app picks the
  routing service by itself.
- *Straight line*: instant, but only an estimate (see detour factor).

If a routing service does not answer, the app falls back to a straight line
and tells you.

- *Ignore pairs closer than* (Find sections only): skips station pairs that are less than this far
  apart along the route, such as two stations at the same spot.
- *Flat pace*: your running pace on flat ground, in min/km.
- *Extra minutes per 100 m climb*: time added for each 100 m of ascent. The
  estimated time is distance × pace + ascent × this value. With the default
  values, 20 km with 500 m of climbing is 20 × 7 + 5 × 6 = 170 min.
- *Straight-line detour factor*: with straight-line access, the straight
  distance is multiplied by this to allow for bends in roads and paths
  (1.3 = 30 % longer).
- *Elevation noise threshold*: GPS elevation jitters. Ups and downs smaller
  than this are ignored, so the ascent is not overstated. Raise it for noisy
  recorded tracks; lower it for clean planned routes.

Times are rough estimates. Check the timetable, and check that the station is
open, before you travel.
