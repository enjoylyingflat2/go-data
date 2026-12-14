"""Crawl GoRatings player pages (game lists) for the rating engine.

Start from the active list on the home page, then follow opponents met since MIN_DATE (breadth first),
so every player who played a counted game since then is fetched. Raw pages are cached under
data/raw/goratings/en/<id>.html (gzip) so reruns only fetch what is missing or stale.

Usage: python -I -X utf8 scrape_goratings.py [--min-date 2014-01-01] [--refresh-days 1] [--delay 0.7]
"""
import argparse
import gzip
import json
import re
import sys
import time
from collections import deque
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "raw" / "goratings"
UA = {"User-Agent": "Mozilla/5.0 (compatible; tangping-go-research/0.1)"}
BASE = "https://www.goratings.org"

ap = argparse.ArgumentParser()
ap.add_argument("--min-date", default="2014-01-01")
ap.add_argument("--refresh-days", type=float, default=1.0)
ap.add_argument("--delay", type=float, default=0.7)
ap.add_argument("--max", type=int, default=100000)
args = ap.parse_args()

session = requests.Session()
session.headers.update(UA)


def fetch(url, path, max_age_days):
    if path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400:
        return gzip.decompress(path.read_bytes()).decode("utf-8")
    for attempt in range(4):
        try:
            r = session.get(url, timeout=40)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(r.content))
            time.sleep(args.delay)
            return r.text
        except Exception as e:  # network hiccup: back off and retry
            print(f"  retry {attempt + 1} {url}: {e}", file=sys.stderr, flush=True)
            time.sleep(5 * (attempt + 1))
    return None


home = fetch(f"{BASE}/en/", RAW / "en" / "_home.html.gz", args.refresh_days)
seeds = list(dict.fromkeys(re.findall(r'href="(?:\.\./en/)?players/(\d+)\.html"', home)))
print(f"home list: {len(seeds)} players", flush=True)

GAME_ROW = re.compile(r"<tr><td>(\d{4}-\d{2}-\d{2})</td>.*?<a href=\"([^\"/]+)\.html\">", re.S)
queue, seen = deque(seeds), set(seeds)
done = 0
while queue and done < args.max:
    pid = queue.popleft()
    html = fetch(f"{BASE}/en/players/{pid}.html", RAW / "en" / f"{pid}.html.gz", args.refresh_days)
    done += 1
    if html is None:
        continue
    for date, opp in GAME_ROW.findall(html):
        if date >= args.min_date and opp not in seen:
            seen.add(opp)
            queue.append(opp)
    if done % 50 == 0:
        print(f"{done} fetched, {len(queue)} queued, {len(seen)} known", flush=True)

(ROOT / "raw" / "goratings" / "crawl_state.json").write_text(json.dumps({"fetched": done, "known": len(seen), "time": time.time()}))
print(f"done: {done} pages, {len(seen)} players known", flush=True)
