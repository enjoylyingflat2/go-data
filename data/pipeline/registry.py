"""Build exact, collision-preserving indexes from approved names."""
import json
import re
import unicodedata
from collections import defaultdict
from functools import cache
from pathlib import Path

from opencc import OpenCC

from common import RANK

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MASTER = ROOT / "data/master"
LANGS = ("zh_tw", "zh_cn", "ja", "ko", "en")
SIMPLE = OpenCC("t2s")
TRAD = OpenCC("s2t")
VARIANTS = str.maketrans(dict(zip("眞勲峯啓羣爲絵栄沢澤竜浜関辺邉広瀬国実渉",
                                  "真勳峰啟群為繪榮澤澤龍濱關邊邊廣瀨國實涉")))


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@cache
def norm(name):
    name = unicodedata.normalize("NFKC", name).translate(VARIANTS).casefold()
    return SIMPLE.convert(re.sub(r"[\s.・·'’‐\-「」『』“”]", "", name))


# one person, written differently by each source, and not in the rating list
UNLISTED = {"何琼英": "何瓊英", "クヤンアンハ": "何瓊英"}


def player_name(raw):
    name = re.sub(fr"(?:{RANK}|\s+(?:天元|碁聖|テケ女|女流本|名誉棋|名人|棋聖|十段|本因坊|王座|アマ))$",
                  "", unicodedata.normalize("NFKC", raw).strip()).strip()
    return UNLISTED.get(name, name)


def export_catalog():
    events = read(ROOT / "site/src/data/tournaments.json")
    rows = [{k: v for k, v in e.items() if k in ("id", "tier") or k.startswith("name_")} for e in events]
    (HERE / "catalog.jsonl").write_text("".join(dump(row) + "\n" for row in sorted(rows, key=lambda e: e["id"])),
                                        encoding="utf8", newline="\n")


class Registry:
    def __init__(self, db):
        self.players = {}
        self.events = {}
        self.people = defaultdict(set)
        self.names = defaultdict(set)
        self.japan = read(HERE / "japan.json")
        config = read(HERE / "events.json")
        config["extra"].update(read(HERE / "korea.json")["extra"])
        self.editions = config["editions"]
        master = read(MASTER / "players_master.json")["players"]
        path = MASTER / "merged_ids.json"
        merged = read(path) if path.exists() else {}
        self.ids = {i: m["id"] for i, m in merged.items()}
        aliases = []

        def add(pid, name, language, source, confirmed=True):
            pid = self.ids.get(pid, pid)
            if name:
                aliases.append((pid, name, language, source, confirmed))
                if confirmed:
                    self.people[norm(name)].add(pid)

        namesakes = defaultdict(set)
        for pid, p in master.items():
            original = pid
            pid = self.ids.get(pid, pid)
            if original != pid and pid in master:
                continue
            for alias in p.get("merged_aliases", []):
                add(pid, alias, "und", "merged")
            self.players[pid] = p["zh_tw"] or p["ja"] or p["en"]
            for lang in LANGS:
                add(pid, p.get(lang), lang, "players_master")
                if lang.startswith("zh") and p.get(lang):
                    base = re.sub(r"[（(]\d{2,4}[）)]$", "", p[lang])
                    if base != p[lang]:
                        namesakes[norm(base)].add(pid)
                        aliases.append((pid, base, lang, "namesake", 0))
        for item in merged.values():
            if item["id"] in self.players:
                for alias in item.get("aliases", []):
                    add(item["id"], alias, "und", "merged")
        for alias, pid in read(MASTER / "aliases_manual.json").items():
            add(pid, alias, "und", "aliases_manual")
        # The existing index includes automatic suggestions. Store them for review only.
        for name, ids in read(MASTER / "alias_index.json").items():
            ids = {self.ids.get(i, i) for i in ids}
            for pid in ids:
                add(pid, name, "und", "alias_index", pid in self.people.get(norm(name), ()))
            if len(ids) > 1:
                namesakes[norm(name)].update(ids)
        # Disambiguators may block a match but never establish an identity.
        for name, ids in namesakes.items():
            if len(ids | self.people[name]) > 1:
                self.people[name].update(ids)
        db.executemany("INSERT INTO players VALUES (?,?)", sorted(self.players.items()))
        db.executemany("INSERT INTO player_aliases VALUES (?,?,?,?,?)", sorted(set(aliases)))

        aliases = []
        for line in (HERE / "catalog.jsonl").read_text(encoding="utf8").splitlines():
            e = json.loads(line)
            self.events[e["id"]] = (e["name_zh_tw"], e["tier"])
            for lang in LANGS:
                if e.get("name_" + lang):
                    aliases.append((e["id"], e["name_" + lang], lang, "tournaments", 1))
        for tid, (name, tier, local) in config["extra"].items():
            self.events[tid] = (name, tier)
            aliases.extend([(tid, name, "zh_tw", "events", 1),
                            (tid, local, {"jp": "ja", "kr": "ko"}.get(tid[:2], "zh_cn"), "events", 1)])
        aliases.extend((tid, alias, "zh", "events", 1) for alias, tid in config["aliases"].items())
        for tid, alias, *_ in aliases:
            self.names[norm(alias)].add(tid)
        aliases.extend((tid, alias, "ja", "nihonkiin", 1) for alias, tid in self.japan["events"].items())
        db.executemany("INSERT INTO tournaments VALUES (?,?,?)", [(k, *v) for k, v in sorted(self.events.items())])
        db.executemany("INSERT INTO tournament_aliases VALUES (?,?,?,?,?)", sorted(set(aliases)))

    def resolve(self, row):
        missing = []

        def lookup(kind, name, ids):
            if len(ids) == 1:
                return next(iter(ids))
            missing.append(dict(kind=kind, name=name, candidates=sorted(ids)))

        event = row["event"]
        ids = {event} if event in self.events else set(self.names.get(norm(event), ()))
        if row["source"] == "nihonkiin" and event in self.japan["events"]:
            ids.add(self.japan["events"][event])
        tid = lookup("event", event, ids)
        def person(raw):
            # namesakes are written 이지현(남) or 리샤오시05 on the Korean site: the exact form first, then without the mark
            full = player_name(raw)
            plain = re.sub(r"\((?:여|남)\)$|\d\d$", "", full).strip()
            return full, self.people.get(norm(full)) or self.people.get(norm(plain), ())

        pair = [lookup("player", *person(n)) if n else None for n in row["pair"]]
        if pair[0] and pair[0] == pair[1]:
            missing.append(dict(kind="pair", name=" / ".join(row["pair"]), candidates=pair))
        return tid, pair, missing

    def event_info(self, tid, row):
        stage = row["round"]
        if row["source"] == "nihonkiin":
            stage = self.japan["by_event"].get(tid, {}).get(stage, self.japan["rounds"].get(stage, stage))
        else:
            stage = TRAD.convert(stage).replace("半決賽", "準決賽")
        number = row["edition"]
        site_id = None
        link = self.editions.get(f"{tid}/{stage}", self.editions.get(tid))
        if link:
            known, start, end, site = link
            if start <= row["date"] <= end and number in (None, known):
                number, site_id = known, site
        eid = f"{tid}-{number or 'unknown'}"
        return eid, number, site_id, stage


if __name__ == "__main__":
    export_catalog()
