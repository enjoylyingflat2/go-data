"""A monthly range is an event window, not one game per calendar day."""
import re
from datetime import date

from common import Table, articles, fox_links, number, observation


def fetch(reader):
    yield from articles(reader, [(url, fixture) for url, title, fixture in fox_links(reader)
                                  if re.match(r"\d{4}年\d+月.*赛事.*赛程", title)])


def period(s, year, month):
    match = re.fullmatch(r"(?:(\d+)月)?(\d+)日(?:[–—~至-](?:(\d+)月)?(\d+)日)?", s)
    m1, d1, m2, d2 = (int(x) if x else None for x in match.groups())
    if not m1 and m2 == month and d1 > d2:
        m1 = month - 1 or 12
    m1 = m1 or month
    y1 = year - int(m1 == 12 and month == 1)
    m2 = m2 or m1
    return date(y1, m1, d1), date(y1 + int(m2 < m1), m2, d2 or d1)


def parse(page, today):
    year, month = map(int, re.search(r"(\d{4})年(\d+)月围棋国际赛事", page).groups())
    for row in Table(page).rows:
        if len(row) != 3 or row[0] == "比赛日":
            continue
        start, end = period(row[0], year, month)
        edition = re.match(r"(?:第?([首一二三四五六七八九十\d]+)届|(\d{4})(?:年度|年)?)", row[1])
        name = row[1][edition.end():] if edition else row[1]
        stage = re.search(r"(第.阶段.*|预选.*|本赛.*|总决赛.*)$", name)
        if re.search(r"业余|全民|新闻媒体|文化|智力运动|旅游|少儿|青少年", name):
            continue   # amateur and promotional events are not listed on the site
        yield observation(start, name[:stage.start()] if stage else name, stage[0] if stage else "",
                          end=end, edition=number(edition[1] or edition[2]) if edition else None)
