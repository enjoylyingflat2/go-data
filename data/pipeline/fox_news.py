"""Conservative patterns for explicit pairs and ordered elimination lists."""
import re
from datetime import timedelta

from common import NAME, articles, fox_links, nearest, number, observation, plain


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
        for paragraph in paragraphs:
            next_round = re.match(r"明天进行(\d+强)战[^。]*对阵:", paragraph)
            if next_round:
                for a, b in re.findall(fr"({NAME})\s*VS\s*({NAME})", paragraph.split("。")[0], re.I):
                    yield observation(day + timedelta(days=1), event, next_round[1], a, b, edition=edition)
        return
