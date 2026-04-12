"""
kmd_scraper.py
==============
Automatically finds and downloads the latest KMD 7-day forecast PDF,
extracts text, parses with Claude, and writes forecast.json to /data/
for the Kahawa Advisory web app to consume.

Usage:
    python kmd_scraper.py              # full run
    python kmd_scraper.py --dry-run    # parse already-downloaded PDF, skip re-download
    python kmd_scraper.py --force      # ignore cache, re-fetch even if no new bulletin

Schedule (GitHub Actions cron):
    0 3 * * 1   # Every Monday 06:00 EAT (03:00 UTC)

Outputs:
    data/forecast.json      ← consumed by the web app
    data/last_fetch.txt     ← cache: URL of last processed bulletin
"""

import os, sys, re, json, time, hashlib, logging, argparse
from pathlib import Path
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup
import pdfplumber
import anthropic

# ── CONFIG ────────────────────────────────────────────────────────────────────
KMD_7DAY_URL   = "https://meteo.go.ke/our-products/7-days-forecast/"
KMD_BASE       = "https://meteo.go.ke"
DATA_DIR        = Path("data")
CACHE_FILE      = DATA_DIR / "last_fetch.txt"
OUTPUT_JSON     = DATA_DIR / "forecast.json"
PDF_DIR         = DATA_DIR / "pdfs"
MODEL           = "claude-sonnet-4-20250514"

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)-8s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger(__name__)


# ── STEP 1: SCRAPE LATEST BULLETIN URL ───────────────────────────────────────

def get_latest_bulletin_url() -> tuple[str, str]:
    """
    Scrapes the KMD 7-day forecast index page.
    Returns (page_url, pdf_url) for the most recent bulletin.

    Strategy:
    1. GET the index page
    2. Find all anchor tags whose href matches the pattern
       /our-products/7-days-forecast/seven-day-forecast-*
    3. The first match is the most recent (KMD lists newest first)
    4. Visit that page and extract the PDF download link
    """
    log.info(f"Scraping KMD index: {KMD_7DAY_URL}")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 11; Mobile) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Mobile Safari/537.36"
        )
    }

    resp = requests.get(KMD_7DAY_URL, headers=headers, timeout=30)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")

    # Find all links to individual 7-day forecast pages
    bulletin_links = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        # Match patterns like /our-products/7-days-forecast/seven-day-forecast-...
        if re.search(r"/our-products/7-days-forecast/seven-day-forecast-", href):
            full = href if href.startswith("http") else KMD_BASE + href
            if full not in bulletin_links:
                bulletin_links.append(full)

    if not bulletin_links:
        raise RuntimeError(
            "No bulletin links found on KMD page. "
            "KMD may have changed their URL structure. "
            f"Page snippet: {resp.text[:500]}"
        )

    latest_page = bulletin_links[0]
    log.info(f"Latest bulletin page: {latest_page}")

    # Now visit that page and find the PDF link
    pdf_url = _extract_pdf_url(latest_page, headers)
    return latest_page, pdf_url


def _extract_pdf_url(bulletin_page_url: str, headers: dict) -> str:
    """Visit a bulletin detail page and return the PDF download URL."""
    resp = requests.get(bulletin_page_url, headers=headers, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # PDF links appear as <a href="...Weekly_weather_Forecast...pdf">
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.lower().endswith(".pdf") and "weekly_weather" in href.lower():
            return href if href.startswith("http") else KMD_BASE + href

    # Fallback: any PDF on the page
    for a in soup.find_all("a", href=True):
        if a["href"].lower().endswith(".pdf"):
            return a["href"] if a["href"].startswith("http") else KMD_BASE + a["href"]

    raise RuntimeError(f"No PDF link found on bulletin page: {bulletin_page_url}")


# ── STEP 2: CACHE CHECK ────────────────────────────────────────────────────────

def already_processed(pdf_url: str) -> bool:
    return CACHE_FILE.exists() and CACHE_FILE.read_text().strip() == pdf_url

def mark_processed(pdf_url: str):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(pdf_url)


# ── STEP 3: DOWNLOAD PDF ──────────────────────────────────────────────────────

def download_pdf(pdf_url: str) -> Path:
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    filename = pdf_url.split("/")[-1]
    local = PDF_DIR / filename

    if local.exists():
        log.info(f"PDF cached: {local}")
        return local

    log.info(f"Downloading PDF: {pdf_url}")
    resp = requests.get(pdf_url, timeout=60)
    resp.raise_for_status()
    local.write_bytes(resp.content)
    log.info(f"Saved {len(resp.content) // 1024} KB → {local}")
    return local


# ── STEP 4: EXTRACT TEXT ──────────────────────────────────────────────────────

def extract_text(pdf_path: Path) -> str:
    log.info(f"Extracting text from {pdf_path.name}")
    parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            t = page.extract_text()
            if t:
                parts.append(t)
    text = "\n\n".join(parts)
    log.info(f"Extracted {len(text):,} chars from {len(parts)} pages")
    return text


# ── STEP 5: CLAUDE PARSING ────────────────────────────────────────────────────

PROMPT = """
You are a precise weather data extractor for Kenyan farmers.
Read this Kenya Meteorological Department 7-day forecast bulletin and output ONLY valid JSON.
No markdown, no backticks, no explanation text. Just the JSON object.

Output this exact structure:

{
  "period": "7–13 April 2026",
  "issued_date": "6 April 2026",
  "fetched_at": "ISO8601 timestamp",
  "summary": "One sentence plain English summary of the week's weather",
  "regions": {
    "central": {
      "name": "Central Kenya & Nairobi",
      "counties": "Nyeri · Murang'a · Kiambu · Meru · Embu · Tharaka-Nithi · Nairobi",
      "header_color": "#1a5a2a",
      "alert_text": "Short alert in Swahili — most important thing farmers need to know",
      "alert_type": "gold|red|green|sky",
      "morning":   { "emoji": "🌥️", "desc": "Mawingu, mvua kidogo",      "prob": "pm", "label": "Inawezekana" },
      "afternoon": { "emoji": "🌦️", "desc": "Mvua baadhi ya maeneo",     "prob": "pm", "label": "Inawezekana" },
      "night":     { "emoji": "🌧️", "desc": "Mvua maeneo machache",      "prob": "ph", "label": "Inatarajiwa"  },
      "temp_max": "27°", "temp_max_desc": "Nairobi",
      "temp_min": "6°",  "temp_min_desc": "Nyahururu — baridi kali",
      "temp_min_warn": true,
      "towns": [
        { "name": "Nairobi",    "max": "27", "min": "14", "cold": false, "hot": false },
        { "name": "Nyahururu", "max": "24", "min": "6",  "cold": true,  "hot": false }
      ],
      "advisory": [
        { "type": "opportunity", "icon": "🌸", "text": "Angalia buds — blossom window iko wazi." },
        { "type": "danger",      "icon": "🦠", "text": "Piga dawa ya CBD leo." },
        { "type": "caution",     "icon": "✂️", "text": "Acha kupogoa." },
        { "type": "do",          "icon": "🌿", "text": "Palilia karibu na miti." }
      ],
      "market_note": "Optional economic/market insight or empty string",
      "show_coffee_stage": true
    },
    "western":  { ... same structure, show_coffee_stage: false },
    "eastern":  { ... },
    "coast":    { ... },
    "northeast":{ ... },
    "northwest":{ ... }
  },
  "town_temps": [
    { "name": "Nairobi",    "max": "27", "min": "14", "cold": false, "hot": false },
    { "name": "Kisumu",     "max": "30", "min": "18", "cold": false, "hot": false },
    { "name": "Mombasa",    "max": "33", "min": "24", "cold": false, "hot": true  },
    { "name": "Mandera",    "max": "38", "min": "24", "cold": false, "hot": true  },
    { "name": "Nyahururu",  "max": "24", "min": "6",  "cold": true,  "hot": false },
    { "name": "Eldoret",    "max": "25", "min": "11", "cold": true,  "hot": false },
    { "name": "Nakuru",     "max": "27", "min": "12", "cold": false, "hot": false },
    { "name": "Meru",       "max": "26", "min": "12", "cold": false, "hot": false }
  ]
}

Region mapping (KMD terms → JSON key):
- "Highlands East of the Rift Valley" → central  (color: #1a5a2a)
- "Highlands West / Lake Victoria Basin / Rift Valley" → western (color: #1a4a7a)
- "South-eastern lowlands" → eastern  (color: #6a4a0a)
- "Coast" → coast  (color: #0a5a7a)
- "North-eastern Kenya" → northeast  (color: #8a2a0a)
- "North-western Kenya (Turkana/Samburu)" → northwest  (color: #5a3a0a)

Probability codes:
  "ph" = Expected (76-90%)  → any phrase "expected over"
  "pm" = Likely/Chance (31-75%) → "likely", "a chance of", "may occur"
  "pl" = Possible (10-30%)
  "pc" = Unclear/Dry → "sunny intervals", "partly cloudy", "no rain"

Alert types:
  "red"   = dangerous cold, extreme heat, or flood risk
  "gold"  = important farming action needed this week
  "green" = good conditions, opportunity
  "sky"   = informational / mostly dry

Advisory types: "opportunity" | "danger" | "caution" | "do" | "info"

Write ALL advisory text, alert_text, descriptions, and market_note in plain English.
Keep each advisory item under 120 characters.
Include 3-5 advisory items per region, crop-specific where relevant:
  - central/western coffee zones: CBD spray, blossom watch, pruning, weeding
  - western maize zone: planting timing, thunderstorm safety, tea flush
  - eastern: mango harvest timing, DT maize varieties, erosion
  - coast: cashew harvest, coconut bud rot, heat safety
  - northeast/northwest: livestock water, heat danger, pasture movement

The fetched_at field should be: """ + datetime.now(timezone.utc).isoformat() + """

BULLETIN TEXT:
{text}
"""


def parse_with_claude(text: str) -> dict:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise EnvironmentError("ANTHROPIC_API_KEY not set")

    log.info("Calling Claude API…")
    client = anthropic.Anthropic(api_key=api_key)

    msg = client.messages.create(
        model=MODEL,
        max_tokens=4096,
        messages=[{
            "role": "user",
            "content": PROMPT.replace("{text}", text[:8000])
        }]
    )

    raw = msg.content[0].text.strip()
    # Strip markdown fences if present
    if raw.startswith("```"):
        raw = "\n".join(raw.split("\n")[1:])
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]

    data = json.loads(raw.strip())
    log.info(f"Parsed {len(data.get('regions', {}))} regions")
    return data


# ── STEP 6: WRITE OUTPUT ──────────────────────────────────────────────────────

def write_output(data: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )
    log.info(f"Written → {OUTPUT_JSON}")


# ── MAIN ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run",   action="store_true")
    parser.add_argument("--force",     action="store_true")
    parser.add_argument("--pdf",       help="Use a local PDF instead of downloading")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Step 1 — find latest bulletin
    if args.pdf:
        pdf_path = Path(args.pdf)
        pdf_url  = f"local:{pdf_path.name}"
        log.info(f"Using local PDF: {pdf_path}")
    else:
        page_url, pdf_url = get_latest_bulletin_url()

        # Step 2 — cache check
        if not args.force and already_processed(pdf_url):
            log.info("Already processed this bulletin. Use --force to re-run.")
            sys.exit(0)

        # Step 3 — download
        pdf_path = download_pdf(pdf_url)

    # Step 4 — extract
    text = extract_text(pdf_path)

    # Step 5 — parse
    if args.dry_run:
        log.info("[DRY RUN] Skipping Claude API — writing placeholder JSON")
        data = {
            "period":      "Dry Run",
            "issued_date": datetime.now().strftime("%d %B %Y"),
            "fetched_at":  datetime.now(timezone.utc).isoformat(),
            "summary":     "Dry run — no real data",
            "regions":     {},
            "town_temps":  []
        }
    else:
        data = parse_with_claude(text)

    # Step 6 — write
    write_output(data)

    # Mark cache
    if not args.dry_run:
        mark_processed(pdf_url)

    log.info("✅ Done — forecast.json ready for web app")


if __name__ == "__main__":
    main()
