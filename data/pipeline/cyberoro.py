"""Same-day results and next pairings from Cyberoro, the Korean Go news site.

Its reports of big matches end with plain lists, online on the evening of the match day:
    ■ 제2회 신한은행 세계기선전 16강전 결과 (왼쪽이 승자)      the winner stands on the left
    韓이원영-中양딩신 : 286수 백불계승
    ■ 제2회 신한은행 세계기선전 8강 대진                         the next pairings
    12월 22일 오전 10시
    韓김명훈-韓이원도
The Korean association's own table has the same games only the next morning."""
import html
import re
from datetime import date, timedelta

from common import articles, links, nearest, observation, plain
from kba import CONFIG, event_of, name, round_name, score, taipei

LIST = "https://www.cyberoro.com/news/news_list.oro"
VIEW = "https://www.cyberoro.com/news/N_news_view.oro?div_no=A1&num="
SKIP = re.compile(r"KBF|바둑리그|신간|포토|아마|인터뷰|칼럼")
FLAG = r"(?:[韓中日臺台越美泰]|베트남|대만|태국|미국|싱가포르|말레이시아|유럽)?\s*"
WHO = FLAG + r"([가-힣]+(?: [가-힣]+){0,2}(?:\([남여]\))?)"
PAIR = re.compile(fr"(?:제?(\d+)국)?\s*(?:\((\d+)월\s*(\d+)일\))?\s*{WHO}\s*(?:-|vs\.?)\s*{WHO}\s*(?::\s*(.*))?", re.I)
CLOCK = r"(?:(오전|오후)\s*)?(\d{1,2})시\s*(?:(\d{1,2})분)?"


def fetch(reader):
    page = reader.get(LIST, "oro_list")
    found = {}
    for path, title in links(page):
        number = re.search(r"news_view.*?[?&;]num=(\d+)", path)
        if number and title.startswith("[") and not SKIP.search(title):
            found.setdefault(number[1], title)
    if not found:
        yield LIST, None
        return
    yield from articles(reader, [(VIEW + n, "oro_" + n) for n in list(found)[:12]])


def lines(page):
    page = re.sub(r"<(script|style)\b.*?</\1>|<!--.*?-->", "", page, flags=re.S | re.I)
    for part in re.split(r"<br\s*/?>|</(?:p|div|td|tr|li|h\d)>|\n", page, flags=re.I):
        text = plain(html.unescape(part))
        if text:
            yield text


def when(text, published):
    """(day, hour, minute) as far as the words say; each part may be None."""
    if m := re.search(r"(\d{1,2})월\s*(\d{1,2})일", text):
        day = nearest(published, m[1], m[2])
    elif m := re.search(r"(?<!\d)(\d{1,2})일", text):
        day = next((d for d in (published + timedelta(days=n) for n in range(28)) if d.day == int(m[1])), None)
    else:
        day = None
    clock = re.search(CLOCK, text)
    if not clock:
        return day, None, None
    hour = int(clock[2]) + (12 if clock[1] == "오후" and int(clock[2]) < 12 else 0)
    return day, hour, int(clock[3] or 0)


def heading(text, last):
    """(event, edition, round) of a list; a short heading ("19일 32강 대진") goes on about the event before it."""
    text = re.sub(r"\([^)]*\)", "", text)
    text = re.split(r"\s*(?:결과|대진|향후|일정)", text)[0].strip()
    if re.match(r"\d+일|\d+강|준?결승", text):
        return last and (*last[:2], round_name(re.sub(r"^\d+일\s*", "", text)))
    event = event_of(text)
    if event and event[0] in CONFIG["events"].values() and "리그" not in text:
        return event


def parse(page, today):
    text = list(lines(page))
    stamp = next((m for t in text if (m := re.search(r"(\d{4})-(\d\d)-(\d\d) 오[전후]", t))), None)
    if not stamp:
        raise ValueError("no date on the article")
    published = date(*map(int, stamp.groups()))
    # the report says "on the 21st ..." when it tells the games of its own day
    of_the_day = any(re.search(fr"(?<!\d){published.day}일", t) for t in text)
    event, kind, day, hour, minute = None, None, None, None, None
    undated, dates, seen = [], {}, set()
    for t in text:
        if re.match(r"[■▣□◆]", t):
            head = t[1:].strip()
            kind = "result" if "승자" in head else "pairing" if "대진" in head else "dates" if "일정" in head else None
            event = heading(head, event)
            day, hour, minute = when(head, published)
            continue
        if not event or not kind:
            continue
        if t.startswith("▲") or len(t) > 60:   # captions and prose: the list is over
            kind = None
            continue
        if kind == "dates":     # 12월 11일(금) 오전 11시30분 : 4강전
            d, h, m = when(t, published)
            if d and ":" in t:
                dates.setdefault(round_name(t.rsplit(":", 1)[1].strip()), (d, h, m))
            continue
        m = PAIR.fullmatch(t)
        if not m:
            d, h, n = when(t, published)
            day, hour, minute = d or day, h if h is not None else hour, n if h is not None else minute
            continue
        game, month, dom, a, b, how = m.groups()
        a, b = name(a), name(b)
        stage = event[2]
        if game:
            stage = ("決賽" if stage.startswith("決賽") else "") + f"第 {game} 局"
        if (kind, stage, a, b) in seen:
            continue
        seen.add((kind, stage, a, b))
        if kind == "pairing":
            row = event[0], stage, a, b, event[1]
            if day:
                yield pairing(row, day, hour, minute)
            else:
                undated.append(row)
            continue
        black, margin, moves = score(how or "")
        if not margin:
            continue
        known = nearest(published, month, dom) if month else None
        row = dict(observation(known or published, event[0], stage, a, b, winner=0, black=black, margin=margin, edition=event[1]), moves=moves)
        # A list may hold the games of several days. Without a date of its own a result belongs to the game already known (run.py).
        yield row if known else dict(row, told=True, back=6, today=of_the_day)
    for row in undated:
        if row[1] in dates:
            yield pairing(row, *dates[row[1]])


def pairing(row, day, hour, minute):
    event, stage, a, b, edition = row
    clock = None
    if hour is not None:
        day, clock = taipei(day, hour, minute)
    return dict(observation(day, event, stage, a, b, edition=edition), time=clock)
