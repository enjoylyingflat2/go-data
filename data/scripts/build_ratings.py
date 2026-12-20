"""Rating engine + site data for 自得棋樂.

- Strength rating: Glicko-2, daily rating periods, warm-up from WARMUP (shown from SHOW_FROM),
  black/white first-move advantage estimated from data, per-game rating ledger (exact Glicko-2 decomposition).
- Backtest: Elo variants, Glicko-2 variants and GoRatings' own ratings predicting games from TEST_FROM on.
- Form: wins minus expected wins over each player's last 15 games.
- Stats: career / this year / colour / vs region / vs top 10 & 50 / streaks / head-to-head.
Writes site/src/data/{meta,players,backtest,recent_games}.json and site/src/data/players/<id>.json.
"""
import json
import math
import os
import re
import unicodedata
from identities import prepare, read
from collections import defaultdict, Counter
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
# output folder: the site in this checkout by default; the public go-data repo sets GO_OUT=out
SITE = Path(os.environ["GO_OUT"]).resolve() if os.environ.get("GO_OUT") else ROOT.parent / "site" / "src" / "data"
(SITE / "players").mkdir(parents=True, exist_ok=True)
RESEARCH = ROOT.parent / "research"

WARMUP, SHOW_FROM, TEST_FROM = "1980-01-01", "2016-01-01", "2024-01-01"
TODAY = date.today().isoformat()
WINDOW_DAYS = 730          # "最近 24 個月"
LIST_MIN_24M, LIST_MIN_TOTAL = 10, 15
SCALE = 173.7178

praw, all_games = prepare(read(WORK / "players_raw.json"), read(WORK / "games.json"), report_name="rating_identity_report")
games = [g for g in all_games if g[0] >= WARMUP and g[0] <= TODAY]
# players shown on the site (owner: only well-known players, every one with a photo)
CURATED = {x["id"] for x in json.loads((WORK / "curated.json").read_text(encoding="utf-8"))} if (WORK / "curated.json").exists() else set()
# GoRatings' own rating for each player = the value shown on his latest game row
gr_now = {}
for g in games:
    if g[5] is not None:
        gr_now[g[1]] = (g[0], g[5])
    if g[6] is not None:
        gr_now[g[2]] = (g[0], g[6])

names_zh = json.loads((WORK / "names_zh.json").read_text(encoding="utf-8")) if (WORK / "names_zh.json").exists() else {}

REGION = {"cn": "CN", "jp": "JP", "kr": "KR", "tw": "TW"}
MOVED = {"2137": "KR"}     # association changed, the source keeps the old flag: 仲邑菫, Korea since March 2024
region = lambda pid: MOVED.get(pid) or REGION.get(praw.get(pid, {}).get("flag", ""), "OT")


def week_of(d):
    y, m, dd = map(int, d.split("-"))
    x = date(y, m, dd)
    return (x - timedelta(days=x.weekday())).isoformat()


# ---------- first-move advantage from training data ----------
train = [g for g in games if SHOW_FROM <= g[0] < TEST_FROM]
pB = sum(1 for g in train if g[3] == "B") / max(1, len(train))
COLOR_ADV = math.log(pB / (1 - pB))  # logit units added to black


# ---------- Glicko-2 ----------
def g_fn(phi):
    return 1 / math.sqrt(1 + 3 * phi * phi / math.pi ** 2)


def glicko2(games, tau=0.5, init_r=1500, init_rd=300, color=True, record=False):
    """Weekly periods. Returns ratings, predictions on test games, and (if record) history + ledgers."""
    mu, phi, sig = {}, {}, {}
    last_week = {}
    preds = []
    history = defaultdict(list)
    ledger = defaultdict(list)
    by_week = defaultdict(list)
    for gm in games:
        by_week[week_of(gm[0])].append(gm)
    weeks = sorted(by_week)
    cadv = COLOR_ADV if color else 0.0
    for wk in weeks:
        wgames = by_week[wk]
        # inactivity: phi grows for every rated player once per elapsed week (lazy, on touch)
        touched = {p for gm in wgames for p in (gm[1], gm[2])}
        for p in touched:
            if p not in mu:
                mu[p], phi[p], sig[p] = (init_r - 1500) / SCALE, init_rd / SCALE, 0.06
                last_week[p] = wk
            else:
                gap = max(0, (date.fromisoformat(wk) - date.fromisoformat(last_week[p])).days // 7 - 1)
                if gap:
                    phi[p] = min(350 / SCALE, math.sqrt(phi[p] ** 2 + gap * sig[p] ** 2))
        # predictions with pre-period ratings
        if wk >= week_of(TEST_FROM):
            for gm in wgames:
                if gm[0] < TEST_FROM:
                    continue
                b, w = gm[1], gm[2]
                gphi = g_fn(math.sqrt(phi[b] ** 2 + phi[w] ** 2))
                e = 1 / (1 + math.exp(-gphi * (mu[b] - mu[w] + cadv)))
                preds.append((e, 1 if gm[3] == "B" else 0))
        # collect opponents per player
        opp = defaultdict(list)
        for gm in wgames:
            b, w = gm[1], gm[2]
            sb = 1.0 if gm[3] == "B" else 0.0
            opp[b].append((w, sb, +cadv, gm))
            opp[w].append((b, 1 - sb, -cadv, gm))
        new = {}
        for p, lst in opp.items():
            m0, f0, s0 = mu[p], phi[p], sig[p]
            v_inv, delta_sum, parts = 0.0, 0.0, []
            for o, s, adv, gm in lst:
                go = g_fn(phi[o])
                e = 1 / (1 + math.exp(-go * (m0 - mu[o] + adv)))
                v_inv += go * go * e * (1 - e)
                delta_sum += go * (s - e)
                parts.append((go * (s - e), e, o, s, gm))
            v = 1 / v_inv
            delta = v * delta_sum
            # volatility (Illinois algorithm)
            a = math.log(s0 * s0)
            fx = lambda x: (math.exp(x) * (delta ** 2 - f0 ** 2 - v - math.exp(x))) / (2 * (f0 ** 2 + v + math.exp(x)) ** 2) - (x - a) / tau ** 2
            A = a
            if delta ** 2 > f0 ** 2 + v:
                B = math.log(delta ** 2 - f0 ** 2 - v)
            else:
                k = 1
                while fx(a - k * tau) < 0:
                    k += 1
                B = a - k * tau
            fA, fB = fx(A), fx(B)
            for _ in range(60):
                if abs(B - A) < 1e-6:
                    break
                C = A + (A - B) * fA / (fB - fA)
                fC = fx(C)
                if fC * fB <= 0:
                    A, fA = B, fB
                else:
                    fA /= 2
                B, fB = C, fC
            s1 = math.exp(A / 2)
            fstar = math.sqrt(f0 ** 2 + s1 ** 2)
            f1 = 1 / math.sqrt(1 / fstar ** 2 + 1 / v)
            m1 = m0 + f1 ** 2 * delta_sum
            new[p] = (m1, f1, s1)
            if record and wk >= week_of(SHOW_FROM) or (record and wk >= week_of(TODAY) - "" if False else False):
                pass
            if record:
                for contrib, e, o, s, gm in parts:
                    ledger[p].append((gm[0], o, s, e, f1 ** 2 * contrib * SCALE, gm[4], "B" if gm[1] == p else "W"))
        for p, (m1, f1, s1) in new.items():
            mu[p], phi[p], sig[p] = m1, f1, s1
            last_week[p] = wk
            if record:
                history[p].append((wk, 1500 + SCALE * m1, SCALE * f1))
    rating = {p: (1500 + SCALE * mu[p], SCALE * phi[p], last_week[p]) for p in mu}
    return rating, preds, history, ledger


def elo(games, K=24, color=True):
    """Same-day games have no reliable order, so predict a whole day first, then apply its updates."""
    r, preds = defaultdict(lambda: 1500.0), []
    cadv = COLOR_ADV * 400 / math.log(10) if color else 0
    i = 0
    while i < len(games):
        d = games[i][0]
        j = i
        while j < len(games) and games[j][0] == d:
            j += 1
        upd = []
        for gm in games[i:j]:
            b, w = gm[1], gm[2]
            e = 1 / (1 + 10 ** (-(r[b] - r[w] + cadv) / 400))
            s_ = 1 if gm[3] == "B" else 0
            if gm[0] >= TEST_FROM:
                preds.append((e, s_))
            upd.append((b, w, K * (s_ - e)))
        for b, w, dv in upd:
            r[b] += dv
            r[w] -= dv
        i = j
    return preds


def score(preds):
    n = len(preds)
    if not n:
        return {}
    ll = -sum(math.log(max(1e-9, e if s else 1 - e)) for e, s in preds) / n
    acc = sum(1 for e, s in preds if (e >= .5) == bool(s)) / n
    brier = sum((e - s) ** 2 for e, s in preds) / n
    return {"n": n, "log_loss": round(ll, 4), "accuracy": round(acc, 4), "brier": round(brier, 4)}


print(f"games {len(games)} (from {WARMUP}), black win rate {pB:.3f} -> colour adv {COLOR_ADV:+.3f}")

# ---------- backtest ----------
# Comparing models takes ten of the job's thirteen minutes and changes nothing in the ratings: done on the 1st of the month, by hand
# (BACKTEST=1), or when no comparison exists yet. Otherwise the published one stays.
exec((Path(__file__).parent / "rating_extras.py").read_text(encoding="utf-8"), globals())  # glicko2_ct, whr_rolling (advisor 12/14)
# a common start value only shifts the scale (backtest identical for 1100/1300/1500), so fix it at 1500
CT_INIT = 1500
_old = SITE / "backtest.json"
COMPARE = bool(os.environ.get("BACKTEST")) or TODAY.endswith("-01") or not _old.exists()
bt = []
if COMPARE:
    for K in (16, 24, 32):
        bt.append({"model": f"Elo K={K}", **score(elo(games, K))})
    configs = []
    for init_r in (1350, 1400, 1450, 1500):
        for init_rd in (200, 300):
            _, p, _, _ = glicko2(games, tau=0.5, init_r=init_r, init_rd=init_rd)
            sc = score(p)
            configs.append((sc["log_loss"], init_r, init_rd, sc))
            print(f"    sweep init_r={init_r} init_rd={init_rd} logloss={sc['log_loss']}")
    configs.sort()
    _, INIT_R, INIT_RD, sc_best = configs[0]
    default = next(c for c in configs if c[1] == 1500 and c[2] == 300)
    bt.append({"model": "Glicko-2 每週結算（起始 1500、誤差 300）", **default[3]})
    bt.append({"model": f"Glicko-2 每週結算（起始 {INIT_R}、誤差 {INIT_RD}）", **sc_best})
    _, p_nc, _, _ = glicko2(games, tau=0.5, init_r=INIT_R, init_rd=INIT_RD, color=False)
    bt.append({"model": "同上，但不考慮先後手", **score(p_nc)})
    gr = [(1 / (1 + 10 ** ((g[6] - g[5]) / 400)), 1 if g[3] == "B" else 0) for g in games if g[0] >= TEST_FROM and g[5] and g[6]]
    _, p_ct, _, _ = glicko2_ct(games, tau=0.35, init_r=CT_INIT, init_rd=350, min_rd=35, period="day")
    ct = [(score(p_ct)["log_loss"], CT_INIT, score(p_ct))]
    bt.append({"model": "Glicko-2 每日結算（誤差下限、連續時間修正）", "chosen": True, **ct[0][2]})
    if not os.environ.get("SKIP_WHR"):
        _, p_whr = whr_rolling(games, w2=14.0, prior=1.2, init_r=1300, step_days=7)
        bt.append({"model": "WHR 滾動式（每 7 天重新擬合，只用過去資料）", **score(p_whr)})
    bt.append({"model": "GoRatings 等級分（事後全歷史估計，僅供參考）", "hindsight": True, **score(gr)})
    for b in bt:
        print(f"  {b['model']:<44} n={b.get('n')} logloss={b.get('log_loss')} acc={b.get('accuracy')}")

# ---------- final ratings with the chosen tau ----------
rating, _, history, ledger = glicko2_ct(games, tau=0.35, init_r=CT_INIT, init_rd=350, min_rd=35, period="day", record=True)

_t = date.fromisoformat(TODAY)
cut24 = (_t.replace(year=_t.year - 2) if not (_t.month == 2 and _t.day == 29) else _t.replace(year=_t.year - 2, day=28)).isoformat()   # window = (cut24, TODAY]
cnt24, w24, total = Counter(), Counter(), Counter()
for g in games:
    for p in (g[1], g[2]):
        total[p] += 1
        if g[0] > cut24:
            cnt24[p] += 1
            if (g[3] == "B") == (p == g[1]):
                w24[p] += 1

listed = {p for p in rating if cnt24[p] >= LIST_MIN_24M and total[p] >= LIST_MIN_TOTAL}
ranked = sorted(listed, key=lambda p: -rating[p][0])
rank = {p: i + 1 for i, p in enumerate(ranked)}
rank_region, rank_women = {}, {}
for reg in ("CN", "JP", "KR", "TW", "OT"):
    for i, p in enumerate([q for q in ranked if region(q) == reg]):
        rank_region[p] = i + 1
for i, p in enumerate([q for q in ranked if praw.get(q, {}).get("gender") == "f"]):
    rank_women[p] = i + 1
top10, top50 = set(ranked[:10]), set(ranked[:50])

# ---------- career stats (all GoRatings games) ----------
this_year = TODAY[:4]
st = defaultdict(lambda: {"total": [0, 0], "year": [0, 0], "by_year": defaultdict(lambda: [0, 0]), "black": [0, 0], "white": [0, 0],
                          "vs_region": defaultdict(lambda: [0, 0]), "vs_top10": [0, 0], "vs_top50": [0, 0]})
h2h = defaultdict(lambda: defaultdict(lambda: [0, 0]))
seq = defaultdict(list)
for g in all_games:
    d, b, w, win = g[0], g[1], g[2], g[3]
    for p, o, col in ((b, w, "black"), (w, b, "white")):
        won = (win == "B") == (p == b)
        idx = 0 if won else 1
        s = st[p]
        s["total"][idx] += 1
        s[col][idx] += 1
        s["by_year"][d[:4]][idx] += 1
        if d.startswith(this_year):
            s["year"][idx] += 1
        s["vs_region"][region(o)][idx] += 1
        if o in top10:
            s["vs_top10"][idx] += 1
        if o in top50:
            s["vs_top50"][idx] += 1
        h2h[p][o][idx] += 1
        seq[p].append(won)


def streaks(seq_):
    best = cur = 0
    for won in seq_:
        cur = cur + 1 if won else 0
        best = max(best, cur)
    tail = 0
    if seq_:
        last = seq_[-1]
        for won in reversed(seq_):
            if won != last:
                break
            tail += 1
        tail = tail if last else -tail
    return tail, best


# ---------- form: last 15 games, wins - expected ----------
form = {}
for p, rows in ledger.items():
    last = rows[-15:]
    form[p] = (round(sum(r[2] - r[3] for r in last), 2), len(last))

# ---------- names, slugs, featured ----------
featured_list = []
if (RESEARCH / "players_s.json").exists():
    try:
        featured_list = json.loads((RESEARCH / "players_s.json").read_text(encoding="utf-8"))
    except Exception as e:
        print("players_s.json unreadable:", e)
norm = lambda s: re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", s or "").lower())
feat_by_name = {norm(x.get("name_en")): x for x in featured_list if x.get("name_en")}
# also match by Chinese name (GoRatings romanisations differ, e.g. Xu Haohong / Hsu Haohung)
zh_to_pid = {}
for pid_, nm in names_zh.items():
    zh_to_pid.setdefault(nm, pid_)
feat_by_pid = {}
for x in featured_list:
    pid_ = None
    for q, pr_ in praw.items():
        if norm(pr_.get("name_en")) == norm(x.get("name_en")):
            pid_ = q
            break
    pid_ = pid_ or zh_to_pid.get(x.get("name_zh_tw"))
    if pid_:
        feat_by_pid[pid_] = x


def profile_of(x):
    wt = x.get("world_titles") or {}
    assoc = re.sub(r"[（(].*?[）)]", "", x.get("association") or "").strip()   # no nationality notes: owner wants no politics
    assoc = "／".join(seg for seg in assoc.split("／") if "中國圍棋會" not in seg) or None
    return {"association": assoc, "era": x.get("era"), "why": x.get("why"),
            "major_titles": x.get("major_titles"), "style_tags": x.get("style_tags") or [],
            "world_titles_note": wt.get("note") if isinstance(wt, dict) else None,
            "born": x.get("born"), "died": x.get("died"), "name_ja": x.get("name_ja"), "name_ko": x.get("name_ko"),
            "sources": x.get("sources") or []}


def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "player"


keep = {p for p in rating if p in listed or total[p] >= 30 or p in feat_by_pid}
slug_count = Counter(slugify(praw.get(p, {}).get("name_en", p)) for p in keep)
out_players = []
for p in keep:
    pr = praw.get(p, {})
    r, rd, lw = rating[p]
    hist = [h for h in history[p] if h[0] >= SHOW_FROM]
    peak = max(history[p], key=lambda h: h[1]) if history[p] else (lw, r, rd)
    # rating 30 days ago
    ago = (date.fromisoformat(TODAY) - timedelta(days=30)).isoformat()
    before = [h for h in history[p] if h[0] <= ago]
    delta30 = r - before[-1][1] if before else 0.0
    base = slugify(pr.get("name_en", p))
    slug = base if slug_count[base] == 1 else f"{base}-{p}"
    links = pr.get("links", [])
    wiki = {}
    for u in links:
        m = re.match(r"https?://(\w+)\.wikipedia\.org", u)
        if m:
            wiki[m.group(1)] = u
    s = st[p]
    tail, best_streak = streaks(seq[p])
    feat = feat_by_pid.get(p)
    out_players.append({
        "id": p, "slug": slug, "name_en": pr.get("name_en", p),
        "name_zh": (feat or {}).get("name_zh_tw") or names_zh.get(p) or pr.get("name_en", p),
        "gender": pr.get("gender", "m"), "region": region(p), "dob": pr.get("dob"),
        "rating": round(r, 1), "rd": round(rd, 1), "rank": rank.get(p), "rank_region": rank_region.get(p),
        "rank_women": rank_women.get(p), "listed": p in listed,
        "games24": cnt24[p], "wins24": w24[p], "form": form.get(p, (0, 0))[0], "form_n": form.get(p, (0, 0))[1],
        "peak": round(peak[1], 1), "peak_date": peak[0], "delta30": round(delta30, 1), "last_game": lw,
        "honors": 0, "honors_all": 0, "world_titles": 0, "featured": bool(feat), "wiki": wiki, "gr": gr_now.get(p, (None, None))[1], "curated": p in CURATED or bool(feat),   # a legend keeps the page when GoRatings adds the player under an id
        "profile": profile_of(feat) if feat else None,
        "stats": {"total": s["total"], "year": s["year"], "by_year": s["by_year"], "black": s["black"], "white": s["white"],
                  "vs_region": {k: v for k, v in s["vs_region"].items()}, "vs_top10": s["vs_top10"],
                  "vs_top50": s["vs_top50"], "streak": tail, "best_streak": best_streak},
    })
matched = {id(v) for k, v in feat_by_pid.items() if k in keep}
for x in featured_list:
    if id(x) in matched:
        continue
    reg = {"JP": "JP", "KR": "KR", "CN": "CN", "TW": "TW"}.get((x.get("region") or "").upper(), "OT")
    out_players.append({
        "id": "legend-" + x["slug"], "slug": x["slug"], "name_en": x.get("name_en", x["slug"]), "name_zh": x.get("name_zh_tw") or x["slug"],
        "gender": "f" if str(x.get("gender", "m")).lower().startswith("f") else "m", "region": reg, "dob": x.get("born"),
        "rating": 0, "rd": 0, "rank": None, "rank_region": None, "rank_women": None, "listed": False,
        "games24": 0, "wins24": 0, "form": 0, "form_n": 0, "peak": 0, "peak_date": "", "delta30": 0, "last_game": "",
        "honors": 0, "honors_all": 0, "world_titles": 0, "featured": True, "legend": True, "curated": True, "wiki": {}, "profile": profile_of(x), "stats": None,
    })
# master table (build_master.py) owns slugs (frozen, so URLs never change) and display names
_mp = ROOT / "master" / "players_master.json"
MASTERP = json.loads(_mp.read_text(encoding="utf-8")).get("players", {}) if _mp.exists() else {}
# players who had a page before GoRatings listed them keep that address
SLUG_KEEP = {"127": "park-jieun", "856": "go-seigen"}
for x in out_players:
    m = MASTERP.get(x["id"])
    if m:
        x["slug"] = SLUG_KEEP.get(x["id"], m["slug"])
        if m.get("zh_tw") and not (feat_by_pid.get(x["id"]) or {}).get("name_zh_tw"):
            x["name_zh"] = m["zh_tw"]
        x["names"] = {k: m.get(k) for k in ("zh_cn", "ko", "ja") if m.get(k)}
if len({x["slug"] for x in out_players}) != len(out_players):
    raise SystemExit("ABORT: duplicate slugs after applying the master table")
for x in out_players:   # no space inside Chinese names (e.g. "羅 玄" -> "羅玄")
    if x.get("name_zh"):
        x["name_zh"] = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", unicodedata.normalize("NFKC", x["name_zh"]))   # NFKC: compatibility ideographs (e.g. U+F90F) -> normal
        x["name_zh"] = re.sub(r"[(（][男女][)）]$", "", x["name_zh"])   # GoRatings marks namesakes "李志賢(男)"; not for display
_cur = [x for x in out_players if x.get("curated")]
_noname = [x["name_en"] for x in _cur if not x.get("name_zh") or x["name_zh"] == x["name_en"]]
if len(_noname) > max(5, len(_cur) // 10):   # names_zh.json missing or stale: never publish a site full of romanised names
    raise SystemExit(f"ABORT: {len(_noname)}/{len(_cur)} curated players have no Chinese name (run fetch_names.py first): {_noname[:8]}")
id2name = {x["id"]: x for x in out_players}
redirects = {}
for old, m in read(ROOT / "master/merged_ids.json", {}).items():
    target = id2name.get(m["id"])
    if target and (target["listed"] or target["curated"]) and m.get("slug") and m["slug"] != target["slug"]:
        redirects[m["slug"]] = target["slug"]
(SITE / "player_redirects.json").write_text(json.dumps(redirects), encoding="utf8")
photos = json.loads((WORK / "photos.json").read_text(encoding="utf-8")) if (WORK / "photos.json").exists() else {}
for x in out_players:
    ph = photos.get(x["id"])
    if ph:
        x["photo"], x["photo_src"] = ph["file"], ph["source_page"]

# ---------- world titles (international honors) ----------
honors_out = []
wt_path = WORK / "world_titles.json"
if wt_path.exists():
    wt = json.loads(wt_path.read_text(encoding="utf-8"))
    by_norm = defaultdict(set)
    for x in out_players:
        if norm(x["name_en"]):
            by_norm[norm(x["name_en"])].add(x["id"])
    alias_path = ROOT / "master" / "aliases_manual.json"
    manual = json.loads(alias_path.read_text(encoding="utf-8")) if alias_path.exists() else {}
    S_POINTS = 1000
    ALIAS = {"Cho U": "Chang Hsu", "Rin Kaiho": "Lin Hai Fong", "Ō Rissei": "Wang Li Chen", "O Rissei": "Wang Li Chen", "Cho Chikun": "Cho Chi Hun",
             "Chou Chunhsun": "Zhou Junxun", "Paek Hongsuk": "Paek Hongseok", "Won Seongjin": "Weon Seongjin"}
    groups = defaultdict(list)
    for t in wt["titles"]:
        name = t.get("champion")
        matches = by_norm[norm(ALIAS.get(name, name))]
        pid = manual.get(name)
        if name not in manual and len(matches) == 1:
            pid = next(iter(matches))
        if pid not in id2name:
            raise SystemExit(f"ABORT: unknown or ambiguous champion {name!r} "
                             f"({t['competition']}, edition {t['edition']}, {t['date']})")
        groups[pid].append(t)
    for pid, ts in groups.items():
        name = ts[0]["champion"]
        recent = [t for t in ts if t["date"] and t["date"] > cut24]
        rec = {"name_en": name, "id": pid, "slug": id2name[pid]["slug"],
               "name_zh": id2name[pid]["name_zh"],
               "association": ts[-1]["association"], "count": len(ts), "points24": S_POINTS * len(recent),
               "titles": [{"competition": t["competition"], "edition": t["edition"], "date": t["date"]} for t in ts]}
        honors_out.append(rec)
        id2name[pid]["world_titles"] = len(ts)
        id2name[pid]["honors"] = S_POINTS * len(recent)
        id2name[pid]["honors_all"] = S_POINTS * len(ts)
    honors_out.sort(key=lambda r: (-r["points24"], -r["count"]))
    (SITE / "honors.json").write_text(json.dumps(honors_out, ensure_ascii=False))
    (SITE / "world_events.json").write_text(json.dumps(wt, ensure_ascii=False))

# ---------- radar (results-based axes; KataGo axes come later) ----------
# KataGo metrics (Colab, tools/colab + data/scripts/radar_colab.py): average point loss per move by phase
km_path = WORK / "radar_metrics.json"
# KataGo axes are off until the per-game "vs opponent" metric over peak-period games is ready (owner 12/14:
# absolute loss per move made top players look weak; samples were too small)
USE_KATA = os.environ.get("USE_KATA") == "1"
km = json.loads(km_path.read_text()) if (USE_KATA and km_path.exists()) else {}
MIN_MOVES = {"open": 150, "mid": 200, "end": 60}


def kata(p, ph):
    m = km.get(p, {}).get(ph)
    if not m or m[1] < MIN_MOVES[ph]:
        return None
    return -m[0] / m[1]   # higher = better (less loss)


if km:
    RADAR_AXES = ["布局", "中盤", "官子", "實力", "強敵勝率", "近況"]
else:
    RADAR_AXES = ["實力", "強敵勝率", "勝率", "執黑", "執白", "穩定度"]


def rate(wl):
    return wl[0] / (wl[0] + wl[1]) if wl and wl[0] + wl[1] >= 8 else None


def stability(p):
    fav = [r for r in ledger[p] if r[0] > cut24 and r[3] > 0.5]
    return sum(r[2] for r in fav) / len(fav) if len(fav) >= 8 else None


raw = {}
for x in out_players:
    if not x["listed"]:
        continue
    p, s = x["id"], x["stats"]
    if km:
        raw[p] = [kata(p, "open"), kata(p, "mid"), kata(p, "end"), x["rating"], rate(s["vs_top50"]), x["form"]]
    else:
        raw[p] = [x["rating"], rate(s["vs_top50"]), (x["wins24"] / x["games24"]) if x["games24"] >= 8 else None, rate(s["black"]), rate(s["white"]), stability(p)]
    if km.get(p):
        x["kata"] = {ph: (round(km[p][ph][0] / km[p][ph][1], 3) if km[p][ph][1] else None, km[p][ph][1]) for ph in ("open", "mid", "end")}
        x["kata"]["games"] = km[p]["games"]
num1 = ranked[0] if ranked else None
for k in range(len(RADAR_AXES)):
    vals = sorted(v[k] for v in raw.values() if v[k] is not None)
    if not vals:
        continue
    med = vals[len(vals) // 2]
    # anchor: the current top 3 of the strength ranking average 92 on every axis (owner: "第一人全部都九十幾")
    tops = [raw[q][k] for q in ranked[:3] if q in raw and raw[q][k] is not None]
    top_v = sum(tops) / len(tops) if tops else None
    # if the top 3 are not clearly ahead on this axis (e.g. noisy 15-game KataGo samples), the scale would explode:
    # then anchor 92 on the 95th percentile instead
    if top_v is None or top_v < vals[int(len(vals) * 0.9)]:
        top_v = vals[min(len(vals) - 1, int(len(vals) * 0.95))]
    for p, v in raw.items():
        x = id2name[p]
        x.setdefault("radar_era", [None] * len(RADAR_AXES))
        x.setdefault("radar_modern", [None] * len(RADAR_AXES))
        if v[k] is None:
            continue
        # era: percentile among listed contemporaries; modern: median = 50, current top-3 average = 92
        lo = sum(1 for q in vals if q < v[k])
        eq = sum(1 for q in vals if q == v[k])
        x["radar_era"][k] = round(100 * (lo + 0.5 * eq) / len(vals), 1)
        x["radar_modern"][k] = round(max(0, min(100, 50 + 42 * (v[k] - med) / (top_v - med))), 1) if top_v > med else None

# radar v2: peak-period radar with KataGo "vs opponent" axes (see radar_peak.py)
exec(open(Path(__file__).with_name("radar_peak.py"), encoding="utf-8").read())
for x in out_players:
    if x.get("curated") and not x.get("radar_info"):
        x.pop("radar_era", None)
        x.pop("radar_modern", None)

# per-player detail files
for x in out_players:
    p = x["id"]
    hist = [h for h in history[p] if h[0] >= SHOW_FROM]
    monthly = {}
    for wk, rr, dd in hist:
        monthly[wk[:7]] = (wk, round(rr, 1), round(dd, 1))
    led = [r for r in ledger[p] if r[0] > cut24]
    led_out = [{"date": d, "opp": o, "opp_name": id2name.get(o, {}).get("name_zh") or praw.get(o, {}).get("name_en", o),
                "color": col, "win": bool(s_), "exp": round(e, 3), "delta": round(dl, 1), "kifu": k}
               for d, o, s_, e, dl, k, col in reversed(led)]
    hh = sorted(((o, wl) for o, wl in h2h[p].items()), key=lambda t: -(t[1][0] + t[1][1]))[:20]
    detail = {
        "history": list(monthly.values()),
        "ledger": led_out,
        "h2h": [{"opp": o, "name": id2name.get(o, {}).get("name_zh") or praw.get(o, {}).get("name_en", o),
                 "slug": id2name.get(o, {}).get("slug"), "w": wl[0], "l": wl[1]} for o, wl in hh],
    }
    (SITE / "players" / f"{p}.json").write_text(json.dumps(detail, ensure_ascii=False))

# head-to-head between listed top players (for /vs pages and the compare tool)
top_ids = [p for p in ranked[:150]]
top_set = set(top_ids)
pair_games = defaultdict(list)
for g in all_games:
    if g[1] in top_set and g[2] in top_set:
        a, b = sorted((g[1], g[2]))
        pair_games[(a, b)].append([g[0], g[1], g[3], g[4]])
pairs = {}
for (a, b), lst in pair_games.items():
    if len(lst) >= 3:
        wl = h2h[a].get(b, [0, 0])
        pairs[f"{a}-{b}"] = {"a": a, "b": b, "w": wl[0], "l": wl[1], "games": lst[::-1]}
(SITE / "h2h_top.json").write_text(json.dumps(pairs))
# Explicit zeroes distinguish no games from a missing record.
pool = sorted(x["id"] for x in out_players if x.get("curated") and x.get("stats") and not x.get("legend"))
h2h_pool = {f"{a}-{b}": h2h[a].get(b, [0, 0]) for a in pool for b in pool if a < b}
(SITE / "h2h_pool.json").write_text(json.dumps(h2h_pool))

# recent games among the top 100
top100 = set(ranked[:100])
recent = [g for g in reversed(games) if g[1] in top100 or g[2] in top100][:80]
(SITE / "recent_games.json").write_text(json.dumps([
    {"date": g[0], "b": g[1], "w": g[2], "winner": g[3], "kifu": g[4]} for g in recent], ensure_ascii=False))

(SITE / "players.json").write_text(json.dumps(sorted(out_players, key=lambda x: (x["rank"] or 99999, -x["rating"])), ensure_ascii=False))
if COMPARE:
    (SITE / "backtest.json").write_text(json.dumps({"test_from": TEST_FROM, "results": bt, "chosen": f"Glicko-2 daily init {CT_INIT}",
                                                    "black_win_rate": round(pB, 4), "color_adv": round(COLOR_ADV, 4)}, ensure_ascii=False))
# daily archive for a future fair blind test vs GoRatings (advisor 12/14): both sites' ratings as of today
ARCH = ROOT / "archive"   # D:\GO\data\archive
ARCH.mkdir(parents=True, exist_ok=True)
(ARCH / f"{TODAY}.json").write_text(json.dumps({
    "date": TODAY, "data_through": max(g[0] for g in games), "model": "glicko2_ct day tau=0.35 min_rd=35 init 1500/350 warmup " + WARMUP,
    "players": {x["id"]: [round(x["rating"], 1), round(x["rd"], 1), x.get("gr")] for x in out_players if x.get("rating") is not None},
}, ensure_ascii=False))

(SITE / "meta.json").write_text(json.dumps({
    "generated": TODAY, "window_start": cut24, "games": len(games), "players": len(out_players), "listed": len(listed),
    "latest": games[-1][0] if games else "", "first_date": SHOW_FROM,
    "compare_ids": pool,
    "radar_axes": RADAR_AXES, "radar_kata": bool(km) or RADAR_PEAK, "radar_peak": RADAR_PEAK,
    "method": {"engine": "Glicko-2（每日結算）", "tau": 0.35, "init_rating": CT_INIT, "init_rd": 350, "min_rd": 35, "period": "day", "warmup": WARMUP, "window_days": WINDOW_DAYS,
               "list_min_24m": LIST_MIN_24M, "list_min_total": LIST_MIN_TOTAL, "black_win_rate": round(pB, 4)},
}, ensure_ascii=False))
print(f"players out {len(out_players)}, listed {len(listed)}; top 10:")
for p in ranked[:10]:
    print(f"  {rank[p]:>3} {praw[p]['name_en']:<20} {rating[p][0]:.0f} ±{rating[p][1]:.0f}")
