#!/usr/bin/env python3
"""Offline test for build.py: replaces network calls with generated responses.

Usage: python pipeline/test_build.py OUTPUT_DIR
Writes a complete data folder into OUTPUT_DIR/data so the page can be tested
without network access. Never writes into docs/data.
"""
import json
import math
import random
import sys
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/kahawa-test")
build.DATA = OUT / "data"
build.LOC_DIR = build.DATA / "loc"
build.ARCHIVE = build.DATA / "archive" / "forecasts.json"
build.SCORES = build.DATA / "scores.json"

TODAY = build.now_eat().date()


def q(url):
    return urllib.parse.parse_qs(urllib.parse.urlparse(url).query)


def fake_geo(url):
    name = q(url)["name"][0]
    seed = next(p for p in json.loads((build.PIPE / "locations_seed.json").read_text())["places"]
                if p["name"] == name)
    rnd = random.Random(name)
    if name == "Tala":   # simulate a place found only outside its county
        return json.dumps({"results": [{"id": 1, "name": name, "latitude": 1.0, "longitude": 35.0,
                                        "elevation": 900, "admin1": "Narok", "feature_code": "PPL"}]})
    return json.dumps({"results": [{"id": rnd.randint(1, 10**6), "name": name,
                                    "latitude": -0.5 + rnd.uniform(-0.6, 0.6),
                                    "longitude": 37.0 + rnd.uniform(-2.5, 1.0),
                                    "elevation": rnd.randint(1300, 2000),
                                    "admin1": seed["county"] + " County", "feature_code": "PPL",
                                    "population": rnd.randint(1000, 90000)}]})


def series(lat, start, ndays):
    rnd = random.Random(round(lat, 3))
    days, hours = [], []
    for k in range(ndays):
        d = start + timedelta(days=k)
        wet = k >= 12 and rnd.random() < 0.7          # dry spell, then rains begin
        cold = rnd.random() < 0.25
        tmax = 24 + rnd.uniform(-3, 3) - (4 if wet else 0)
        tmin = (7 if cold else 12) + rnd.uniform(-1.5, 1.5)
        dh = []
        for h in range(24):
            t = tmin + (tmax - tmin) * max(0, math.sin(math.pi * (h - 6) / 14)) if 6 <= h <= 20 else tmin + 1
            rain_h = wet and 13 <= h <= 18 and rnd.random() < 0.7
            mm = round(rnd.uniform(0.5, 6), 1) if rain_h else 0.0
            p = rnd.randint(55, 90) if rain_h else rnd.randint(0, 25)
            dh.append({"time": f"{d}T{h:02d}:00", "t": round(t, 1), "rh": 85 if rain_h else rnd.randint(45, 72),
                       "mm": mm, "p": p, "w": round(rnd.uniform(3, 18), 1), "code": 61 if rain_h else 2})
        hours += dh
        days.append({"time": str(d), "tmax": round(tmax, 1), "tmin": round(tmin, 1),
                     "mm": round(sum(x["mm"] for x in dh), 1), "p": max(x["p"] for x in dh),
                     "w": max(x["w"] for x in dh), "code": 61 if wet else 2})
    return days, hours


def fake_forecast(url):
    qs = q(url)
    lats = [float(x) for x in qs["latitude"][0].split(",")]
    start = TODAY - timedelta(days=int(qs["past_days"][0]))
    n = int(qs["past_days"][0]) + int(qs["forecast_days"][0])
    out = []
    for lat in lats:
        days, hours = series(lat, start, n)
        out.append({"latitude": lat, "elevation": 1650,
                    "hourly": {"time": [x["time"] for x in hours],
                               "temperature_2m": [x["t"] for x in hours],
                               "relative_humidity_2m": [x["rh"] for x in hours],
                               "precipitation": [x["mm"] for x in hours],
                               "precipitation_probability": [x["p"] for x in hours],
                               "wind_speed_10m": [x["w"] for x in hours],
                               "weather_code": [x["code"] for x in hours]},
                    "daily": {"time": [x["time"] for x in days],
                              "weather_code": [x["code"] for x in days],
                              "temperature_2m_max": [x["tmax"] for x in days],
                              "temperature_2m_min": [x["tmin"] for x in days],
                              "precipitation_sum": [x["mm"] for x in days],
                              "precipitation_probability_max": [x["p"] for x in days],
                              "wind_speed_10m_max": [x["w"] for x in days]}})
    return json.dumps(out if len(out) > 1 else out[0])


def fake_archive(url):
    qs = q(url)
    lats = [float(x) for x in qs["latitude"][0].split(",")]
    a = datetime.fromisoformat(qs["start_date"][0]).date()
    b = datetime.fromisoformat(qs["end_date"][0]).date()
    out = []
    for lat in lats:
        rnd = random.Random(lat)
        ds = [a + timedelta(days=k) for k in range((b - a).days + 1)]
        out.append({"daily": {"time": [str(d) for d in ds],
                              "precipitation_sum": [round(max(0, rnd.gauss(3, 4)), 1) for _ in ds],
                              "temperature_2m_max": [round(rnd.uniform(21, 26), 1) for _ in ds],
                              "temperature_2m_min": [round(rnd.uniform(9, 13), 1) for _ in ds]}})
    return json.dumps(out if len(out) > 1 else out[0])


def fake_rss(_):
    return """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Heavy Rainfall Advisory</title><link>https://meteo.go.ke/api/cap/a1.xml</link></item>
<item><title>Strong Winds Advisory</title><link>https://meteo.go.ke/api/cap/a2.xml</link></item>
</channel></rss>"""


def fake_cap(url):
    active = url.endswith("a1.xml")
    exp = (build.now_eat() + timedelta(days=2 if active else -20)).isoformat(timespec="seconds")
    ev = "Heavy rainfall" if active else "Strong winds"
    return f"""<?xml version="1.0"?><alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
<sent>2026-12-19T15:00:00+03:00</sent><info><event>{ev}</event><urgency>Expected</urgency>
<severity>Moderate</severity><certainty>Likely</certainty><expires>{exp}</expires>
<headline>{ev} advisory</headline><description>Moderate to heavy rainfall exceeding 20 mm within 24 hours is expected over parts of Nyeri, Kirinyaga, Murang'a and Meru.</description>
<area><areaDesc>Highlands East of the Rift Valley (Nyeri, Kirinyaga, Murang'a, Meru)</areaDesc></area></info></alert>"""


def fake_list(_):
    return """<div><a href="/our-products/7-days-forecast/seven-day-forecast-15th-to-21st-december-2026/"><img src="x.jpg"></a>
<a href="/our-products/7-days-forecast/seven-day-forecast-15th-to-21st-december-2026/">Seven-day forecast (15th to 21st December 2026)</a>
<a href="/our-products/7-days-forecast/seven-day-forecast-15th-to-21st-december-2026/">Read More</a>
<a href="/our-products/7-days-forecast/7-day-weather-forecast-8th-to-14th-december-2026/">Seven-day forecast (8th to 14th) December 2026</a></div>"""


def fake_detail(_):
    return '<a href="https://meteo.go.ke/documents/5970/Weekly_Weather_forecast_valid_15th_to_21st_December_2026.pdf">Download</a>'


def fake_get(url, tries=3, timeout=45):
    if url.startswith(build.GEO_URL):
        return fake_geo(url)
    if url.startswith(build.FORECAST_URL):
        return fake_forecast(url)
    if url.startswith(build.ARCHIVE_URL):
        return fake_archive(url)
    if url == build.CAP_RSS:
        return fake_rss(url)
    if "/api/cap/" in url:
        return fake_cap(url)
    if url == build.BULLETIN_LIST:
        return fake_list(url)
    if "/our-products/7-days-forecast/" in url:
        return fake_detail(url)
    raise RuntimeError("unexpected URL " + url)


if __name__ == "__main__":
    build.http_get = fake_get
    # Seed an old archive so scoring has something to score.
    arch = {}
    for back in range(25, 6, -1):
        issue = TODAY - timedelta(days=back)
        arch[str(issue)] = {build.slug(p["name"]): {"valid": str(issue + timedelta(days=1)), "mm": 2.0,
                                                    "prob": 60, "tmax": 24.0, "tmin": 11.0}
                            for p in json.loads((build.PIPE / "locations_seed.json").read_text())["places"]}
    build.write_json(build.ARCHIVE, arch)
    rc = build.main()
    idx = json.loads((build.DATA / "index.json").read_text())
    assert rc == 0, "build failed"
    assert len(idx["locations"]) == 36, len(idx["locations"])       # Tala filtered out
    assert idx["status"]["geocode_skipped"] == ["Tala"]
    assert len(idx["alerts"]["active"]) == 1 and len(idx["alerts"]["recent"]) == 1
    assert idx["bulletin"]["title"].startswith("Seven-day forecast (15th"), idx["bulletin"]
    assert idx["bulletin"]["pdf"].endswith(".pdf")
    loc = json.loads((build.LOC_DIR / "othaya.json").read_text())
    assert len(loc["days"]) == 7 and len(loc["hourly"]) <= 48
    flags = {f["id"] for d in loc["days"] for f in d["flags"]}
    print("flags seen at Othaya:", sorted(flags))
    print("accuracy all:", idx["accuracy_all"])
    assert idx["accuracy_all"]["n"] > 0
    # A second run must be idempotent for the archive and must not double-score.
    n_scores = sum(len(v) for v in json.loads(build.SCORES.read_text()).values())
    build.main()
    assert n_scores == sum(len(v) for v in json.loads(build.SCORES.read_text()).values())
    print("OK")
