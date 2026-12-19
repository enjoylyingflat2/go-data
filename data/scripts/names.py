"""Resolve any written form of a player's name to a GoRatings id, using master/alias_index.json.

    from names import resolve, display
    pid = resolve("Lai Jyunfu")          # -> "1574" (or None if unknown)
    pid = resolve("李志賢", region="KR", gender="m")   # context breaks ties between namesakes
    display(pid, "zh_tw")                # -> "賴均輔"

Unknown or ambiguous names are recorded in work/unresolved_names.json (name -> where it was seen),
for a person (or agy) to check and add to master/aliases_manual.json. Importers must never publish them as if resolved.
"""
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "master"
_IDX = json.loads((MASTER / "alias_index.json").read_text(encoding="utf-8")) if (MASTER / "alias_index.json").exists() else {}
_P = json.loads((MASTER / "players_master.json").read_text(encoding="utf-8")).get("players", {}) if (MASTER / "players_master.json").exists() else {}
_UNRES = ROOT / "work" / "unresolved_names.json"
unresolved = json.loads(_UNRES.read_text(encoding="utf-8")) if _UNRES.exists() else {}


VARIANTS = str.maketrans({"餘": "余", "堇": "菫", "眞": "真", "峯": "峰", "啓": "啟", "羣": "群", "裏": "里", "裡": "里", "爲": "為",
                          "範": "范", "樸": "朴", "鍾": "鐘", "徵": "征", "嶽": "岳", "亞": "亜", "涉": "渉", "邊": "辺", "邉": "辺", "寬": "寛", "廣": "広", "瀨": "瀬", "郞": "郎", "巖": "岩", "絵": "繪"})


def norm(n):
    n = unicodedata.normalize("NFKC", n or "")
    n = re.sub(r"[(（][男女mf][)）]$", "", n.strip(), flags=re.I)
    return re.sub(r"[\s\-‐.·・'’]", "", n).lower().translate(VARIANTS)


# Japanese shinjitai -> traditional forms used in Taiwan (names only)
JP2T = str.maketrans(dict(zip("関広瀬豊渉辺沢斉斎竜桜恵栄浜徳芸将剣実鉄黒亜晋円寿弥会県発塩来検険条礼戸誉単学覚応万与両乗仏伝価児処号図団圧増壮声売変奥嬢宝写尽届峡巌帯庁当従恋悦拝拡挙数旧晩曽楽様権歓歩歴毎気涙温満滝焼献瑶畳穂経継緑縄聴脳舎蔵薫虫装訳読譲賛軽郷酔釈録隠雑霊静頼顕駅験髪鴎麦黙齢絵紗",
                               "關廣瀨豐涉邊澤齊齋龍櫻惠榮濱德藝將劍實鐵黑亞晉圓壽彌會縣發鹽來檢險條禮戶譽單學覺應萬與兩乘佛傳價兒處號圖團壓增壯聲賣變奧孃寶寫盡屆峽巖帶廳當從戀悅拜擴舉數舊晚曾樂樣權歡步歷每氣淚溫滿瀧燒獻瑤疊穗經繼綠繩聽腦舍藏薰蟲裝譯讀讓贊輕鄉醉釋錄隱雜靈靜賴顯驛驗髮鷗麥默齡繪紗")))
_AUTO = ROOT / "work" / "aliases_auto.json"
learned = json.loads(_AUTO.read_text(encoding="utf-8")) if _AUTO.exists() else {}
_CJK = re.compile(r"^[\u3400-\u9fff]{2,5}$")


def _fallback(name, region):
    """a Chinese-character name the index does not know: try Korean reading (hanja -> hangul vs the ko names)
    and pinyin (vs romanised names of Chinese / Taiwanese players). Accept only a unique match."""
    if not _CJK.match(name):
        return None
    hits = set()
    try:
        import hanja
        hg = hanja.translate(name, "substitution")
        hits |= {i for i in _IDX.get(norm(hg), []) if _P[i].get("region") == "KR"}
    except Exception:
        pass
    try:
        from pypinyin import lazy_pinyin
        py = "".join(lazy_pinyin(name))
        hits |= {i for i in _IDX.get(norm(py), []) if _P[i].get("region") in ("CN", "TW") and not _P[i].get("zh_tw")}
    except Exception:
        pass
    if region:
        hits = {i for i in hits if _P[i].get("region") == region} or hits
    return hits.pop() if len(hits) == 1 else None


def resolve(name, region=None, gender=None, seen_in=None):
    if not name or name in ("未定", "待考", "TBD"):
        return None
    ids = _IDX.get(norm(name), []) or _IDX.get(norm(name.translate(JP2T)), [])
    if not ids and name in learned:
        ids = [learned[name]]
    if not ids:
        pid = _fallback(name, region)
        if pid:
            learned[name] = pid
            ids = [pid]
    if len(ids) > 1:
        narrowed = [i for i in ids if (not region or _P[i].get("region") == region) and (not gender or _P[i].get("gender") == gender)]
        ids = narrowed if narrowed else ids
    if len(ids) == 1:
        return ids[0]
    unresolved.setdefault(name, {"ambiguous": ids, "seen_in": []} if ids else {"seen_in": []})
    if seen_in and seen_in not in unresolved[name]["seen_in"]:
        unresolved[name]["seen_in"].append(seen_in)
    return None


def display(pid, lang="zh_tw"):
    row = _P.get(pid) or {}
    return row.get(lang) or row.get("zh_tw") or row.get("en")


def save_unresolved():
    _UNRES.write_text(json.dumps(unresolved, ensure_ascii=False, indent=1), encoding="utf-8")
    _AUTO.write_text(json.dumps(learned, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(unresolved)
