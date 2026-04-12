# Kahawa Advisory

Automated Kenya weather advisory for smallholder farmers.
Scrapes KMD 7-day forecast → Claude AI parsing → mobile web app.

## Setup

1. `pip install -r requirements.txt`
2. Set `ANTHROPIC_API_KEY` env variable
3. `python kmd_scraper.py`
4. Open `index.html` in browser or deploy to GitHub Pages

## GitHub Actions automation
Add `ANTHROPIC_API_KEY` to repo Secrets → runs Mon + Thu 06:00 EAT automatically.
