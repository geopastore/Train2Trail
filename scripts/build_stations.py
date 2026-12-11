"""Build data/stations.csv from open station datasets.

Run once (and again whenever you want fresher data):

    python scripts/build_stations.py

Sources (both ODbL 1.0, attribution required; see README):
  * GB: davwheat/uk-railway-stations  (~2,600 National Rail stations, CRS codes)
  * IT: trainline-eu/stations         (rows with an Italian UIC code, 83xxxxx)

Adding a country: append a loader below that returns the columns
name, code, country, lat, lon.
"""

from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent.parent / "data" / "stations.csv"

GB_URL = "https://raw.githubusercontent.com/davwheat/uk-railway-stations/main/stations.csv"
TL_URL = "https://raw.githubusercontent.com/trainline-eu/stations/master/stations.csv"


def gb() -> pd.DataFrame:
    d = pd.read_csv(GB_URL)
    return pd.DataFrame({"name": d.stationName, "code": d.crsCode,
                         "country": "GB", "lat": d.lat, "lon": d.long})


def it() -> pd.DataFrame:
    d = pd.read_csv(TL_URL, sep=";", low_memory=False,
                    usecols=["name", "uic", "latitude", "longitude", "country", "is_city"])
    d = d[(d.country == "IT") & d.uic.notna() & (d.is_city == "f") & d.latitude.notna()]
    uic = d.uic.astype("int64").astype(str)
    d = d[uic.str.startswith("83")]          # Italian rail stations only
    return pd.DataFrame({"name": d.name, "code": d.uic.astype("int64").astype(str),
                         "country": "IT", "lat": d.latitude, "lon": d.longitude})


if __name__ == "__main__":
    df = pd.concat([gb(), it()], ignore_index=True)
    df = df.dropna(subset=["lat", "lon"]).round({"lat": 6, "lon": 6})
    OUT.parent.mkdir(exist_ok=True)
    df.to_csv(OUT, index=False)
    print(df.country.value_counts().to_string())
    print(f"Wrote {len(df)} stations to {OUT}")
