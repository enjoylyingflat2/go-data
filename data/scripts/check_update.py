"""Gate before publishing: compare the freshly built out/ with the version already committed.

Exits 1 (so nothing is committed, GitHub marks the run as failed and mails the owner) when
  * nothing was really downloaded, or the newest game is older than MAX_AGE days,
  * the newest date goes backwards, or games / players / listed players / honours shrink suspiciously.
Usage (from the repo root, after build_ratings.py): python -X utf8 data/scripts/check_update.py [--prev-ref HEAD]
"""
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("GO_OUT", "out"))
MAX_AGE = int(os.environ.get("MAX_AGE_DAYS", 10))
ref = sys.argv[sys.argv.index("--prev-ref") + 1] if "--prev-ref" in sys.argv else "HEAD"


def prev(name):
    r = subprocess.run(["git", "show", f"{ref}:out/{name}"], capture_output=True)
    return json.loads(r.stdout) if r.returncode == 0 else None


def titles(honors):
    """number of world titles in honors.json, whatever its nesting"""
    return json.dumps(honors, ensure_ascii=False).count('"date"') if honors else 0


def problems(new, old, crawl, today, h_new=0, h_old=0):
    bad = []
    if crawl.get("downloaded", 0) < 0.9 * max(1, crawl.get("fetched", 0)):
        bad.append(f"only {crawl.get('downloaded', 0)} of {crawl.get('fetched', 0)} pages were really downloaded")
    if not new.get("latest") or date.fromisoformat(new["latest"]) < today - timedelta(days=MAX_AGE):
        bad.append(f"newest game is {new.get('latest')}, more than {MAX_AGE} days old")
    if new.get("latest") and date.fromisoformat(new["latest"]) > today + timedelta(days=2):
        bad.append(f"newest game is in the future: {new['latest']}")
    if old:
        if new["latest"] < old["latest"]:
            bad.append(f"newest game went backwards: {old['latest']} -> {new['latest']}")
        for key, tol in (("games", 0.001), ("players", 0.02), ("listed", 0.10)):
            if new[key] < old[key] * (1 - tol):
                bad.append(f"{key} dropped: {old[key]} -> {new[key]}")
    if h_new < h_old:
        bad.append(f"honours dropped: {h_old} -> {h_new}")
    return bad


if __name__ == "__main__":
    new = json.loads((OUT / "meta.json").read_text(encoding="utf-8"))
    old = prev("meta.json")
    crawl = json.loads((ROOT / "raw" / "goratings" / "crawl_state.json").read_text(encoding="utf-8"))
    h = OUT / "honors.json"
    bad = problems(new, old, crawl, datetime.now(timezone.utc).date(),
                   titles(json.loads(h.read_text(encoding="utf-8")) if h.exists() else None), titles(prev("honors.json")))
    print(f"newest game {old and old['latest']} -> {new['latest']}, games {old and old['games']} -> {new['games']}, "
          f"listed {old and old['listed']} -> {new['listed']}, pages downloaded {crawl.get('downloaded')}/{crawl.get('fetched')}")
    # A sudden growth is usually the source adding old games (2026-12-19: +24,000, mostly Taiwanese events). Real, but worth a look.
    if old and new["games"] > old["games"] * 1.005 + 200:
        print(f"::warning::{new['games'] - old['games']} more games than last time: the source probably added older ones; rankings may move")
    for b in bad:
        print("::error::" + b)
    sys.exit(1 if bad else 0)
