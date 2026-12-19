"""Reconcile observations without choosing a winner by source priority."""
import re
from collections import Counter, defaultdict
from datetime import timedelta

from registry import dump


def key_for(day, pair):
    return day, tuple(sorted(pair))


def facts(row, pair):
    return dict(black=pair[row["black"]] if row["black"] is not None else None,
                winner=pair[row["winner"]] if row["winner"] is not None else None,
                margin=row["margin"] or None)


def reference(db, row):
    cur = db.execute("INSERT INTO observations(source,url,fetched_at,raw) VALUES(?,?,?,?)",
                     (row["source"], row["url"], row["fetched_at"], dump(row)))
    return cur.lastrowid, {k: row[k] for k in ("source", "url", "fetched_at")}


def bases_order(bases, stage):
    return next(i for i, b in enumerate(bases) if b["_stage"] == stage)


def drop_filled_slots(groups):
    """An announced but unnamed game disappears once another source names a game of that event and day."""
    named = defaultdict(list)
    for key, items in groups.items():
        if key[3]:
            named[key[:2]].append({b["_source"] for *_, b in items if b})
    for k, games in named.items():
        slots = sorted(key for key in groups if not key[3] and key[:2] == k)
        for key in slots:
            source = groups[key][0][3]["_source"]
            fresh = next((g for g in games if source not in g), None)
            if fresh is not None:
                games.remove(fresh)
                del groups[key]


def reconcile(db, reg, rows, ratings, today):
    lo, hi = [(today + timedelta(days=d)).isoformat() for d in (-14, 60)]
    groups = defaultdict(list)
    by_pair = defaultdict(set)
    windows, issues, conflicts = [], [], []
    resolved = [(row, *reg.resolve(row)) for row in rows]
    # Sources word the same round differently (32強 / 1回戦 / 32강). Two players meet once a day in one event, so the pair
    # identifies the game; only when a single source lists them twice that day does the round decide.
    often = Counter((row["source"], tid, row["date"], tuple(sorted(pair))) for row, tid, pair, missing in resolved
                    if not missing and all(pair) and not row["end"])
    twice = {k[1:] for k, n in often.items() if n > 1}
    for row, tid, pair, missing in resolved:
        ref, origin = reference(db, row)
        if missing:
            for m in missing:
                db.execute("INSERT INTO unmatched VALUES (?,?,?,?)", (ref, m["kind"], m["name"], dump(m["candidates"])))
                if lo <= (row["end"] or row["date"]) and row["date"] <= hi:
                    issues.append(dict(**origin, date=row["date"], **m))
            continue
        eid, number, site_id, stage = reg.event_info(tid, row)
        db.execute("INSERT OR IGNORE INTO editions VALUES(?,?,?,?)", (eid, tid, number, site_id))
        name, tier = reg.events[tid]
        base = dict(date=row["date"], tournament=tid, name=name, tier=tier, edition=number,
                    event_id=site_id or eid, round=stage)
        if row["end"]:
            db.execute("INSERT INTO windows VALUES(?,?,?,?,?)", (eid, row["date"], row["end"], stage, ref))
            if row["end"] >= lo and row["date"] <= hi:
                windows.append(dict(**base, end=row["end"], time=row.get("time"), sources=[origin]))
            continue
        if all(pair):
            who = tuple(sorted(pair))
            key = (tid, row["date"], stage if (tid, row["date"], who) in twice else "", who, 0)
        else:
            key = (tid, row["date"], stage, (), row["slot"])
        base.update(_eid=eid, _stage=stage, _time=row.get("time"), _moves=row.get("moves"), _source=row["source"])
        if all(pair):
            by_pair[key_for(row["date"], pair)].add(key)
        groups[key].append((ref, origin, facts(row, pair), base))

    drop_filled_slots(groups)
    checked = 0
    ambiguous = 0
    for r in ratings:
        key = key_for(r["date"], r["pair"])
        choices = by_pair.get(key, ())
        if not choices:
            continue
        if len(choices) != 1:
            ambiguous += 1
            continue
        game = next(iter(choices))
        ref, origin = reference(db, r)
        groups[game].append((ref, origin, facts(r, r["pair"]), None))
        checked += 1

    games = []
    for key, items in sorted(groups.items()):
        tid, day, _, pair, slot = key
        gid = dump(key)
        bases = [b for *_, b in items if b]
        pick = next((b for b in bases if b["edition"]), bases[0])
        stage = max((b["_stage"] for b in bases), key=lambda s: (bool(re.search("局", s)), bool(s), -bases_order(bases, s)))
        eid = pick["_eid"]
        base = {k: v for k, v in pick.items() if not k.startswith("_")} | {"round": stage}
        base["time"] = next((b["_time"] for b in bases if b["_time"]), None)
        base["moves"] = next((b["_moves"] for b in bases if b["_moves"]), None)
        claims = [dict(**origin, **claim) for _, origin, claim, _ in items]
        values = {k: {c[k] for c in claims if c[k]} for k in ("black", "winner", "margin")}
        disputed = [k for k, v in values.items() if len(v) > 1]
        black, winner, margin = [next(iter(v)) if len(v) == 1 else None for v in values.values()]
        if disputed:
            detail = dict(**base, fields=disputed, players=[reg.players[p] for p in pair], claims=claims)
            if lo <= day <= hi:
                conflicts.append(detail)
            winner = margin = None
        first, second = pair or (None, None)
        white = (second if black == first else first) if black else None
        if black:
            first, second = black, white
        status = "review" if disputed else "finished" if winner else "scheduled"
        result = None
        if winner and black:
            result = ("B+" if winner == black else "W+") + (margin or "")
        elif winner:
            result = reg.players[winner] + (" 不戰勝" if margin == "F" else " 勝")
        db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (gid, day, eid, stage, first, second, black, white, winner, result, status))
        if disputed:
            db.execute("INSERT INTO conflicts VALUES(?,?)", (gid, dump(detail)))
        db.executemany("UPDATE observations SET game=? WHERE id=?", [(gid, ref) for ref, *_ in items])
        if lo <= day <= hi:
            sources = [dict(zip(("source", "url", "fetched_at"), s)) for s in sorted({
                (o["source"], o["url"], o["fetched_at"]) for _, o, _, _ in items})]
            games.append(dict(**base, players=[dict(id=p, name=reg.players[p]) for p in (first, second) if p],
                              black=black, white=white, winner=winner, result=result, status=status,
                              sources=sources, updated=max(s["fetched_at"] for s in sources)))
    games.sort(key=lambda g: (g["date"], ["S", "A+", "A", "B", "C"].index(g["tier"]), g["event_id"], g["time"] or "", g["round"]))
    return dict(games=games, windows=windows, start=lo, end=hi), issues, conflicts, checked, ambiguous
