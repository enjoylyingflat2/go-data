"""Chinese names for players from GoRatings' zh pages, converted to Taiwan traditional (OpenCC s2twp).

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
RAW = ROOT / "raw" / "goratings" / "zh"
RAW.mkdir(parents=True, exist_ok=True)
WORK = ROOT / "work"
cc = opencc.OpenCC("s2t")
# Names: convert character by character (phrase tables turn 胡子 into 鬍子, 里 into 裡), then Taiwan forms.
TW = {"峯": "峰", "啓": "啟", "羣": "群", "爲": "為", "裏": "里", "眞": "真", "裡": "里",
      # surname / given-name characters that a per-character s2t conversion turns into the wrong word-form
      "餘": "余", "範": "范", "樸": "朴"}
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
    return r.text


names = {}
home = get("https://www.goratings.org/zh/", RAW / "_home.html.gz")
for pid, nm in re.findall(r'href="(?:\.\./zh/)?players/([\w-]+)\.html">([^<]+)</a>', home):
    names[pid] = nm.strip()
print("from zh home:", len(names))

_out = Path(os.environ["GO_OUT"]).resolve() if os.environ.get("GO_OUT") else ROOT.parent / "site" / "src" / "data"
site_players = json.loads((_out / "players.json").read_text(encoding="utf-8")) if (_out / "players.json").exists() else []
missing = [p["id"] for p in site_players if p["id"] not in names]
print("fetching", len(missing), "player pages")
for i, pid in enumerate(missing):
    try:
        html = get(f"https://www.goratings.org/zh/players/{pid}.html", RAW / f"{pid}.html.gz")
        m = re.search(r"<h1>([^<]+)</h1>", html)
        if m:
            names[pid] = m.group(1).strip()
    except Exception as e:
        print("  skip", pid, e)
    if i % 100 == 99:
        print(" ", i + 1)

out = {pid: conv(n) for pid, n in names.items() if re.search(r"[\u4e00-\u9fff]", n)}
ov = ROOT / "names_override.json"
if ov.exists():
    out.update(json.loads(ov.read_text(encoding="utf-8")))
(WORK / "names_zh.json").write_text(json.dumps(out, ensure_ascii=False, indent=0))
print("names:", len(out), "sample:", list(out.items())[:8])
