"""Player master table: one row per GoRatings id, every name form we know, and frozen URL slugs.

Inputs (generated):  work/players_raw.json (GoRatings en name, gender, flag, dob), work/names_raw.json (zh / ko / ja pages),
                     work/names_zh.json (Taiwan traditional), work/curated.json (site list, Chinese display overrides)
Inputs (by hand, never overwritten by any script):
                     master/aliases_manual.json  {"alias": "goratings id"}   other spellings seen in sources
                     master/name_fixes.json      {"id": {"zh_tw": "...", "en": "...", ...}}   corrections that win
Output:              master/players_master.json  {"version": 1, "players": {id: {...}}}
                     master/alias_index.json     {normalised alias: [ids]}   (more than one id = ambiguous)
Slugs are frozen: once a player has a slug in players_master.json it never changes, so URLs stay valid
even when a namesake appears later (the newcomer gets "<name>-<id>").
Validation failures abort (exit 1) so a broken run never reaches the site.
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

import opencc
from identities import canonical_players

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
MASTER = ROOT / "master"
MASTER.mkdir(exist_ok=True)
import os
SITE_PLAYERS = (Path(os.environ["GO_OUT"]).resolve() if os.environ.get("GO_OUT") else ROOT.parent / "site" / "src" / "data") / "players.json"
t2s = opencc.OpenCC("t2s")


def load(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


VARIANTS = str.maketrans({"餘": "余", "堇": "菫", "眞": "真", "峯": "峰", "啓": "啟", "羣": "群", "裏": "里", "裡": "里", "爲": "為",
                          "範": "范", "樸": "朴", "鍾": "鐘", "徵": "征", "嶽": "岳", "亞": "亜", "涉": "渉", "邊": "辺", "邉": "辺", "寬": "寛", "廣": "広", "瀨": "瀬", "郞": "郎", "巖": "岩", "絵": "繪"})


def norm(n):
    """matching key: NFKC, lower case, no spaces / hyphens / dots / namesake marks"""
    n = unicodedata.normalize("NFKC", n or "")
    n = re.sub(r"[(（][男女mf][)）]$", "", n.strip(), flags=re.I)
    return re.sub(r"[\s\-‐.·・'’]", "", n).lower().translate(VARIANTS)


def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "player"


praw = load(WORK / "players_raw.json", {})
raw = load(WORK / "names_raw.json", {})
zh_tw = load(WORK / "names_zh.json", {})
curated = {c["id"]: c for c in load(WORK / "curated.json", [])}
manual_alias = load(MASTER / "aliases_manual.json", {})
fixes = load(MASTER / "name_fixes.json", {})
learned_by_id = {}
for _n, _pid in load(WORK / "aliases_auto.json", {}).items():
    learned_by_id.setdefault(_pid, _n)
    manual_alias.setdefault(_n, _pid)
merged = load(MASTER / "merged_ids.json", {})
praw = canonical_players(praw, merged)
manual_alias = {a: merged.get(i, {}).get("id", i) for a, i in manual_alias.items()}
old = load(MASTER / "players_master.json", {}).get("players", {})
site_slugs = {p["id"]: p["slug"] for p in load(SITE_PLAYERS, []) if p.get("slug")}

players = {}
for pid, pr in praw.items():
    en = pr.get("name_en") or pid
    zt = curated.get(pid, {}).get("zh") or zh_tw.get(pid)
    zt = re.sub(r"[(（][男女][)）]$", "", zt) if zt else None
    zc = raw.get("zh", {}).get(pid)
    row = {"id": pid, "en": en, "zh_tw": zt, "zh_cn": t2s.convert(zc or zt) if (zc or zt) else None,
           "ko": raw.get("ko", {}).get(pid), "ja": raw.get("ja", {}).get(pid),
           "gender": pr.get("gender"), "region": (pr.get("flag") or "").upper() or None, "dob": pr.get("dob")}
    if not row["zh_tw"] and row["region"] == "JP" and row["ja"] and re.fullmatch(r"[\u3400-\u9fff]{2,6}", row["ja"]):
        from names import JP2T
        row["zh_tw"] = row["ja"].translate(JP2T)            # kanji name -> traditional forms
    if not row["zh_tw"] and pid in learned_by_id:
        row["zh_tw"] = learned_by_id[pid]                   # matched from a source (hanja reading / pinyin), see names.py
    row.update({k: v for k, v in fixes.get(pid, {}).items() if v})
    players[pid] = row

# ---- frozen slugs: old master > the site's current slug > new unique slug
taken = {m["slug"]: i for i, m in merged.items() if m.get("slug")}
for pid, row in players.items():
    s = old.get(pid, {}).get("slug") or site_slugs.get(pid) or next((m.get("target_slug") for m in merged.values() if m["id"] == pid), None)
    if s:
        row["slug"] = s
        taken.setdefault(s, pid)
for pid, row in sorted(players.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10**9):
    if row.get("slug"):
        continue
    base = slugify(row["en"])
    row["slug"] = base if base not in taken else f"{base}-{pid}"
    taken[row["slug"]] = pid

# ---- aliases: every name form, a few romanisation variants, plus the hand-kept list
index = {}


def add(alias, pid):
    k = norm(alias)
    if k and pid not in index.setdefault(k, []):
        index[k].append(pid)


for pid, row in players.items():
    for k in ("en", "zh_tw", "zh_cn", "ko", "ja"):
        if row.get(k):
            add(row[k], pid)
    parts = row["en"].split()
    if len(parts) == 2:                                   # "Shin Jinseo" -> "Jinseo Shin"
        add(f"{parts[1]} {parts[0]}", pid)
    row["aliases"] = sorted({a for a, ids in manual_alias.items() if ids == pid})
for old_id, m in merged.items():
    pid = m["id"]
    if pid not in players:
        continue
    aliases = set(m.get("aliases", []))
    aliases.update(lang[old_id] for lang in raw.values() if lang.get(old_id))
    players[pid]["merged_aliases"] = sorted(aliases)
    for alias in sorted(aliases):
        add(alias, pid)
for alias, pid in manual_alias.items():
    if pid in players:
        add(alias, pid)

# ---- validation
errors = []
slugs = {}
for pid, row in players.items():
    if row["slug"] in slugs:
        errors.append(f"slug {row['slug']} used by {slugs[row['slug']]} and {pid}")
    slugs[row["slug"]] = pid
    if old.get(pid, {}).get("slug") and old[pid]["slug"] != row["slug"]:
        errors.append(f"slug of {pid} changed {old[pid]['slug']} -> {row['slug']}")
for pid in curated:
    if pid in players and not players[pid].get("zh_tw"):
        errors.append(f"curated {pid} {players[pid]['en']} has no Chinese name")
for alias, pid in manual_alias.items():
    if pid not in players:
        errors.append(f"aliases_manual: {alias} -> unknown id {pid}")
ambiguous = {k: v for k, v in index.items() if len(v) > 1}
if errors:
    print("ABORT, master table invalid:\n  " + "\n  ".join(errors[:30]))
    sys.exit(1)

(MASTER / "players_master.json").write_text(json.dumps({"version": 1, "players": players}, ensure_ascii=False, indent=0), encoding="utf-8")
(MASTER / "alias_index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
cov = lambda k: sum(1 for r in players.values() if r.get(k))
print(f"master: {len(players)} players, {len(index)} aliases ({len(ambiguous)} ambiguous); "
      f"zh_tw {cov('zh_tw')}, ko {cov('ko')}, ja {cov('ja')}")
