# Kahawa Advisory

A self-updating coffee weather desk for smallholder farmers, extension officers, cooperative officials and agronomists in Kenya who have no weather station nearby. A research pilot extending a master's thesis in Technology and Public Policy at Politecnico di Torino.

**Live site:** https://xtoffah.github.io/Kahawa-Advisory/

## What it shows

For 36 coffee-growing places:

- active weather alerts and the latest weekly bulletin from the Kenya Meteorological Department, linked as issued
- a seven-day and 48-hour forecast for the place
- work windows for spraying, picking, drying, top-dressing, cold nights, flowering rain and disease-favourable weather, filtered by the crop stage the user picks
- how accurate past forecasts were, scored against ERA5 reanalysis

## How it stays current

`.github/workflows/pilot.yml` runs `pipeline/build.py` every six hours. The job fetches data, checks it, applies the fixed rules in `pipeline/rules.json`, writes JSON to `docs/data/`, commits it and publishes `docs/` to GitHub Pages. No person and no AI model edits the output. If a source fails, the last good data stays up and the page shows its age; after 48 hours the work windows are hidden.

Optional: add a `HEARTBEAT_URL` repository secret (for example a free healthchecks.io check) to be emailed if a scheduled run is missed. Failed runs are also emailed by GitHub.

## Files

| Path | What it is |
| --- | --- |
| `docs/` | The website (static HTML, CSS, JS; works offline after one visit) |
| `docs/data/` | Generated data: forecasts, alerts, archive of past forecasts, scores |
| `pipeline/build.py` | The data job (Python standard library only) |
| `pipeline/rules.json` | Work-window rules and thresholds (provisional, awaiting agronomist review) |
| `pipeline/locations_seed.json` | The places covered; coordinates are looked up automatically |
| `pipeline/test_build.py` | Offline test with generated responses: `python pipeline/test_build.py /tmp/out` |
| `legacy/` | The April 2026 prototype, kept for reference |

## Change the places or rules

Edit `pipeline/locations_seed.json` or `pipeline/rules.json` on GitHub and commit. The workflow runs on every change to these files.

## Sources and licence

Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), used under its free non-commercial terms. Official forecasts and alerts from the [Kenya Meteorological Department](https://meteo.go.ke/). Code under the MIT licence.
