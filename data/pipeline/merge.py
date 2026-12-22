"""Reconcile observations without choosing a winner by source priority."""
import re
from collections import Counter, defaultdict
from datetime import timedelta

from registry import dump, player_name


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


def size(stage):
    """16強 -> 16, 八強 -> 8; 0 when the round is not a knock-out size."""
    m = re.fullmatch(r"(\d+|八|四)強", stage or "")
    return {"八": 8, "四": 4}.get(m[1]) or int(m[1]) if m else 0


def drop_filled_slots(groups):
    """Fill one slot in the same edition, day and round."""
    named = defaultdict(list)
    for key, items in groups.items():
        stages = {b["_stage"] for *_, b in items if b}
        if key[3] and len(stages) == 1:
            named[(*key[:2], next(iter(stages)))].append({b["_source"] for *_, b in items if b})
    for k, games in named.items():
        slots = sorted(key for key in groups if not key[3] and key[:3] == k)
        # a seat labelled with an earlier round of the same event and day is a slip of the source: the last 32 are over once the 16 play
        slots += sorted(key for key in groups if not key[3] and key[:2] == k[:2] and size(key[2]) > size(k[2]) > 0)
        for key in slots:
            source = groups[key][0][3]["_source"]
            fresh = next((g for g in games if source not in g), None)
            if fresh is not None:
                games.remove(fresh)
                del groups[key]


def moved(old, new):
    """Another day, same pair and round: a postponed game, or a corrected date. Never the next game of a best-of-three."""
    if old.get("winner") is None:
        return True
    same = ("winner", "black", "margin", "moves")
    return bool(old.get("moves")) and all(old.get(k) == new.get(k) for k in same)


def current(rows, reg):
    """Keep the latest version per source, preserving rematches in one snapshot."""
    groups = defaultdict(list)
    sessions = defaultdict(list)
    for row in sorted(rows, key=lambda r: r.get("last_seen", r["fetched_at"])):
        if row.get("end") and row.get("time"):
            key = row["source"], row["event"], row["edition"], row["date"], row["round"]
            sessions[key].append(row)
            continue
        if not any(row["pair"]) or row.get("end"):
            yield row
            continue
        if row["source"] == "goratings":
            pair = [reg.ids.get(i, i) for i in row["pair"]]
            eid, stage = row["date"], ""
            row = dict(row, pair=pair)
        else:
            tid, ids, _ = reg.resolve(row)
            eid, _, _, stage = reg.event_info(tid, row)
            eid = eid if tid else row["event"]
            pair = [i or player_name(n) for i, n in zip(ids, row["pair"])]
        versions = groups[row["source"], eid, tuple(sorted(pair))]
        stamp = row.get("last_seen", row["fetched_at"])
        matches = [v for v in versions if v[0] != stamp and (
            v[1] == row["date"] or (stage and v[2] == stage and not re.search("預選|循環", stage) and moved(v[3], row)))]
        exact = [v for v in matches if v[1:3] == (row["date"], stage)]
        if len(exact or matches) == 1:
            versions.remove((exact or matches)[0])
        versions.append((stamp, row["date"], stage, row))
    for slots in sessions.values():
        last = slots[-1].get("last_seen", slots[-1]["fetched_at"])
        yield from (r for r in slots if r.get("last_seen", r["fetched_at"]) == last)
    for versions in groups.values():
        for *_, row in versions:
            yield row


def reconcile(db, reg, rows, ratings, today):
    lo, hi = [(today + timedelta(days=d)).isoformat() for d in (-14, 60)]
    groups = defaultdict(list)
    by_pair = defaultdict(set)
    windows, issues, conflicts = [], [], []
    resolved = []
    anchors = defaultdict(lambda: defaultdict(set))
    opponents = defaultdict(set)
    often = defaultdict(set)
    for row in current(rows, reg):
        tid, pair, missing = reg.resolve(row)
        ref, origin = reference(db, row)
        for m in missing:
            db.execute("INSERT INTO unmatched VALUES (?,?,?,?)", (ref, m["kind"], m["name"], dump(m["candidates"])))
            if lo <= (row["end"] or row["date"]) and row["date"] <= hi:
                issues.append(dict(**origin, date=row["date"], **m))
        if not tid or any(m["kind"] == "pair" for m in missing):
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
        base.update(_eid=eid, _stage=stage, _time=row.get("time"), _moves=row.get("moves"), _source=row["source"])
        if all(pair):
            # one source may tell a game more than once (the pairing, then the result, then a summary): only a different round or length is another game
            often[row["source"], eid, row["date"], tuple(sorted(pair)), row["winner"] is None].add((stage, row.get("moves")))
        for i, pid in enumerate(pair):
            if pid:
                anchor = eid, row["date"], stage, pid
                anchors[anchor][row["source"]].add(player_name(row["pair"][1-i]))
                if pair[1-i]:
                    opponents[anchor].add(pair[1-i])
        resolved.append((row, pair, ref, origin, base))

    twice = {k[1:4] for k, told in often.items() if len(told) > 1}
    unknown = defaultdict(list)
    for row, pair, ref, origin, base in resolved:
        eid, day, stage = base["_eid"], row["date"], base["round"]
        if any(row["pair"]) and not all(pair):
            known = next(filter(bool, pair), None)
            counts = anchors[eid, day, stage, known]
            for i, pid in enumerate(pair):
                if pid:
                    continue
                raw = player_name(row["pair"][i]) or "待確認"
                tag = known if known and max(map(len, counts.values())) == 1 else raw
                candidates = opponents[eid, day, stage, known]
                if known and tag == known and len(candidates) == 1:
                    token = next(iter(candidates))
                else:
                    token = "?" + dump([eid, day, stage, tag])
                if raw not in unknown[token]:
                    unknown[token].append(raw)
                pair[i] = token
        who = tuple(sorted(pair)) if all(pair) else ()
        key = (eid, day, stage if not who or (eid, day, who) in twice else "", who, row["slot"])
        if who and all(p in reg.players for p in who):
            by_pair[key_for(day, pair)].add(key)
        groups[key].append((ref, origin, facts(row, pair), base))

    def display(p):
        if p in reg.players:
            return reg.players[p]
        readable = [n for n in unknown[p] if not re.search("[가-힣]", n)]   # a Korean spelling only when there is no other
        return "／".join(readable or unknown[p])

    def confirmed(p):
        return p if p in reg.players else None

    drop_filled_slots(groups)
    checked = 0
    ambiguous = 0
    for r in current(ratings, reg):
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
        eid, day, _, pair, slot = key
        gid = dump(key)
        bases = [b for *_, b in items if b]
        pick = next((b for b in bases if b["edition"]), bases[0])
        stage = max((b["_stage"] for b in bases), key=lambda s: (bool(re.search("局", s)), bool(s), -bases_order(bases, s)))
        eid = pick["_eid"]
        base = {k: v for k, v in pick.items() if not k.startswith("_")} | {"round": stage}
        base["time"] = next((b["_time"] for b in bases if b["_time"]), None)
        base["moves"] = next((b["_moves"] for b in bases if b["_moves"]), None)
        claims = [dict(**origin, **claim, moves=b["_moves"] if b else None, time=b["_time"] if b else None,
                       round=b["_stage"] if b else None) for _, origin, claim, b in items]
        values = {k: {c[k] for c in claims if c[k]} for k in ("black", "winner", "margin")}
        disputed = [k for k, v in values.items() if len(v) > 1]
        unsettled = bool(disputed)      # who won is in doubt; a different move count, round or hour is only noted
        black, winner, margin = [next(iter(v)) if len(v) == 1 else None for v in values.values()]
        for field in ("moves", "round", "time"):
            if len({c[field] for c in claims if c[field]}) > 1:
                disputed.append(field)
                base[field] = "輪次待確認" if field == "round" else None
        sessions = {w["round"] for w in windows if w.get("time") and w["date"] == day == w["end"]
                    and w["event_id"] == base["event_id"] and w["edition"] == base["edition"]}
        if sessions and stage and stage not in sessions:
            # An empty seat has nothing but the round: the organiser's only round of that day is the right one.
            base["round"] = next(iter(sessions)) if not pair and len(sessions) == 1 else "輪次待確認"
        if disputed:
            detail = dict(**base, fields=disputed, players=[display(p) for p in pair], claims=claims)
            if lo <= day <= hi:
                conflicts.append(detail)
        if unsettled:
            winner = margin = None
        first, second = pair or (None, None)
        white = (second if black == first else first) if black else None
        if black:
            first, second = black, white
        status = "review" if unsettled else "finished" if winner else "scheduled"
        result = None
        if winner and black:
            result = ("B+" if winner == black else "W+") + (margin or "")
        elif winner:
            result = display(winner) + (" 不戰勝" if margin == "F" else " 勝")
        seats = [dict(id=confirmed(p), name=display(p), **({"source_names": unknown[p]} if p in unknown else {}))
                 for p in (first, second) if p]
        first, second, black, white, winner = map(confirmed, (first, second, black, white, winner))
        db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (gid, day, eid, stage, first, second, black, white, winner, result, status))
        if disputed:
            db.execute("INSERT INTO conflicts VALUES(?,?)", (gid, dump(detail)))
        db.executemany("UPDATE observations SET game=? WHERE id=?", [(gid, ref) for ref, *_ in items])
        if lo <= day <= hi:
            sources = [dict(zip(("source", "url", "fetched_at"), s)) for s in sorted({
                (o["source"], o["url"], o["fetched_at"]) for _, o, _, _ in items})]
            games.append(dict(**base, players=seats,
                              black=black, white=white, winner=winner, result=result, status=status,
                              sources=sources, updated=max(s["fetched_at"] for s in sources)))
    games.sort(key=lambda g: (g["date"], ["S", "A+", "A", "B", "C"].index(g["tier"]), g["event_id"], g["time"] or "", g["round"]))
    return dict(games=games, windows=windows, start=lo, end=hi), issues, conflicts, checked, ambiguous
