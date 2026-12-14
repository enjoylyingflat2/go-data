"""Parse cached GoRatings player pages into one deduplicated game list + player attributes.

Output: data/work/games.json  [[date, black_id, white_id, winner('B'|'W'), kifu_url|None, gr_black, gr_white], ...]
        data/work/players_raw.json {id: {name_en, gender, flag, dob, links:{...}}}
"""
import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "raw" / "goratings" / "en"
WORK = ROOT / "work"
WORK.mkdir(exist_ok=True)

ROW = re.compile(
    r"<tr><td>(\d{4}-\d{2}-\d{2})</td><td>(\d*)</td>\s*<td>(Black|White)</td>\s*<td>(Win|Loss)</td>\s*"
    r'<td><a href="([^"/]+)\.html">([^<]*)</a></td>\s*<td>(\d*)</td>\s*'
    r'<td class="c">(?:<span[^>]*>([♂♀])</span>)?</td><td class="c">(?:<img alt="(\w+) flag")?[^<]*(?:<[^t][^>]*>)*</td><td>(.*?)</td>\s*</tr>',
    re.S,
)
KIFU = re.compile(r'href\s*=\s*"([^"]+)"')
SGF_IN = re.compile(r"gibo=(https?://[^&\"]+\.sgf)")

players = defaultdict(dict)
side_counts = defaultdict(Counter)   # key -> Counter of which page reported it
game_info = {}

for f in sorted(RAW.glob("*.html.gz")):
    if f.name.startswith("_"):
        continue
    pid = f.name.split(".")[0]
    s = gzip.decompress(f.read_bytes()).decode("utf-8", "replace")
    m = re.search(r"<h1>([^<]+)</h1>", s)
    p = players[pid]
    p["name_en"] = m.group(1).strip() if m else p.get("name_en", pid)
    dob = re.search(r"Date of Birth</th><td[^>]*>(\d{4}-\d{2}-\d{2})<", s)
    if dob:
        p["dob"] = dob.group(1)
    links = re.findall(r'<th class="r">Link</th><td[^>]*><a href="([^"]+)"', s)
    if links:
        p["links"] = links
    for date, my_r, color, res, opp, opp_name, opp_r, opp_g, opp_flag, kcell in ROW.findall(s):
        o = players[opp]
        o.setdefault("name_en", opp_name.strip())
        if opp_g:
            o["gender"] = "f" if opp_g == "♀" else "m"
        if opp_flag:
            o["flag"] = opp_flag
        black, white = (pid, opp) if color == "Black" else (opp, pid)
        i_won = res == "Win"
        winner = ("B" if color == "Black" else "W") if i_won else ("W" if color == "Black" else "B")
        k = KIFU.search(kcell)
        kifu = None
        if k:
            sg = SGF_IN.search(k.group(1))
            kifu = sg.group(1) if sg else k.group(1)
        key = (date, black, white, winner, kifu or "")
        side_counts[key][pid] += 1
        gr_b, gr_w = (my_r, opp_r) if color == "Black" else (opp_r, my_r)
        game_info[key] = (int(gr_b) if gr_b else None, int(gr_w) if gr_w else None)

games = []
for key, c in side_counts.items():
    n = max(c.values())  # same pair, same day, same result, same kifu can legitimately repeat (rare)
    date, b, w, winner, kifu = key
    gb, gw = game_info[key]
    for _ in range(n):
        games.append([date, b, w, winner, kifu or None, gb, gw])
# the same SGF (same players and result) listed under two different dates on the two players' pages:
# keep one copy, preferring the date that the SGF file name itself carries (e.g. 070523-...sgf -> 2007-05-23)
def _name_date(url):
    m = re.search(r"/(\d{2})(\d{2})(\d{2})[-_]", url or "")
    return f"20{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None
by_kifu = defaultdict(list)
for g in games:
    if g[4]:
        by_kifu[(g[4], g[1], g[2], g[3])].append(g)
drop = set()
for k, lst in by_kifu.items():
    dates_ = {g[0] for g in lst}
    if len(dates_) > 1:
        nd = _name_date(k[0])
        keep = nd if nd in dates_ else max(dates_)
        for g in lst:
            if g[0] != keep:
                drop.add(id(g))
games = [g for g in games if id(g) not in drop]
print("cross-date duplicates removed:", len(drop))
games.sort(key=lambda g: g[0])

(WORK / "games.json").write_text(json.dumps(games, ensure_ascii=False))
(WORK / "players_raw.json").write_text(json.dumps(players, ensure_ascii=False))
dates = [g[0] for g in games]
print(f"pages parsed, players {len(players)}, games {len(games)}, {dates[0] if dates else ''} .. {dates[-1] if dates else ''}")
print("flags:", Counter(p.get("flag", "?") for p in players.values()).most_common(12))
print("games since 2016:", sum(1 for d in dates if d >= "2016-01-01"))
