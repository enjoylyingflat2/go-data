"""Who won a title, read from the finals themselves.

The games of every final are written down and kept: the schedule only looks back two weeks, a seven-game match takes months. "wins" in events.json says how many games decide
each final; an event without that number is taken only when its final is a single game. Everything else is reported, never guessed.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

FINAL = re.compile(r"^(?:決賽|挑戰賽|挑戰手合|決賽七番棋|決賽五番棋|決賽三番棋)(?:\s*第\s*(\d+)\s*局)?$")


KEEP = ("date", "name", "tournament", "edition", "round", "tier", "status", "winner", "players")


def number(g):
    return int(FINAL.match(g["round"])[1] or 0)


def remember(games, kept):
    """The played games of finals: those written down before, with today's reading on top.
    A numbered game is the same game after it was moved to another day, so its latest reading replaces the old one."""
    key = lambda g: (g["tournament"], g["edition"], number(g) or g["date"])
    found = {key(g): g for g in kept}
    for g in sorted(games, key=lambda g: g["date"]):
        if FINAL.match(g.get("round") or "") and g.get("tournament") and g.get("edition") and len(g["players"]) == 2 and g["status"] != "scheduled":
            found[key(g)] = dict({k: g[k] for k in KEEP}, sources=[{"url": s["url"]} for s in g["sources"]])
    return sorted(found.values(), key=lambda g: (g["tournament"], g["edition"], g["date"], g["round"]))


def decide(games, wins, today):
    """games: what remember() returns. Returns (titles, finals that need a look). Nothing else is remembered, so a corrected result corrects the title."""
    titles, finals, doubt = [], defaultdict(list), []
    for g in games:
        finals[g["tournament"], g["edition"]].append(g)
    for key, rows in finals.items():
        rows.sort(key=lambda g: (g["date"], number(g)))
        played = [g for g in rows if g["status"] == "finished" and g.get("winner")]
        if not played:
            continue
        note = dict(tournament=key[0], edition=key[1], name=played[-1]["name"], date=played[-1]["date"])
        ids = {p["id"] for g in rows for p in g["players"]}
        if len(ids) != 2 or None in ids or len(played) != len(rows) or not {g["winner"] for g in played} <= ids:
            doubt.append(dict(note, why="決賽的對局者或勝負不一致"))
            continue
        series = len(rows) > 1 or any(number(g) or "番棋" in g["round"] for g in rows)
        need = wins.get(key[0]) or (None if series else 1)
        score = sorted(((sum(g["winner"] == i for g in played), i) for i in ids), reverse=True)
        (most, champion), (other_wins, other) = score
        old = played[-1]["date"] < (today - timedelta(days=45)).isoformat()
        if need is None or most > need or other_wins >= need or (most == need and played[-1]["winner"] != champion) or (most < need and old):
            doubt.append(dict(note, why="不確定幾勝奪冠" if need is None else "決賽的盤數和賽制對不上"))
        elif most == need:
            names = {p["id"]: p["name"] for g in played for p in g["players"]}
            titles.append(dict(note, champion_id=champion, champion=names[champion], runner_up_id=other, runner_up=names[other], score=f"{most}:{other_wins}",
                               tier=played[-1]["tier"], sources=list(dict.fromkeys(s["url"] for g in reversed(played) for s in g["sources"]))[:3]))
    return sorted(titles, key=lambda t: (t["date"], t["tournament"])), doubt
