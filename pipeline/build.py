#!/usr/bin/env python3
"""Kahawa Advisory pilot: data job.

Runs on a schedule (GitHub Actions). Fetches location forecasts from Open-Meteo,
official alerts and the latest weekly bulletin from the Kenya Meteorological
Department, applies the fixed rules in rules.json, scores past forecasts against
ERA5 reanalysis, and writes static JSON files under docs/data/ for the web page.

No language model and no manual step sits in this path. Standard library only.
"""
from __future__ import annotations

import json
import re
import sys
import time
import html
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PIPE = ROOT / "pipeline"
DATA = ROOT / "docs" / "data"
LOC_DIR = DATA / "loc"
ARCHIVE = DATA / "archive" / "forecasts.json"
SCORES = DATA / "scores.json"

EAT = timezone(timedelta(hours=3))
UA = "KahawaAdvisoryPilot/1.0 (+https://github.com/xtoffah/kahawa-advisory)"

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
CAP_RSS = "https://meteo.go.ke/api/cap/rss.xml"
BULLETIN_LIST = "https://meteo.go.ke/our-products/7-days-forecast/"
KMD = "https://meteo.go.ke"

PAST_DAYS = 14
FORECAST_DAYS = 7
SCORE_LAG_DAYS = 6          # ERA5 reanalysis is published with a delay of about five days
ARCHIVE_KEEP_DAYS = 60
SCORE_KEEP = 120
CAP_NS = {"cap": "urn:oasis:names:tc:emergency:cap:1.2"}


# --------------------------------------------------------------------------- helpers
def now_eat() -> datetime:
    return datetime.now(EAT)


def http_get(url: str, tries: int = 3, timeout: int = 45) -> str:
    """GET a URL as text, with retries. Replaced by a fake in tests."""
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            time.sleep(4 * (attempt + 1))
    raise RuntimeError(f"GET failed after {tries} tries: {url}: {last}")


def get_json(base: str, params: dict) -> object:
    return json.loads(http_get(base + "?" + urllib.parse.urlencode(params, safe=",")))


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def norm(s: str) -> str:
    s = (s or "").lower().replace("county", "")
    return re.sub(r"[^a-z]", "", s)


def slug(s: str) -> str:
    s = s.lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def r1(x):
    return None if x is None else round(float(x), 1)


def log(*a):
    print(*a, flush=True)


# --------------------------------------------------------------------------- locations
def load_locations(status: dict) -> list[dict]:
    seed = read_json(PIPE / "locations_seed.json", {}).get("places", [])
    cache = {c["id"]: c for c in read_json(DATA / "locations.json", {}).get("locations", [])}
    out, skipped = [], []
    for p in seed:
        pid = slug(p["name"])
        if pid in cache:
            loc = dict(cache[pid])
            loc.update(county=p["county"], region=p["region"])
            out.append(loc)
            continue
        try:
            loc = geocode(p)
        except Exception as e:  # network or parse failure: try again next run
            log("geocode error", p["name"], e)
            loc = None
        if loc:
            out.append(loc)
        else:
            skipped.append(p["name"])
    status["geocode_skipped"] = skipped
    write_json(DATA / "locations.json", {
        "source": "Open-Meteo geocoding (GeoNames), filtered to the named county",
        "updated": now_eat().isoformat(timespec="minutes"),
        "locations": out,
    })
    return out


def geocode(p: dict) -> dict | None:
    res = get_json(GEO_URL, {"name": p["name"], "count": 10, "language": "en",
                             "format": "json", "countryCode": "KE"})
    want = norm(p["county"])
    hits = [r for r in (res.get("results") or [])
            if r.get("admin1") and (want in norm(r["admin1"]) or norm(r["admin1"]) in want)]
    if not hits:
        log("geocode: no match in county", p)
        return None
    hits.sort(key=lambda r: (not str(r.get("feature_code", "")).startswith("PP"),
                             -(r.get("population") or 0)))
    r = hits[0]
    return {
        "id": slug(p["name"]), "name": p["name"], "county": p["county"], "region": p["region"],
        "lat": round(r["latitude"], 4), "lon": round(r["longitude"], 4),
        "elev": round(r.get("elevation") or 0), "geonames_id": r.get("id"),
        "admin1": r.get("admin1"),
    }


# --------------------------------------------------------------------------- forecasts
HOURLY = "temperature_2m,relative_humidity_2m,precipitation,precipitation_probability,wind_speed_10m,weather_code"
DAILY = ("weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
         "precipitation_probability_max,wind_speed_10m_max")


def fetch_forecasts(locs: list[dict]) -> dict:
    """Return {loc_id: raw Open-Meteo response}. Batches of 10 coordinates per request."""
    out = {}
    for i in range(0, len(locs), 10):
        batch = locs[i:i + 10]
        params = {
            "latitude": ",".join(str(l["lat"]) for l in batch),
            "longitude": ",".join(str(l["lon"]) for l in batch),
            "elevation": ",".join(str(l["elev"]) for l in batch),
            "hourly": HOURLY, "daily": DAILY, "timezone": "Africa/Nairobi",
            "past_days": PAST_DAYS, "forecast_days": FORECAST_DAYS, "wind_speed_unit": "kmh",
        }
        res = get_json(FORECAST_URL, params)
        res = res if isinstance(res, list) else [res]
        for loc, r in zip(batch, res):
            out[loc["id"]] = r
    return out


def sane(raw: dict) -> str | None:
    """Return None if the response is usable, otherwise a reason."""
    d, h = raw.get("daily") or {}, raw.get("hourly") or {}
    n = PAST_DAYS + FORECAST_DAYS
    for k in ("time", "precipitation_sum", "temperature_2m_max", "temperature_2m_min"):
        if len(d.get(k) or []) != n:
            return f"daily {k} has wrong length"
    fc = slice(PAST_DAYS, n)
    for k, lo, hi in (("precipitation_sum", 0, 400), ("temperature_2m_max", -10, 50),
                      ("temperature_2m_min", -15, 45)):
        vals = d[k][fc]
        if any(v is None for v in vals):
            return f"missing {k}"
        if any(not (lo <= v <= hi) for v in vals):
            return f"out of range {k}"
    if len(h.get("time") or []) < 24 * n - 2:
        return "hourly too short"
    return None


# --------------------------------------------------------------------------- rules
class Day:
    """Convenience view of one calendar day of hourly and daily values."""

    def __init__(self, raw: dict, idx: int, hours: list[dict]):
        d = raw["daily"]
        self.idx = idx
        self.date = d["time"][idx]
        self.code = d.get("weather_code", [None] * 99)[idx]
        self.tmax = d["temperature_2m_max"][idx]
        self.tmin = d["temperature_2m_min"][idx]
        self.mm = d["precipitation_sum"][idx] or 0.0
        self.prob = (d.get("precipitation_probability_max") or [None] * 99)[idx]
        self.wind = (d.get("wind_speed_10m_max") or [None] * 99)[idx]
        self.hours = hours
        temps = [x["t"] for x in hours if x["t"] is not None]
        self.tmean = sum(temps) / len(temps) if temps else (self.tmax + self.tmin) / 2


def group_hours(raw: dict) -> dict:
    h = raw["hourly"]
    by = {}
    for i, t in enumerate(h["time"]):
        dte, hh = t.split("T")
        by.setdefault(dte, []).append({
            "h": int(hh[:2]),
            "t": h["temperature_2m"][i],
            "rh": h["relative_humidity_2m"][i],
            "mm": h["precipitation"][i] or 0.0,
            "p": h["precipitation_probability"][i],
            "w": h["wind_speed_10m"][i],
            "code": h["weather_code"][i],
        })
    return by


def evaluate(days: list[Day], i: int, rules: dict) -> list[dict]:
    """Apply every rule to forecast day index i (global index into days)."""
    lo, hi = rules["daylight_hours"]
    d = days[i]
    work = [x for x in d.hours if lo <= x["h"] < hi]
    flags = []
    for rule in rules["rules"]:
        p, rid, f = rule["params"], rule["id"], None
        if rid == "heavy_rain" and d.mm >= p["min_mm"]:
            f = {"mm": r1(d.mm)}
        elif rid == "spray_window":
            best, run = (0, None, None), []
            for x in work:
                ok = (x["mm"] <= p["max_mm"] and (x["p"] is None or x["p"] < p["max_prob"])
                      and (x["w"] is None or x["w"] < p["max_wind_kmh"]))
                run = run + [x["h"]] if ok else []
                if len(run) > best[0]:
                    best = (len(run), run[0], run[-1] + 1)
            if best[0] >= p["min_hours"]:
                f = {"from_h": best[1], "to_h": best[2]}
        elif rid == "drying_day" and work:
            rh = [x["rh"] for x in work if x["rh"] is not None]
            if all(x["mm"] <= p["max_mm"] for x in work) and rh and sum(rh) / len(rh) < p["max_rh"]:
                f = {"rh": round(sum(rh) / len(rh))}
        elif rid == "picking_day" and work and sum(x["mm"] for x in work) < p["max_mm"]:
            f = {"mm": r1(sum(x["mm"] for x in work))}
        elif rid == "fertiliser_window" and i >= 3:
            prev3 = sum(days[j].mm for j in range(i - 3, i))
            nxt = [days[j].mm for j in range(i, min(i + 3, len(days)))]
            if prev3 >= p["min_prev3_mm"] and max(nxt) <= p["max_next3_day_mm"]:
                f = {"prev3": r1(prev3)}
        elif rid == "cold_night" and d.tmin is not None and d.tmin <= p["max_tmin"]:
            f = {"tmin": r1(d.tmin)}
        elif rid == "flowering_rain" and i >= p["dry_days"]:
            before = sum(days[j].mm for j in range(i - p["dry_days"], i))
            if d.mm >= p["min_mm"] and before < p["max_dry_total_mm"]:
                f = {"mm": r1(d.mm), "before": r1(before)}
        elif rid == "disease_weather" and i >= p["days"] - 1:
            if all(days[j].mm >= p["min_mm"] and days[j].tmean <= p["max_tmean"]
                   for j in range(i - p["days"] + 1, i + 1)):
                f = {"tmean": r1(d.tmean)}
        if f is not None:
            f["id"] = rid
            flags.append(f)
    return flags


def rain_from(d: Day) -> int | None:
    """First hour from 6am to 9pm when rain is likely (chance of 50% or more, or 0.5 mm or more)."""
    for x in d.hours:
        if 6 <= x["h"] <= 21 and ((x["p"] or 0) >= 50 or x["mm"] >= 0.5):
            return x["h"]
    return None


def build_location(loc: dict, raw: dict, rules: dict, now: datetime) -> dict:
    by = group_hours(raw)
    dts = raw["daily"]["time"]
    days = [Day(raw, i, by.get(dts[i], [])) for i in range(len(dts))]
    fc = []
    for i in range(PAST_DAYS, len(days)):
        d = days[i]
        fc.append({
            "date": d.date, "code": d.code, "tmax": r1(d.tmax), "tmin": r1(d.tmin),
            "mm": r1(d.mm), "prob": d.prob, "wind": r1(d.wind), "rh": None,
            "rain_from": rain_from(d), "flags": evaluate(days, i, rules),
        })
        rh = [x["rh"] for x in d.hours if x["rh"] is not None]
        fc[-1]["rh"] = round(sum(rh) / len(rh)) if rh else None
    # next 48 hours from the current hour
    start = now.strftime("%Y-%m-%dT%H:00")
    h = raw["hourly"]
    try:
        k = h["time"].index(start)
    except ValueError:
        k = next((i for i, t in enumerate(h["time"]) if t >= start), 0)
    hourly = [{"t": h["time"][j], "mm": r1(h["precipitation"][j] or 0),
               "p": h["precipitation_probability"][j], "temp": r1(h["temperature_2m"][j])}
              for j in range(k, min(k + 48, len(h["time"])))]
    past7 = sum(days[j].mm for j in range(PAST_DAYS - 7, PAST_DAYS))
    return {
        "id": loc["id"], "name": loc["name"], "county": loc["county"], "region": loc["region"],
        "lat": loc["lat"], "lon": loc["lon"], "elev": loc["elev"],
        "model_elev": raw.get("elevation"),
        "generated_at": now.isoformat(timespec="minutes"),
        "past7_mm": r1(past7), "days": fc, "hourly": hourly,
    }


# --------------------------------------------------------------------------- scoring
def archive_and_score(built: dict, locs: list[dict], now: datetime, status: dict) -> dict:
    """Save tomorrow's forecast once per day; score saved forecasts against ERA5 once available."""
    arch = read_json(ARCHIVE, {})
    today = now.date().isoformat()
    if today not in arch and built:
        arch[today] = {lid: {"valid": b["days"][1]["date"], "mm": b["days"][1]["mm"],
                             "prob": b["days"][1]["prob"], "tmax": b["days"][1]["tmax"],
                             "tmin": b["days"][1]["tmin"]}
                       for lid, b in built.items() if len(b["days"]) > 1}
    cutoff = (now.date() - timedelta(days=ARCHIVE_KEEP_DAYS)).isoformat()
    arch = {k: v for k, v in sorted(arch.items()) if k >= cutoff}
    write_json(ARCHIVE, arch)

    scores = read_json(SCORES, {})
    done = {(lid, s["date"]) for lid, lst in scores.items() for s in lst}
    ready_by = (now.date() - timedelta(days=SCORE_LAG_DAYS)).isoformat()
    pending = {}
    for issue, recs in arch.items():
        for lid, rec in recs.items():
            if rec["valid"] <= ready_by and (lid, rec["valid"]) not in done:
                pending.setdefault(lid, []).append(rec)
    by_id = {l["id"]: l for l in locs}
    todo = [by_id[lid] for lid in pending if lid in by_id]
    scored = 0
    try:
        for i in range(0, len(todo), 10):
            batch = todo[i:i + 10]
            dates = [r["valid"] for l in batch for r in pending[l["id"]]]
            res = get_json(ARCHIVE_URL, {
                "latitude": ",".join(str(l["lat"]) for l in batch),
                "longitude": ",".join(str(l["lon"]) for l in batch),
                "elevation": ",".join(str(l["elev"]) for l in batch),
                "start_date": min(dates), "end_date": max(dates),
                "daily": "precipitation_sum,temperature_2m_max,temperature_2m_min",
                "timezone": "Africa/Nairobi",
            })
            res = res if isinstance(res, list) else [res]
            for loc, r in zip(batch, res):
                d = r.get("daily") or {}
                idx = {t: j for j, t in enumerate(d.get("time") or [])}
                for rec in pending[loc["id"]]:
                    j = idx.get(rec["valid"])
                    if j is None or d["precipitation_sum"][j] is None:
                        continue  # reanalysis not out yet; try again next run
                    scores.setdefault(loc["id"], []).append({
                        "date": rec["valid"], "fc_mm": rec["mm"], "fc_prob": rec["prob"],
                        "ob_mm": r1(d["precipitation_sum"][j]),
                        "fc_tmax": rec["tmax"], "ob_tmax": r1(d["temperature_2m_max"][j]),
                        "fc_tmin": rec["tmin"], "ob_tmin": r1(d["temperature_2m_min"][j]),
                    })
                    scored += 1
        status["scoring"] = {"ok": True, "new_scores": scored}
    except Exception as e:
        status["scoring"] = {"ok": False, "error": str(e)[:200]}
    for lid in scores:
        scores[lid] = sorted(scores[lid], key=lambda s: s["date"])[-SCORE_KEEP:]
    write_json(SCORES, scores)
    return scores


def summarise(entries: list[dict], since: str) -> dict:
    e = [s for s in entries if s["date"] >= since and s["ob_mm"] is not None and s["fc_mm"] is not None]
    if not e:
        return {"n": 0}
    hit = sum((s["fc_mm"] >= 1) == (s["ob_mm"] >= 1) for s in e)
    def mae(a, b):
        v = [abs(s[a] - s[b]) for s in e if s[a] is not None and s[b] is not None]
        return r1(sum(v) / len(v)) if v else None
    return {"n": len(e), "rain_call_pct": round(100 * hit / len(e)),
            "mae_mm": mae("fc_mm", "ob_mm"), "mae_tmax": mae("fc_tmax", "ob_tmax"),
            "mae_tmin": mae("fc_tmin", "ob_tmin"),
            "first": e[0]["date"], "last": e[-1]["date"]}


# --------------------------------------------------------------------------- official sources
def _text(el, path):
    x = el.find(path, CAP_NS)
    return (x.text or "").strip() if x is not None and x.text else ""


def fetch_alerts(now: datetime, status: dict) -> dict:
    out = {"active": [], "recent": [], "feed": CAP_RSS, "page": KMD + "/weather-warnings/"}
    try:
        root = ET.fromstring(http_get(CAP_RSS))
        items = root.findall("./channel/item")[:8]
        for it in items:
            link = (it.findtext("link") or "").strip()
            title = (it.findtext("title") or "").strip()
            try:
                cap = ET.fromstring(http_get(link))
            except Exception:
                continue
            info = cap.find("cap:info", CAP_NS)
            if info is None:
                continue
            areas = [(_text(a, "cap:areaDesc")) for a in info.findall("cap:area", CAP_NS)]
            exp = _text(info, "cap:expires")
            try:
                exp_dt = datetime.fromisoformat(exp) if exp else None
            except ValueError:
                exp_dt = None
            rec = {
                "title": title, "event": _text(info, "cap:event"),
                "headline": _text(info, "cap:headline") or title,
                "description": _text(info, "cap:description")[:600],
                "severity": _text(info, "cap:severity"), "urgency": _text(info, "cap:urgency"),
                "certainty": _text(info, "cap:certainty"),
                "sent": _text(cap, "cap:sent"), "effective": _text(info, "cap:effective"),
                "expires": exp, "areas": [a for a in areas if a], "link": link,
            }
            if exp_dt and exp_dt > now:
                out["active"].append(rec)
            elif len(out["recent"]) < 3:
                out["recent"].append(rec)
        status["alerts"] = {"ok": True, "checked": len(items)}
    except Exception as e:
        status["alerts"] = {"ok": False, "error": str(e)[:200]}
        out["unavailable"] = True
    return out


def fetch_bulletin(status: dict, previous: dict | None) -> dict | None:
    try:
        page = http_get(BULLETIN_LIST)
        pat = re.compile(r'<a[^>]+href="(?:https?://meteo\.go\.ke)?(/our-products/7-days-forecast/[^"/?#]+/)"[^>]*>(.*?)</a>',
                         re.S | re.I)
        first = None
        for href, inner in pat.findall(page):
            text = html.unescape(re.sub(r"<[^>]+>", " ", inner))
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) > 8 and "read more" not in text.lower():
                first = (href, text)
                break
        if not first:
            raise RuntimeError("no bulletin link found on listing page")
        url = KMD + first[0]
        detail = http_get(url)
        m = re.search(r'href="((?:https?://meteo\.go\.ke)?/documents/[^"]+\.pdf)"', detail, re.I)
        pdf = (m.group(1) if m.group(1).startswith("http") else KMD + m.group(1)) if m else None
        status["bulletin"] = {"ok": True}
        return {"title": first[1], "url": url, "pdf": pdf, "listing": BULLETIN_LIST,
                "checked": now_eat().isoformat(timespec="minutes")}
    except Exception as e:
        status["bulletin"] = {"ok": False, "error": str(e)[:200]}
        return previous


# --------------------------------------------------------------------------- main
def main() -> int:
    now = now_eat().replace(minute=0, second=0, microsecond=0)
    rules = read_json(PIPE / "rules.json", None)
    status = {"started": now_eat().isoformat(timespec="seconds")}
    prev_index = read_json(DATA / "index.json", {})

    locs = load_locations(status)
    built, failed = {}, []
    try:
        raws = fetch_forecasts(locs)
        status["forecast"] = {"ok": True}
    except Exception as e:
        raws = {}
        status["forecast"] = {"ok": False, "error": str(e)[:200]}
    for loc in locs:
        raw = raws.get(loc["id"])
        reason = "no data" if raw is None else sane(raw)
        if reason:
            failed.append({"id": loc["id"], "reason": reason})
            continue
        try:
            b = build_location(loc, raw, rules, now)
        except Exception as e:
            failed.append({"id": loc["id"], "reason": f"build error: {e}"[:200]})
            continue
        built[loc["id"]] = b
        write_json(LOC_DIR / f"{loc['id']}.json", b)

    scores = archive_and_score(built, locs, now, status) if built else read_json(SCORES, {})
    since = (now.date() - timedelta(days=30)).isoformat()
    alerts = fetch_alerts(now, status)
    bulletin = fetch_bulletin(status, prev_index.get("bulletin"))

    prev_locs = {l["id"]: l for l in prev_index.get("locations", [])}
    index_locs = []
    for loc in locs:
        b = built.get(loc["id"])
        if b:
            t = b["days"][0]
            entry = {k: loc[k] for k in ("id", "name", "county", "region", "lat", "lon", "elev")}
            entry.update(updated=b["generated_at"], today={
                "mm": t["mm"], "prob": t["prob"], "tmax": t["tmax"], "tmin": t["tmin"],
                "code": t["code"], "flags": [f["id"] for f in t["flags"]]})
        elif loc["id"] in prev_locs:
            entry = prev_locs[loc["id"]]          # keep last good entry; page shows its age
        else:
            continue
        entry["accuracy"] = summarise(scores.get(loc["id"], []), since)
        index_locs.append(entry)

    all_scores = [s for lst in scores.values() for s in lst]
    status.update(finished=now_eat().isoformat(timespec="seconds"),
                  locations_ok=len(built), locations_failed=failed)
    index = {
        "generated_at": now_eat().isoformat(timespec="minutes") if built else prev_index.get("generated_at"),
        "run_at": now_eat().isoformat(timespec="minutes"),
        "pilot": "Kenya coffee pilot",
        "rules": rules,
        "locations": index_locs,
        "alerts": alerts,
        "bulletin": bulletin,
        "accuracy_all": summarise(all_scores, since),
        "status": status,
        "sources": {
            "forecast": {"name": "Open-Meteo", "url": "https://open-meteo.com/",
                         "licence": "CC BY 4.0", "model": "best_match (highest-resolution model available)"},
            "reanalysis": {"name": "ERA5 via Open-Meteo archive", "url": "https://open-meteo.com/en/docs/historical-weather-api"},
            "alerts": {"name": "Kenya Meteorological Department CAP alerts", "url": CAP_RSS},
            "bulletin": {"name": "Kenya Meteorological Department 7-day forecast", "url": BULLETIN_LIST},
        },
    }
    write_json(DATA / "index.json", index)
    write_json(DATA / "status.json", status)
    log(json.dumps({"ok": len(built), "failed": len(failed), "alerts_active": len(alerts["active"]),
                    "bulletin": (bulletin or {}).get("title"), "status": status}, indent=1))
    return 0 if built else 1


if __name__ == "__main__":
    sys.exit(main())
