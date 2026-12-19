"""Reconcile observations without choosing a winner by source priority."""
from collections import defaultdict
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


def reconcile(db, reg, rows, ratings, today):
    lo, hi = [(today + timedelta(days=d)).isoformat() for d in (-14, 60)]
    groups = defaultdict(list)
    by_pair = defaultdict(set)
    windows, issues, conflicts = [], [], []
    for row in rows:
        ref, origin = reference(db, row)
        tid, pair, missing = reg.resolve(row)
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
                windows.append(dict(**base, end=row["end"], sources=[origin]))
            continue
        key = (eid, row["date"], stage, tuple(sorted(pair)) if all(pair) else (), row["slot"])
        if all(pair):
            by_pair[key_for(row["date"], pair)].add(key)
        groups[key].append((ref, origin, facts(row, pair), base))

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
        eid, day, stage, pair, slot = key
        gid = dump(key)
        base = items[0][3]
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
    games.sort(key=lambda g: (g["date"], ["S", "A", "A+", "B", "C"].index(g["tier"]), g["event_id"], g["round"]))
    return dict(games=games, windows=windows, start=lo, end=hi), issues, conflicts, checked, ambiguous
