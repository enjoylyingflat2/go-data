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
from identities import read, detect, MERGED

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("GO_OUT", "out"))
MAX_AGE = int(os.environ.get("MAX_AGE_DAYS", 10))
ref = sys.argv[sys.argv.index("--prev-ref") + 1] if "--prev-ref" in sys.argv else "HEAD"


def prev(name):
    r = subprocess.run(["git", "show", f"{ref}:out/{name}"], capture_output=True)
    return json.loads(r.stdout) if r.returncode == 0 else None


GROWTH = 1.25               # more than this in one day is a broken build, not added history
MISSING_SHARE = 0.01        # pages that may fail in one run
SHARED_KIFU = 10            # games that may share an SGF address with another game (mistakes in the source)


def titles(honors):
    """number of world titles in honors.json, whatever its nesting"""
    return json.dumps(honors, ensure_ascii=False).count('"date"') if honors else 0


def integrity(games, players, merged):
    seen = set()
    bad, shared = [], []
    for day, b, w, winner, url, *_ in games:
        if url and url in seen:
            shared.append(url)
        if url:
            seen.add(url)
        if b in merged or w in merged or b == w:
            bad.append(f"unresolved IDs: {day} {b} {w}")
    for url in shared:
        print(f"::warning::two games share {url}")
    if len(shared) > SHARED_KIFU:
        bad.append(f"duplicate kifu: {len(shared)}")
    found, review = detect(players, {}, {})
    if found or players.keys() & merged.keys():
        bad.append("duplicate player identities")
    for item in review:
        if "profile" in item:
            birthdays = [players[i].get("dob") for i in item["ids"] if players[i].get("dob")]
            if len(birthdays) != len(set(birthdays)):
                bad.append(f"duplicate profile and birth date: {item}")
    return bad


def problems(new, old, crawl, today, h_new=0, h_old=0, baseline=None):
    bad = []
    # A page or two out of 1,900 fails now and then: last time's copy is used, and the opponents' pages list the same games.
    success = set(crawl.get("success_ids", []))
    allowed = MISSING_SHARE * (crawl.get("known") or 0)
    absent = max((crawl.get("known") or 0) - len(success), len(crawl.get("failed_ids", [])), crawl.get("failed", 0),
                 crawl.get("missing", 0), len(crawl.get("reused_ids", [])))
    if not success or absent > allowed:
        bad.append(f"incomplete player downloads: {absent} of {crawl.get('known')} missing")
    if len(crawl.get("lost_ids", [])) > allowed:
        bad.append(f"previously downloaded pages missing: {crawl['lost_ids'][:10]}")
    if crawl.get("downloaded", 0) < 0.9 * max(1, crawl.get("fetched", 0)):
        bad.append(f"only {crawl.get('downloaded', 0)} of {crawl.get('fetched', 0)} pages were really downloaded")
    if not new.get("latest") or date.fromisoformat(new["latest"]) < today - timedelta(days=MAX_AGE):
        bad.append(f"newest game is {new.get('latest')}, more than {MAX_AGE} days old")
    if new.get("latest") and date.fromisoformat(new["latest"]) > today + timedelta(days=2):
        bad.append(f"newest game is in the future: {new['latest']}")
    approved = False
    if baseline:
        try:
            approved = bool(baseline["reason"].strip()) and (
                date.fromisoformat(baseline["date"]) <= today <= date.fromisoformat(baseline["expires"]))
        except (KeyError, ValueError):
            bad.append("invalid baseline dates or reason")
    if old:
        if new.get("latest", "") < old["latest"]:
            bad.append(f"newest game went backwards: {old['latest']} -> {new['latest']}")
        for key, tol in (("games", 0.001), ("players", 0.02), ("listed", 0.10)):
            start = old[key]
            if approved and baseline.get("from", {}).get(key) == start:
                start = baseline["to"].get(key, start)
            if new[key] > start * 1.005 + 200:     # the source adds old games now and then (2026-12-19: +24,000); real, worth a look
                print(f"::warning::{key} grew: {start} -> {new[key]}")
            if new[key] < start * (1 - tol) or new[key] > start * GROWTH + 200:
                bad.append(f"{key} outside baseline: {start} -> {new[key]}")
    if h_new < h_old:
        bad.append(f"honours dropped: {h_old} -> {h_new}")
    return bad


if __name__ == "__main__":
    new = json.loads((OUT / "meta.json").read_text(encoding="utf-8"))
    old = prev("meta.json")
    crawl = json.loads((ROOT / "raw" / "goratings" / "crawl_state.json").read_text(encoding="utf-8"))
    h = OUT / "honors.json"
    bad = problems(new, old, crawl, datetime.now(timezone.utc).date(),
                   titles(json.loads(h.read_text(encoding="utf-8")) if h.exists() else None), titles(prev("honors.json")), read(ROOT / "master/update_baseline.json"))
    bad += integrity(read(ROOT / "work/games.json"), read(ROOT / "work/players_raw.json"), read(MERGED, {}))
    published = read(OUT / "players.json")
    ids = [p["id"] for p in published]
    if len(ids) != len(set(ids)) or set(ids) & read(MERGED, {}).keys():
        bad.append("duplicate or retired player ID in output")
    print(f"newest game {old and old['latest']} -> {new['latest']}, games {old and old['games']} -> {new['games']}, "
          f"listed {old and old['listed']} -> {new['listed']}, pages downloaded {crawl.get('downloaded')}/{crawl.get('fetched')}")
    for b in bad:
        print("::error::" + b)
    sys.exit(1 if bad else 0)
