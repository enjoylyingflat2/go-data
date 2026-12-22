"""Daily schedule import. Run from any directory with Python 3.12+."""
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import champions
import cyberoro
import fox_monthly
import fox_news
import goratings
import haifong
import kba
import nihonkiin
from common import Reader
from merge import current, key_for, reconcile
from registry import HERE, ROOT, Registry, dump, player_name

SOURCES = {"nihonkiin": nihonkiin, "haifong": haifong, "fox_monthly": fox_monthly, "fox_news": fox_news, "kba": kba, "cyberoro": cyberoro}
QUIET = {"cyberoro"}   # reads reports of big matches: a week without one is no fault
LIMITS = {"cyberoro": 7, "kba": 7, "nihonkiin": 8, "haifong": 14, "fox_monthly": 7, "fox_news": 10, "goratings": 5}
TAIPEI = timezone(timedelta(hours=8))


def load_lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s] if path.exists() else []


def write(path, lines):
    content = ("\n".join(lines) + "\n").encode()
    if not path.exists() or path.read_bytes() != content:
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(content)
        tmp.replace(path)


def collect(adapter, reader, today):
    rows, errors = [], []
    try:
        for url, page in adapter.fetch(reader):
            if page is None:
                errors.append(f"無法開啟網頁 {url}")
                continue
            try:
                batch = [dict(r, url=url, source=adapter.__name__) for r in adapter.parse(page, today)]
                rows.extend(batch)
            except Exception:
                errors.append(f"無法讀取比賽欄位，請查看原文 {url}")
    except Exception:
        errors.append("未能讀取來源網頁，請檢查網站是否可開啟。")
    return rows, errors


def assess(source, today, at, previous, count, latest, unmatched, problems, progress=None):
    limit = LIMITS[source]
    last = previous.get("last_success")
    ratio = unmatched / max(count, 1)
    base = previous.get("baseline", {})
    if source in QUIET and not problems:   # the site was read; how many lists it carries this week says nothing
        progress, base = today.isoformat(), {"count": 0, "ratio": 1}
    elif not count:
        problems.append("本次沒有讀到資料，保留上次紀錄。")
    if count and count < base.get("count", 0) * 0.5:
        problems.append(f"筆數從 {base['count']} 降到 {count}，不到上次的一半。")
    if count and ratio > base.get("ratio", ratio) + 0.2:
        problems.append("無法確認的比例比上次增加超過 20 個百分點。")
    if source not in QUIET and latest and previous.get("latest") and latest < previous["latest"]:
        problems.append("最新日期比上次早，請確認來源是否還在更新。")
    latest = max(latest or "", previous.get("latest") or "") or None
    if not problems:
        last = at
        base = {"count": count, "ratio": ratio}
    progress = progress or previous.get("progress") or latest
    age = (today - date.fromisoformat(progress)).days if progress else None
    if age is not None and age > limit:
        problems.append(f"資料已超過 {limit} 天沒有新進度。")
    if unmatched:
        problems.append(f"{unmatched} 筆棋手或賽事名稱待確認。")
    since_failure = None if count or last == at else previous.get("since_failure") or at
    failed_days = (today - date.fromisoformat(since_failure[:10])).days if since_failure else 0
    stale = (age is not None and age > limit) or failed_days > limit
    severe = (source == "nihonkiin" and (not count or stale)) or (age is not None and age > 2 * limit) or failed_days > limit
    if failed_days > limit:
        problems.append("已超過預定更新時間。")
    return dict(count=count, latest=latest, last_success=last, unmatched=unmatched, problems=problems,
                age_days=age, progress=progress, since_failure=since_failure,
                stale_days=limit, status="stale" if stale else "error" if not count and last != at else "warning" if problems else "ok",
                baseline=base, severe=bool(severe))


def identity(row):
    return dump({k: v for k, v in row.items() if k not in ("fetched_at", "last_seen")})


def refresh_age(source, prior, today):
    info = dict(prior, problems=list(prior.get("problems", [])))
    progress = prior.get("progress") or prior.get("latest")
    limit = LIMITS[source]
    age = (today - date.fromisoformat(progress)).days if progress else None
    last = prior.get("last_success")
    elapsed = (today - date.fromisoformat(last[:10])).days if last else None
    info.update(age_days=age, stale_days=limit)
    gap = max(age or 0, elapsed or 0)
    if gap > limit:
        info.update(status="stale", severe=info.get("severe", False) or gap > limit * 2 or source == "nihonkiin")
        msg = f"資料已超過 {limit} 天沒有新進度。"
        if msg not in info["problems"]:
            info["problems"].append(msg)
    return info


def refresh_slots(reg, previous, valid, today, problems):
    def key(row):
        tid = reg.resolve(row)[0]
        eid, _, _, stage = reg.event_info(tid, row)
        return row["date"], eid if tid else row["event"], stage

    current = Counter(key(r) for r in valid)
    prior = Counter(key(r) for r in previous)
    slots = {key(r) for r in previous if r["slot"]}
    for day, event, stage in sorted(k for k in slots if k[0] >= today.isoformat() and current[k] < prior[k]):
        problems.append(f"{day} {event} {stage} 對局不完整，保留上次名額。")
    if problems:
        return []
    seen = {identity(r) for r in valid}
    return [r for r in previous if r["slot"] and current[key(r)] >= prior[key(r)] > 0 and identity(r) not in seen]


def overdue_results(games, today):
    # A healthy HTTP feed can still leave a whole world championship round without scores.
    grouped = defaultdict(list)
    for g in games:
        age = (today - date.fromisoformat(g["date"])).days
        if g["tier"] == "S" and age >= 2:
            grouped[(g["date"], g["event_id"], g["round"])].append(g)
    overdue = []
    for (day, event, stage), group in grouped.items():
        pending = [g for g in group if g["status"] == "scheduled"]
        if pending:
            overdue.append(dict(date=day, event_id=event, name=group[0]["name"], round=stage,
                                count=len(pending), severe=len(pending) == len(group)
                                and (today - date.fromisoformat(day)).days >= 3))
    return overdue


def persist_db(db, history, state):
    db.executemany("INSERT INTO runs VALUES(?,?,?)", [(h["at"], h["status"], dump(h)) for h in history])
    db.commit()
    with sqlite3.connect(state / "schedule.sqlite") as target:
        db.backup(target)
    target.close()
    db.close()


def rebuild(state):
    history = load_lines(state / "runs.jsonl")
    if not history:
        raise ValueError("Missing run history")
    db = sqlite3.connect(":memory:")
    db.executescript((HERE / "schema.sql").read_text(encoding="utf8"))
    rows, ratings = split(load_lines(state / "observations.jsonl"))
    reconcile(db, Registry(db), rows, ratings, date.fromisoformat(history[-1]["at"][:10]))
    persist_db(db, history, state)


def split(observations):
    rows, ratings = [], []
    for row in observations:
        (ratings if row["source"] == "goratings" else rows).append(row)
    return sorted(rows, key=lambda r: (r["date"], r["source"], identity(r))), sorted(ratings, key=identity)


def run(samples=None, at=None, state=HERE / "state", out=ROOT / "out", intraday=False):
    at = at or ("2026-12-19T18:03:00+08:00" if samples else datetime.now(TAIPEI).isoformat(timespec="seconds"))
    today = date.fromisoformat(at[:10])
    since = (today - timedelta(days=90)).isoformat()
    state.mkdir(exist_ok=True, parents=True)
    out.mkdir(exist_ok=True, parents=True)
    history = load_lines(state / "runs.jsonl")
    if history and not samples and history[-1].get("offline"):
        history = []
    if history and samples and not history[-1].get("offline"):
        raise ValueError("Use separate --state and --out paths for replay over live data.")
    if history and history[-1]["at"] > at:
        raise ValueError("State is newer than the selected run. Use a separate --state and --out for replay.")
    history = [h for h in history if since <= h["at"] < at]
    prior = history[-1]["sources"] if history else {}
    saved = {identity(r): r for r in (load_lines(state / "observations.jsonl") if history else [])
             if (r.get("end") or r["date"]) >= since and r["fetched_at"] < at}
    reader = Reader(samples)
    db = sqlite3.connect(":memory:")
    db.executescript((HERE / "schema.sql").read_text(encoding="utf8"))
    reg = Registry(db)
    metrics = {}

    def retain(rows):
        if not rows:
            return
        for row in rows:
            key = identity(row)
            if key not in saved:
                saved[key] = dict(**row, fetched_at=at)
            elif any(row["pair"]) or row.get("time"):
                saved[key]["last_seen"] = at

    def confirmed(rows):
        """A result told in a news sentence may be an old game the reporter recalls. Take it only for a game already known for that day."""
        key = lambda r, ids: (r["date"], frozenset(i or player_name(n) for i, n in zip(ids, r["pair"])))
        games = {}
        for r in [*saved.values(), *(r for r in rows if not r.get("told"))]:
            if r["source"] != "goratings" and all(r["pair"]):
                tid, ids, _ = reg.resolve(r)
                if tid:
                    games.setdefault(key(r, ids), (reg.event_info(tid, r)[3], tid))
        scored = set()
        for r in sorted(rows, key=lambda r: r["winner"] is None):   # results first: they replace the pairing in the same batch
            if r.get("back"):
                r = dated(r, games, key)
                if not r:
                    continue
                scored.add(key(r, reg.resolve(r)[1]))
            elif r.get("told"):
                known = games.get(key(r, reg.resolve(r)[1]))
                if not known:
                    continue
                r = dict({k: v for k, v in r.items() if k != "told"}, round=known[0])
            elif r["source"] in QUIET and r["winner"] is None and key(r, reg.resolve(r)[1]) in scored:
                continue
            yield r

    def dated(r, games, key):
        """A result from a list without dates: the day of the game both are known to play in that event, up to `back` days before the report."""
        tid, ids, _ = reg.resolve(r)
        told = date.fromisoformat(r["date"])
        row = {k: v for k, v in r.items() if k not in ("told", "back", "today")}
        for n in range(r["back"] + 1):
            on = dict(row, date=(told - timedelta(days=n)).isoformat())
            known = games.get(key(on, ids))
            if known and known[1] == tid:
                return on
        # nobody announced the game: it is of the day only when the report says so and both players are known for sure
        return row if r["today"] and tid and all(ids) else None

    for source, adapter in SOURCES.items():
        rows, problems = collect(adapter, reader, today)
        rows = list(confirmed(rows))
        valid = []
        for r in rows:
            start = date.fromisoformat(r["date"])
            end = date.fromisoformat(r["end"]) if r["end"] else start
            if (end < start or start.isoformat() < since or (end - today).days > 90
                    or (r["winner"] is not None and start > today)):
                problems.append(f"日期異常，略過 {r['date']} 的資料。")
            else:
                valid.append(r)
        resolved = [reg.resolve(row) for row in valid]
        missing = sum(bool(issues) for _, _, issues in resolved)
        latest = max((r["end"] or r["date"] for r in valid), default=None)
        progress = latest
        if source in ("nihonkiin", "kba"):
            progress = max((r["date"] for r in valid if r["winner"] is not None), default=None)
            if valid and not progress:
                problems.append("只讀到預告，沒有讀到任何賽果。")
        if source == "nihonkiin":
            previous = list(current([r for r in saved.values() if r["source"] == source], reg))
            remove = refresh_slots(reg, previous, valid, today, problems)
        metrics[source] = assess(source, today, at, prior.get(source, {}), len(valid), latest,
                                 missing, sorted(set(problems)), progress)
        metrics[source].update(player_names=sum(bool(n) for r in valid for n in r["pair"]),
                               matched_players=sum(bool(pid) for _, pair, _ in resolved for pid in pair),
                               matched_events=sum(bool(tid) for tid, _, _ in resolved))
        # Empty slots are a count for a round. Replace that count only after a successful refresh.
        if source == "nihonkiin" and metrics[source]["last_success"] == at:
            for r in remove:
                del saved[identity(r)]
        retain(valid)

    rows, _ = split(saved.values())
    pairs = set()
    for r in rows:
        _, pair, missing = reg.resolve(r)
        if not missing and all(pair):
            pairs.add(key_for(r["date"], pair))
    errors = []
    intraday = intraday and bool(prior.get("goratings"))   # the rating history is only built once a day
    try:
        games = [] if intraday else goratings.fetch()
        latest = max((g[0] for g in games), default=None)
        if latest and date.fromisoformat(latest) > today:
            raise ValueError("Future GoRatings result")
        retain(list(goratings.parse(games, since, pairs)))
    except Exception:
        games, latest = [], None
        errors.append("戰績檔無法讀取或日期異常，暫時無法核對新結果。")
    if intraday:
        metrics["goratings"] = prior["goratings"]
    else:
        metrics["goratings"] = assess("goratings", today, at, prior.get("goratings", {}),
                                      len(games), latest, 0, errors, latest)
    metrics = {s: refresh_age(s, m, today) for s, m in metrics.items()}
    ratings = [saved[k] for k in sorted(saved) if saved[k]["source"] == "goratings"]
    live, missing, conflicts, checked, ambiguous = reconcile(db, reg, rows, ratings, today)
    live["updated"] = at
    live["latest_result"] = max((g["date"] for g in live["games"] if g["winner"]), default=None)
    metrics["goratings"].update(checked=checked, ambiguous=ambiguous)
    if ambiguous:
        metrics["goratings"]["problems"].append(f"有 {ambiguous} 筆同日重複交手，無法判定是哪一盤。")
    for conflict in conflicts:
        for source in {c["source"] for c in conflict["claims"]}:
            metrics[source]["problems"].append(f"{conflict['date']} {'、'.join(conflict['players'])} 的紀錄不一致。")
    for m in metrics.values():
        if m["problems"] and m["status"] == "ok":
            m["status"] = "warning"
    overdue = overdue_results(live["games"], today)
    severe = any(g["severe"] for g in overdue) or any(m["severe"] for m in metrics.values()) or sum(
        metrics[s]["status"] in ("error", "stale") for s in SOURCES) >= 2 or not live["games"]
    warning = overdue or missing or any(m["problems"] for m in metrics.values())
    status = "error" if severe else "warning" if warning else "ok"
    schedule_success = (at if all(metrics[s]["last_success"] == at for s in SOURCES)
                        else history[-1].get("schedule_success") if history else None)
    summary = dict(at=at, status=status, sources=metrics, offline=bool(samples),
                   ratings_success=metrics["goratings"]["last_success"], schedule_success=schedule_success)
    finals = champions.remember(live["games"], load_lines(state / "finals.jsonl"))
    won, doubt = champions.decide(finals, json.loads((HERE / "events.json").read_text(encoding="utf8"))["wins"], today)
    health = dict(**summary, unmatched=missing, conflicts=conflicts, overdue=overdue, finals=doubt)
    # Half the games gone overnight is a broken run, whatever the single sources say: publish nothing and keep the last good files.
    before = json.loads((out / "live_schedule.json").read_text(encoding="utf8")) if (out / "live_schedule.json").exists() else {}
    if before.get("updated", "") >= (today - timedelta(days=3)).isoformat() and len(live["games"]) < len(before["games"]) / 2:
        raise ValueError(f"only {len(live['games'])} games, {len(before['games'])} last time: not published")
    history.append(summary)
    persist_db(db, history, state)
    write(state / "observations.jsonl", [dump(saved[k]) for k in sorted(saved)])
    write(state / "finals.jsonl", [dump(g) for g in finals])
    write(out / "champions.json", [json.dumps(won, ensure_ascii=False, sort_keys=True, indent=1)])
    write(state / "runs.jsonl", [dump(h) for h in history])
    write(out / "live_schedule.json", [json.dumps(live, ensure_ascii=False, sort_keys=True, indent=2)])
    write(out / "health.json", [json.dumps(health, ensure_ascii=False, sort_keys=True, indent=2)])
    return health


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild", action="store_true", help="Recreate SQLite from text only.")
    parser.add_argument("--samples", type=Path, help="Read fixture HTML only, anchored at 2026-12-19.")
    parser.add_argument("--state", type=Path, default=HERE / "state")
    parser.add_argument("--out", type=Path, default=ROOT / "out")
    parser.add_argument("--intraday", action="store_true",
                        help="Refresh schedules only; keep the rating check of the last daily run.")
    args = parser.parse_args()
    if args.rebuild:
        rebuild(args.state)
        raise SystemExit(0)
    del args.rebuild
    health = run(**vars(args))
    for name, info in health["sources"].items():
        print(name, info["status"], info["count"], info["latest"], *info["problems"])
    for g in health["overdue"]:
        print("Missing scores:", g["date"], g["name"], g["round"], g["count"])
    print("Schedule:", health["status"])
    raise SystemExit(2 if health["status"] == "error" else 0)
