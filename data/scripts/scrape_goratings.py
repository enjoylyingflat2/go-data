"""Crawl GoRatings player pages (game lists) for the rating engine.

Start from the active list on the home page, then follow opponents met since MIN_DATE (breadth first),
so every player who played a counted game since then is fetched. Raw pages are cached under
data/raw/goratings/en/<id>.html (gzip) so reruns only fetch what is missing or stale.

Freshness is judged by the file's mtime, which is only meaningful on a machine that keeps its files. After a
git checkout every page looks brand new, so CI must pass --refresh-days 0 (always download).
The run fails (exit 1) when the home page or more than --max-fail of the downloads fail; counts go to crawl_state.json.

Usage: python -I -X utf8 scrape_goratings.py [--min-date 2014-01-01] [--refresh-days 1] [--delay 0.7] [--max-fail 0.03]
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
ap.add_argument("--max-fail", type=float, default=0.03)
args = ap.parse_args()

session = requests.Session()
session.headers.update(UA)


stats = {"downloaded": 0, "cached": 0, "missing": 0, "failed": 0}


def fetch(url, path, max_age_days):
    if max_age_days > 0 and path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400:
        stats["cached"] += 1
        return gzip.decompress(path.read_bytes()).decode("utf-8")
    for attempt in range(4):
        try:
            r = session.get(url, timeout=40)
            if r.status_code == 404:
                stats["missing"] += 1
                return None
            r.raise_for_status()
            if b"<table" not in r.content:   # an error page served with status 200
                raise ValueError("unexpected page content")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(gzip.compress(r.content, mtime=0))   # same page -> same bytes -> no git noise
            stats["downloaded"] += 1
            time.sleep(args.delay)
            return r.text
        except Exception as e:  # network hiccup: back off and retry
            print(f"  retry {attempt + 1} {url}: {e}", file=sys.stderr, flush=True)
            time.sleep(5 * (attempt + 1))
    stats["failed"] += 1
    return None


manifest = {k: [] for k in ("success_ids", "failed_ids", "cached_ids", "reused_ids")}
state = RAW / "crawl_state.json"
previous = json.loads(state.read_text()) if state.exists() else {}


def save(done, known):
    RAW.mkdir(parents=True, exist_ok=True)
    last = set(previous.get("success_ids", []))
    state.write_text(json.dumps({"fetched": done, "known": known, "time": time.time(),
                                "lost_ids": sorted(last - set(manifest["success_ids"])),
                                **manifest, **stats}))


home = fetch(f"{BASE}/en/", RAW / "en" / "_home.html.gz", args.refresh_days)
if home is None:
    save(0, 0)
    sys.exit("ABORT: the GoRatings home page could not be downloaded")
seeds = list(dict.fromkeys(re.findall(r'href="(?:\.\./en/)?players/([^"/]+)\.html"', home)))
if len(seeds) < 500:
    save(0, len(seeds))
    sys.exit(f"ABORT: only {len(seeds)} players on the home page, the page layout may have changed")
print(f"home list: {len(seeds)} players", flush=True)

GAME_ROW = re.compile(r"<tr><td>(\d{4}-\d{2}-\d{2})</td>.*?<a href=\"([^\"/]+)\.html\">", re.S)
queue, seen = deque(seeds), set(seeds)
done = 0
while queue and done < args.max:
    pid = queue.popleft()
    path = RAW / "en" / f"{pid}.html.gz"
    before = stats["downloaded"]
    html = fetch(f"{BASE}/en/players/{pid}.html", path, args.refresh_days)
    done += 1
    if html is None:
        manifest["failed_ids"].append(pid)
        if not path.exists():
            continue
        manifest["reused_ids"].append(pid)
        html = gzip.decompress(path.read_bytes()).decode("utf8", "replace")
    else:
        manifest["success_ids" if stats["downloaded"] > before else "cached_ids"].append(pid)
    for date, opp in GAME_ROW.findall(html):
        if date >= args.min_date and opp not in seen:
            seen.add(opp)
            queue.append(opp)
    if done % 50 == 0:
        print(f"{done} fetched, {len(queue)} queued, {len(seen)} known", flush=True)

save(done, len(seen))
print(f"done: {done} pages, {len(seen)} players known", flush=True)
print("pages:", stats, flush=True)
if stats["failed"] > args.max_fail * max(1, done):
    sys.exit(f"ABORT: {stats['failed']} of {done} pages failed to download")
