# exec'd by build_ratings.py after the simple radar (needs: games, history, ranked, rating, id2name, out_players, TODAY, WORK).
# Radar v2 (owner 12/14): every curated player is judged at HIS PEAK (two years around his best rating).
#   era    = percentile among players active in that same window ("能贏那個時代，就是那個時代最強")
#   modern = the same peak-period numbers on today's scale: today's median listed player = 50, today's top 3 = 92
# Axes: 布局 / 中盤 / 官子 (KataGo, per game: score lost per move vs his opponent in the same game),
#       實力 (peak rating), 強敵勝率 (vs that era's top 20), 勝率 (in the window).
import bisect
from datetime import date as _date, timedelta as _td

R2_PATH = WORK / "radar2_games.jsonl"
PEAK_TARGETS = WORK / "peak_kifu_targets.json"
PHASES = ("open", "mid", "end")
MIN_PH = 5          # moves per side in a phase for that game to count in that phase
MIN_KATA_GAMES = 8  # below this, the KataGo axes stay empty ("樣本不足")

if R2_PATH.exists() and PEAK_TARGETS.exists():
    r2 = [json.loads(l) for l in R2_PATH.read_text().splitlines() if l.strip()]
    windows = {t["id"]: tuple(t["window"]) for t in json.loads(PEAK_TARGETS.read_text(encoding="utf-8"))["players"]}

    hist_dates = {p: [h[0] for h in hs] for p, hs in history.items()}

    def r_at(p, d):
        hs = history.get(p)
        if not hs:
            return None
        i = bisect.bisect_right(hist_dates[p], d) - 1
        return hs[i][1] if i >= 0 else None

    def kata_stats(p, lo, hi):
        """per phase: (own mean loss, opponent mean loss, games)"""
        acc = {ph: [0.0, 0, 0.0, 0, 0] for ph in PHASES}
        for g in r2:
            if not (lo <= g["date"] <= hi) or p not in (g["b"], g["w"]):
                continue
            me, op = ("B", "W") if g["b"] == p else ("W", "B")
            for ph in PHASES:
                a, b = g[me][ph], g[op][ph]
                if a[1] >= MIN_PH and b[1] >= MIN_PH:
                    s = acc[ph]; s[0] += a[0]; s[1] += a[1]; s[2] += b[0]; s[3] += b[1]; s[4] += 1
        return {ph: ((s[0] / s[1], s[2] / s[3], s[4]) if s[4] else None) for ph, s in acc.items()}

    def window_record(p, lo, hi, strong):
        w = l = sw = sl = 0
        for g in games:
            if not (lo <= g[0] <= hi) or p not in (g[1], g[2]):
                continue
            won = (g[3] == "B") == (g[1] == p)
            opp = g[2] if g[1] == p else g[1]
            w += won; l += not won
            if opp in strong:
                sw += won; sl += not won
        return w, l, sw, sl

    def era_window(lo, hi):
        """players active in the window, their ratings at the window's centre and the top-20 set"""
        mid = (_date.fromisoformat(lo) + (_date.fromisoformat(hi) - _date.fromisoformat(lo)) / 2).isoformat()
        cnt = defaultdict(int)
        for g in games:
            if lo <= g[0] <= hi:
                cnt[g[1]] += 1; cnt[g[2]] += 1
        active = [p for p, c in cnt.items() if c >= 10]
        rs = {p: r_at(p, mid) for p in active}
        rs = {p: r for p, r in rs.items() if r is not None}
        top20 = set(sorted(rs, key=lambda p: -rs[p])[:20])
        return active, rs, top20

    def pct(v, vals):
        if v is None or not vals:
            return None
        lo_ = sum(1 for q in vals if q < v); eq = sum(1 for q in vals if q == v)
        return round(100 * (lo_ + 0.5 * eq) / len(vals), 1)

    def modern(v, med, top):
        if v is None or med is None or top is None or top == med:
            return None
        return round(max(0, min(100, 50 + 42 * (v - med) / (top - med))), 1)

    # ---- today's anchors: last 24 months, current listed players and current top 3
    t_hi = TODAY
    t_lo = (_date.fromisoformat(TODAY) - _td(days=730)).isoformat()
    _, _, top20_now = era_window(t_lo, t_hi)
    now_players = [p for p in ranked[:200]]
    top3_now = ranked[:3]

    def raw_vals(p, lo, hi, strong):
        w, l, sw, sl = window_record(p, lo, hi, strong)
        ks = kata_stats(p, lo, hi)
        kata_abs = {ph: (-ks[ph][0] if ks[ph] and ks[ph][2] >= MIN_KATA_GAMES else None) for ph in PHASES}   # higher = better
        kata_rel = {ph: (ks[ph][1] - ks[ph][0] if ks[ph] and ks[ph][2] >= MIN_KATA_GAMES else None) for ph in PHASES}
        kg = max((ks[ph][2] for ph in PHASES if ks[ph]), default=0)
        return {"win": w / (w + l) if w + l >= 10 else None, "strong": sw / (sw + sl) if sw + sl >= 6 else None,
                "abs": kata_abs, "rel": kata_rel, "kgames": kg, "n": w + l}

    now_raw = {p: raw_vals(p, t_lo, t_hi, top20_now) for p in now_players}
    now_raw = {p: v for p, v in now_raw.items() if v["n"] >= 10}

    def anchors(get):
        vals = sorted(v for v in (get(p, now_raw[p]) for p in now_raw) if v is not None)
        if not vals:
            return None, None
        med = vals[len(vals) // 2]
        tops = [get(p, now_raw[p]) for p in top3_now if p in now_raw and get(p, now_raw[p]) is not None]
        top = sum(tops) / len(tops) if tops else None
        if top is None or top <= vals[int(len(vals) * 0.9)]:   # top 3 not clearly ahead (small samples): use the 95th percentile
            top = vals[min(len(vals) - 1, int(len(vals) * 0.95))]
        return med, top

    anc = {
        "rating": anchors(lambda p, v: rating[p][0]),
        "strong": anchors(lambda p, v: v["strong"]),
        "win": anchors(lambda p, v: v["win"]),
        **{f"abs_{ph}": anchors(lambda p, v, ph=ph: v["abs"][ph]) for ph in PHASES},
    }

    RADAR_AXES = ["布局", "中盤", "官子", "實力", "強敵勝率", "勝率"]
    era_cache = {}
    for x in out_players:
        p = x["id"]
        if not x.get("curated") or p not in windows:
            continue
        lo, hi = windows[p]
        if (lo, hi) not in era_cache:
            active, rs, top20 = era_window(lo, hi)
            # contemporaries' raw values (only for the percentile pools)
            pool = {q: raw_vals(q, lo, hi, top20) for q in active if q in rs}
            era_cache[(lo, hi)] = (rs, top20, pool)
        rs, top20, pool = era_cache[(lo, hi)]
        me = raw_vals(p, lo, hi, top20)
        peak_r = x.get("peak")
        era = [
            pct(me["rel"]["open"], [v["rel"]["open"] for v in pool.values() if v["rel"]["open"] is not None]),
            pct(me["rel"]["mid"], [v["rel"]["mid"] for v in pool.values() if v["rel"]["mid"] is not None]),
            pct(me["rel"]["end"], [v["rel"]["end"] for v in pool.values() if v["rel"]["end"] is not None]),
            pct(peak_r, [max(r, 0) for r in rs.values()]),
            pct(me["strong"], [v["strong"] for v in pool.values() if v["strong"] is not None]),
            pct(me["win"], [v["win"] for v in pool.values() if v["win"] is not None]),
        ]
        # KataGo percentile pools of contemporaries are small (only analysed games): fall back to the
        # player's advantage over his opponents mapped around 50 (0.25 points per move better = ~90)
        for k, ph in enumerate(PHASES):
            rel = me["rel"][ph]
            if rel is not None and len([1 for v in pool.values() if v["rel"][ph] is not None]) < 15:
                era[k] = round(max(0, min(100, 50 + 160 * rel)), 1)
        mod = [
            modern(me["abs"]["open"], *anc["abs_open"]),
            modern(me["abs"]["mid"], *anc["abs_mid"]),
            modern(me["abs"]["end"], *anc["abs_end"]),
            modern(peak_r, *anc["rating"]),
            modern(me["strong"], *anc["strong"]),
            modern(me["win"], *anc["win"]),
        ]
        x["radar_era"], x["radar_modern"] = era, mod
        x["radar_info"] = {"window": [lo, hi], "kata_games": me["kgames"], "games": me["n"],
                           "rel": {ph: (round(me["rel"][ph], 3) if me["rel"][ph] is not None else None) for ph in PHASES},
                           "loss": {ph: (round(-me["abs"][ph], 3) if me["abs"][ph] is not None else None) for ph in PHASES}}
    RADAR_PEAK = True
else:
    RADAR_PEAK = False
