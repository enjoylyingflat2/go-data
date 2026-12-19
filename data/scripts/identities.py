"""Resolve player IDs before counting GoRatings games."""
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MERGED = ROOT / "master/merged_ids.json"


def read(path, default=None):
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else default


def detect(players, previous, master):
    links = defaultdict(list)
    names = defaultdict(list)
    for pid, p in players.items():
        for url in set(p.get("links", [])):
            if url.startswith(("https://", "http://")):
                links[url].append(pid)
        if p.get("name_en"):
            names[p["name_en"].casefold()].append(pid)
    merged = dict(previous)
    review = []
    for url, ids in sorted(links.items()):
        if len(ids) < 2:
            continue
        births = {players[i].get("dob") for i in ids}
        numeric = [i for i in ids if i.isdecimal()]
        if len(births) == 1 and all(births) and len(numeric) == 1:
            keep = numeric[0]
            for old in set(ids) - {keep}:
                if old in merged and merged[old]["id"] != keep:
                    raise ValueError(f"Conflicting identity: {old}")
                merged.setdefault(old, dict(id=keep, profile=url, dob=players[keep]["dob"],
                                            slug=master.get(old, {}).get("slug"),
                                            target_slug=master.get(keep, {}).get("slug")))
        else:
            review.append(dict(profile=url, ids=sorted(ids)))
    for name, ids in names.items():
        candidates = {merged.get(i, {}).get("id", i) for i in ids}
        if len(candidates) > 1:
            review.append(dict(name=name, ids=sorted(candidates)))
    return merged, review


def canonical_players(players, merged):
    result = {i: dict(p) for i, p in players.items() if i not in merged}
    for old, m in merged.items():
        if old in players:
            p = result.setdefault(m["id"], {})
            for key, value in players[old].items():
                p.setdefault(key, value)
    return result


# These two URLs were assigned to unrelated pairs on the same day.
MISLINKED = {"https://open.cyberoro.com/gibo/201011/" + file
             for file in ("101112-league-kimju.sgf", "101124-asa-zhang.x.sgf")}


def deduplicate(rows, merged):
    ids = {i: m["id"] for i, m in merged.items()}
    linked, unlinked = {}, {}
    for day, b, w, win, url, rb, rw in rows:
        key = (day, ids.get(b, b), ids.get(w, w), win)
        if key[1] == key[2]:
            raise ValueError(f"Self game: {key}")
        if url in MISLINKED:
            url = None
        row = [*key, url, rb, rw]
        if not url:
            unlinked[key] = row
            continue
        old = linked.get(url)
        if old and old[1:4] != row[1:4]:
            raise ValueError(f"Inconsistent game record: {url} {old} {row}")
        if old and old[0] != day:
            stamp = re.search(r"/(\d{6})[-_]", url)
            if stamp and stamp[1] == old[0].replace("-", "")[2:]:
                continue
            if old[0] > day and not (stamp and stamp[1] == day.replace("-", "")[2:]):
                continue
        linked[url] = row
    # Opposite pages may omit a link. Distinct game URLs still count separately.
    for row in linked.values():
        unlinked.pop(tuple(row[:4]), None)
    return sorted([*linked.values(), *unlinked.values()], key=lambda g: g[0])


def prepare(players, rows, report_name="identity_report"):
    master = read(ROOT / "master/players_master.json", {}).get("players", {})
    merged, review = detect(players, read(MERGED, {}), master)
    for old, m in merged.items():
        aliases = m.setdefault("aliases", [])
        for name in [players.get(old, {}).get("name_en"), *(master.get(old, {}).get(k) for k in ("zh_tw", "zh_cn", "ja", "ko", "en"))]:
            if name and name not in aliases:
                aliases.append(name)
    games = deduplicate(rows, merged)
    MERGED.write_text(json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf8")
    report = dict(merged=sorted(merged), review=review, collapsed_rows=len(rows) - len(games))
    (ROOT / "work" / f"{report_name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print("identity review:", len(review), "merged:", len(merged), "removed:", report["collapsed_rows"])
    return canonical_players(players, merged), games


if __name__ == "__main__":
    work = ROOT / "work"
    ps, games = prepare(read(work / "players_raw.json"), read(work / "games.json"))
    for name, data in (("players_raw", ps), ("games", games)):
        (work / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
