"""Results and next pairings from Fox news: explicit pairs, ordered elimination lists, "A beat B" sentences."""
import json
import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from common import NAME, RANK, articles, fox_links, nearest, number, observation, plain

BEAT = "轻取|战胜|击败|力克|险胜|完胜|逆转胜|逆转战胜|力斩|胜"
LOST = "惜败于|败于|负于|不敌|输给|负"
PLACE = "韩国|日本|中国台北|中国|越南|泰国|美国|欧洲"
# what a reporter recalls is not today's result
PAST = re.compile(r"曾|此前|去年|上届|上一[次届]|历史|以往|\d{4}年")


@lru_cache
def known():
    return set(json.loads((Path(__file__).resolve().parents[1] / "master/alias_index.json").read_text(encoding="utf8")))


def ending(words):
    """The player's name at the end of a run of characters: 抽到上上签的王星昊 -> 王星昊."""
    for n in range(min(5, len(words)), 1, -1):
        if words[-n:] in known():
            return words[-n:]


def results(paragraph, day, today, event, round_name, edition):
    dated = re.match(r"(\d+)月(\d+)日", paragraph)
    if dated:
        day = nearest(today, dated[1], dated[2])
    for sentence in re.split("[。;]", paragraph):
        if PAST.search(sentence):
            continue
        for a, rank_a, verb, b in re.findall(
                fr"([\u3400-\u9fff\uf900-\ufaff]{{2,20}})({RANK})(?:执[黑白])?({BEAT}|{LOST})了?(?:{PLACE})?({NAME})", sentence):
            a = ending(a)
            if a:
                # told: read from a sentence, so run.py takes it only if that game is known for that day
                yield dict(observation(day, event, round_name, a + rank_a, b, winner=int(verb in LOST.split("|")), edition=edition), told=True)


def pairings(paragraph, day, event, edition):
    """明天(开始)进行16强战,20日上午对阵:A VS B,C VS D;20日下午:E VS F"""
    stage = re.search(r"进行(\d+强)战", paragraph)
    if not stage:
        return
    text = paragraph[stage.start():].split("。")[0]
    when = day + timedelta(days=1)
    for d, a, b in re.findall(fr"(?:(\d{{1,2}})日(?:上午|下午|晚上?)?(?:对阵)?:)|({NAME})\s*[Vv][Ss]\s*({NAME})", text):
        if d:
            when = next(x for x in (day + timedelta(days=n) for n in range(40)) if x.day == int(d))
        else:
            yield observation(when, event, stage[1], a, b, edition=edition)


def fetch(reader):
    pages = [(url, fixture) for url, title, fixture in fox_links(reader)
             if re.search("战|杯|赛", title) and "赛程" not in title]
    yield from articles(reader, pages[:10])


def parse(page, today):
    paragraphs = [plain(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", page, re.S)]
    for lead in paragraphs:
        m = re.match(r"(\d+)月(\d+)日,(?:“[^”]+”)?第([一二三四五六七八九十\d]+)届"
                     r"([\w]+?)(?:本赛)?(半决赛|首轮|决赛|八强战)", lead)
        if not m:
            continue
        day = nearest(today, m[1], m[2])
        event, edition = m[4], number(m[3])
        paired = re.search(fr"({NAME})[和、]({NAME})分别淘汰({NAME})、({NAME})", lead)
        if paired:
            for i in (1, 2):
                yield observation(day, event, m[5], paired[i], paired[i + 2], winner=0, edition=edition)
        seen = {frozenset((paired[i], paired[i + 2])) for i in (1, 2)} if paired else set()
        for paragraph in paragraphs:
            for row in results(paragraph, day, today, event, m[5], edition):
                if frozenset(row["pair"]) not in seen:
                    seen.add(frozenset(row["pair"]))
                    yield row
            if "对阵" in paragraph:
                yield from pairings(paragraph, day, event, edition)
        return
