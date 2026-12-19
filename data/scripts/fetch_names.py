"""Player names from GoRatings' zh / ko / ja pages; Chinese converted to Taiwan traditional (OpenCC s2t + fixes).

1. /zh/ home list (one request) covers the active players.
2. Players we publish (site/src/data/players.json) still missing a name: fetch /zh/players/<id>.html.
Output: data/work/names_zh.json {id: name}. Manual fixes in data/names_override.json win.
"""
import gzip
import json
import os
import re
import time
from pathlib import Path

import opencc
import requests

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
cc = opencc.OpenCC("s2t")
# Names: convert character by character (phrase tables turn 胡子 into 鬍子, 里 into 裡), then Taiwan forms.
TW = {"峯": "峰", "啓": "啟", "羣": "群", "爲": "為", "裏": "里", "眞": "真", "裡": "里",
      # surname / given-name characters that a per-character s2t conversion turns into the wrong word-form
      "餘": "余", "範": "范", "樸": "朴",
      # per-character s2t over-converts these in names; Japanese forms that s2t leaves alone
      "巖": "岩", "郞": "郎", "絵": "繪"}
conv = lambda n: re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", "".join(TW.get(c2, c2) for c2 in (cc.convert(ch) for ch in n)))
s = requests.Session()
s.headers["User-Agent"] = "Mozilla/5.0 (compatible; tangping-go-research/0.1)"


def get(url, path):
    if path.exists():
        return gzip.decompress(path.read_bytes()).decode("utf-8")
    r = s.get(url, timeout=40)
    r.raise_for_status()
    path.write_bytes(gzip.compress(r.content))
    time.sleep(0.6)
    return r.content.decode("utf-8")   # not r.text: GoRatings sends no charset, so requests guessed latin-1 (mojibake)


_out = Path(os.environ["GO_OUT"]).resolve() if os.environ.get("GO_OUT") else ROOT.parent / "site" / "src" / "data"
site_players = json.loads((_out / "players.json").read_text(encoding="utf-8")) if (_out / "players.json").exists() else []
praw = json.loads((WORK / "players_raw.json").read_text(encoding="utf-8")) if (WORK / "players_raw.json").exists() else {}


def lang_names(lang, want):
    """{id: name as shown on GoRatings' <lang> pages}: the home list first, then single pages for ids in `want`"""
    d = ROOT / "raw" / "goratings" / lang
    d.mkdir(parents=True, exist_ok=True)
    got = {}
    home = get(f"https://www.goratings.org/{lang}/", d / "_home.html.gz")
    for pid, nm in re.findall(rf'href="(?:\.\./{lang}/)?players/([\w-]+)\.html">([^<]+)</a>', home):
        got[pid] = nm.strip()
    missing = [p for p in want if p not in got]
    print(f"{lang}: {len(got)} from the home list, fetching {len(missing)} player pages")
    for i, pid in enumerate(missing):
        try:
            html = get(f"https://www.goratings.org/{lang}/players/{pid}.html", d / f"{pid}.html.gz")
            m = re.search(r"<h1>([^<]+)</h1>", html)
            if m:
                got[pid] = m.group(1).strip()
        except Exception as e:
            print("  skip", pid, e)
        if i % 100 == 99:
            print(" ", i + 1)
    return got


published = sorted(set([p["id"] for p in site_players if str(p["id"]).isdigit()] + [k for k in praw if k.isdigit()]))   # every GoRatings player: sources mention non-listed pros too
names = lang_names("zh", published)
# Korean: every published player (hangul names for the Korean-language site and for matching Korean sources)
ko = lang_names("ko", published)
# Japanese pages mostly repeat the Chinese characters; single pages only for Japanese players
ja = lang_names("ja", [p for p in published if praw.get(p, {}).get("flag") == "jp"])
(WORK / "names_raw.json").write_text(json.dumps({"zh": names, "ko": ko, "ja": ja}, ensure_ascii=False), encoding="utf-8")

out = {pid: conv(n) for pid, n in names.items() if re.search(r"[\u4e00-\u9fff]", n)}
ov = ROOT / "names_override.json"
if ov.exists():
    out.update(json.loads(ov.read_text(encoding="utf-8")))
(WORK / "names_zh.json").write_text(json.dumps(out, ensure_ascii=False, indent=0))
print("names:", len(out), "ko:", len(ko), "ja:", len(ja), "sample:", list(out.items())[:5])
