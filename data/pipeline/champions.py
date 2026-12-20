"""Who won a title, read from the finals themselves.

Titles and the games of every final are written down and kept: the schedule only looks back two weeks, a seven-game match takes months. "wins" in events.json says how many games decide
each final; an event without that number is taken only when its final is a single game. Everything else is reported, never guessed.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

FINAL = re.compile(r"^(?:決賽|挑戰賽|挑戰手合|決賽七番棋|決賽五番棋|決賽三番棋)(?:\s*第\s*(\d+)\s*局)?$")


KEEP = ("date", "name", "tournament", "edition", "round", "tier", "status", "winner", "players")


def remember(games, kept):
    """The played games of finals: those written down before, with today's reading on top."""
    key = lambda g: (g["tournament"], g["edition"], g["date"], tuple(sorted(str(p["id"]) for p in g["players"])))
    found = {key(g): g for g in kept}
    for g in games:
        if FINAL.match(g.get("round") or "") and g.get("tournament") and g.get("edition") and len(g["players"]) == 2 and g["status"] != "scheduled":
            found[key(g)] = dict({k: g[k] for k in KEEP}, sources=[{"url": s["url"]} for s in g["sources"]])
    return [found[k] for k in sorted(found)]


def decide(games, wins, known, today):
    """games: what remember() returns; known: titles already written down. Returns (all titles, finals that need a look)."""
    titles = {(t["tournament"], t["edition"]): t for t in known}
    finals, doubt = defaultdict(list), []
    for g in games:
        m = FINAL.match(g.get("round") or "")
        if m and g.get("tournament") and g.get("edition") and len(g["players"]) == 2:
            finals[g["tournament"], g["edition"]].append((g["date"], int(m[1] or 0), g))
    for key, rows in finals.items():
        rows.sort(key=lambda r: r[:2])
        played = [g for _, _, g in rows if g["status"] == "finished" and g.get("winner")]
        if not played:
            continue
        note = dict(tournament=key[0], edition=key[1], name=played[-1]["name"], date=played[-1]["date"])
        ids = {p["id"] for g in played for p in g["players"]}
        numbered = any(n for _, n, _ in rows)
        need = wins.get(key[0]) or (None if numbered else 1)
        if len(ids) != 2 or None in ids or any(g["status"] == "review" for _, _, g in rows):
            doubt.append(dict(note, why="決賽的對局者或勝負不一致"))
            continue
        score = {i: sum(g["winner"] == i for g in played) for i in ids}
        champion = max(ids, key=lambda i: (score[i], i))
        if need is None or score[champion] > need or (score[champion] < need and played[-1]["date"] < (today - timedelta(days=45)).isoformat()):
            doubt.append(dict(note, why="不確定幾勝奪冠" if need is None else "決賽的盤數和賽制對不上"))
            continue
        if score[champion] < need:
            continue   # still being played
        names = {p["id"]: p["name"] for g in played for p in g["players"]}
        other = next(i for i in ids if i != champion)
        titles[key] = dict(note, champion_id=champion, champion=names[champion], runner_up_id=other, runner_up=names[other],
                           score=f"{score[champion]}:{score[other]}", tier=played[-1]["tier"],
                           sources=list(dict.fromkeys(s["url"] for g in reversed(played) for s in g["sources"]))[:3])
    return sorted(titles.values(), key=lambda t: (t["date"], t["tournament"])), doubt
