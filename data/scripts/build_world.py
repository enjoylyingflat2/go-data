"""World individual titles from Wikipedia 'List of world Go champions' (wikitext) -> work/world_titles.json.

Each record: {no, edition, competition, date (ISO), champion_wiki, champion, association}
Also the competitions table (period, editions, current champion).
Refresh the source: curl "https://en.wikipedia.org/w/index.php?title=List_of_world_Go_champions&action=raw"
"""
import json
import os
import re
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "raw" / "wiki" / "list_of_world_go_champions.txt").read_text(encoding="utf-8")


def link_text(s):
    m = re.search(r"\[\[([^|\]]+)\|([^\]]+)\]\]", s) or re.search(r"\[\[([^\]]+)\]\]", s)
    if not m:
        return s.strip(), s.strip()
    return m.group(1).strip(), (m.group(2) if m.lastindex == 2 else m.group(1)).strip()


comp_part = src.split("== Competitions ==")[1].split("== Champions ==")[0]
champ_part = src.split("== Champions ==")[1].split("== Statistics ==")[0]

competitions = []
for row in comp_part.split("|-")[1:]:
    cells = [c.strip() for c in re.split(r"\n\|", "\n" + row.strip()) if c.strip()]
    if len(cells) < 4 or cells[0].startswith("!"):
        continue
    name = re.sub(r"\{\{refn.*?\}\}", "", cells[0])
    ill = re.search(r"\{\{ill\|([^|}]+)", name)
    wiki, disp = (ill.group(1), ill.group(1)) if ill else link_text(name)
    period = cells[1]
    editions = re.sub(r".*\|\s*", "", cells[2])
    current = cells[3]
    defunct = "Defunct" in current
    cw, cd = link_text(current) if not defunct else ("", "")
    competitions.append({"name": disp, "wiki": wiki, "period": period, "editions": int(re.sub(r"\D", "", editions) or 0),
                         "current_champion": cd, "defunct": defunct})

records = []
for row in champ_part.split("|-")[1:]:
    cells = [c.strip() for c in re.split(r"\n\|", "\n" + row.strip()) if c.strip()]
    if len(cells) < 5 or cells[0].startswith("!"):
        continue
    no = int(re.sub(r"\D", "", cells[0].split("|")[-1]) or 0)
    m = re.match(r"(\d+)\w*\s+(.*)", cells[1])
    edition, comp = (int(m.group(1)), m.group(2)) if m else (None, cells[1])
    comp_wiki, comp_name = link_text(comp)
    if "ill|" in comp:
        comp_name = re.search(r"ill\|([^|}]+)", comp).group(1)
    try:
        d = datetime.strptime(re.sub(r"\{\{.*?\}\}|<.*?>", "", cells[2]).strip(), "%d %B %Y").date().isoformat()
    except ValueError:
        d = None
    cw, cname = link_text(cells[3])
    assoc = link_text(re.sub(r"\{\{flagicon\|\w+\}\}", "", cells[4]).split("{{")[0])[1]
    records.append({"no": no, "edition": edition, "competition": comp_name, "date": d, "champion": cname,
                    "champion_wiki": cw, "association": assoc})

# The page was copied on 2026-12-14. Titles won since then come from the finals themselves (data/pipeline/champions.py, in out/champions.json).
EVENTS = {"samsung_cup": "Samsung Fire Cup", "lg_cup": "LG Cup", "chunlan_cup": "Chunlan Cup", "ing_cup": "Ing Cup", "mlily_cup": "MLily Cup", "quzhou_lanke_cup": "Quzhou-Lanke Cup",
          "nanyang_cup": "Nanyang Cup", "beihai_xinyi_cup": "Beihai Xinyi Cup", "shinhan_world_kiseon": "Shinhan Bank Cup"}
LAND = {"CN": "China", "KR": "South Korea", "JP": "Japan", "TW": "Taiwan"}


def add_new(records, won, players):
    """won: out/champions.json; players: out/players.json of the last run. Returns the records with the world titles that are not in them yet."""
    who, records = {p["id"]: p for p in players}, list(records)
    for t in sorted(won, key=lambda t: t["date"]):
        comp, p = EVENTS.get(t["tournament"]), who.get(t["champion_id"])
        if not comp or not p or any(r["competition"] == comp and (r["edition"] == t["edition"] or r["date"] and abs(
                (date.fromisoformat(r["date"]) - date.fromisoformat(t["date"])).days) < 60) for r in records):
            continue
        records.append({"no": len(records) + 1, "edition": t["edition"], "competition": comp, "date": t["date"], "champion": p["name_en"],
                        "champion_wiki": p["name_en"], "association": LAND.get(p["region"], "")})
    return records


out_dir = Path(os.environ.get("GO_OUT") or ROOT.parent / "out")
load = lambda f: json.loads((out_dir / f).read_text(encoding="utf-8")) if (out_dir / f).exists() else []
records = add_new(records, load("champions.json"), load("players.json"))
for c in competitions:
    c["editions"] = max(c["editions"], sum(r["competition"] == c["name"] for r in records))

out = {"competitions": competitions, "titles": records,
       "source": "https://en.wikipedia.org/wiki/List_of_world_Go_champions"}
(ROOT / "work" / "world_titles.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
print(len(competitions), "competitions,", len(records), "titles; last:", records[-1] if records else None)
