"""Korean Baduk Association: finished games (one table row each, winner first) and the month calendar with start times.

Results:  POST diary_in.asp pageNo=n      date | 제2회 신한은행 세계 기선전 32강 | winner | loser | 224수 백 불계승
Calendar: POST schedule_in.asp            14:00 28회 농심신라면배 9국(ㅇ변상일:시바노 도라마루)     ㅇ = broadcast online, not the winner
Korean time is one hour ahead of Taiwan. Events of the association's own league and youth trials are not listed on the site."""
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from common import observation, plain

BASE = "https://www.baduk.or.kr/record/"
CONFIG = json.loads((Path(__file__).with_name("korea.json")).read_text(encoding="utf8"))
KEYS = sorted(CONFIG["events"], key=len, reverse=True)
PAUSE = 25  # seconds
PAGES = 60   # ten rows a page; a busy fortnight fills about thirty


def rows(page):
    body = page[page.find("<tbody"):]
    return [[plain(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)] for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)]


def patient(reader, page, data):
    """From abroad the site drops every fifth page or so; a pause is enough to be let in again."""
    try:
        return reader.post(BASE + page, data)
    except requests.RequestException:
        time.sleep(PAUSE)
        return reader.post(BASE + page, data)


def fetch(reader):
    if reader.samples:
        for url, name in ((BASE + "diary.asp", "kba_diary_in"), (BASE + "schedule.asp", "kba_schedule_in")):
            if (reader.samples / (name + ".html")).exists():
                yield url, reader.get(url, name)
        return
    oldest, failed = None, 0
    for n in range(1, PAGES + 1):
        try:
            page = patient(reader, "diary_in.asp", {"pageNo": n})
        except (requests.RequestException, UnicodeError):
            yield f"{BASE}diary.asp?pageNo={n}", None   # one lost page is reported, the others still count
            failed += 1
            if failed == 3:   # three in a row: the site is down
                break
            continue
        found = [r[0] for r in rows(page) if len(r) == 5 and re.fullmatch(r"\d{4}-\d\d-\d\d", r[0])]
        if not found:
            yield f"{BASE}diary.asp?pageNo={n}", None
            failed += 1
            if failed == 3:
                break
            continue
        failed = 0
        yield BASE + "diary.asp", page
        newest = max(found, default="")
        oldest = oldest or newest
        if (date.fromisoformat(oldest) - date.fromisoformat(min(found))).days > 16:
            break
    else:
        yield BASE + "diary.asp?incomplete", None
    try:
        yield BASE + "schedule.asp", patient(reader, "schedule_in.asp", {})
    except (requests.RequestException, UnicodeError):
        yield BASE + "schedule.asp", None


def event_of(title):
    """(site event name or None, edition, round in Chinese); None = deliberately not listed"""
    if any(k in title for k in CONFIG["not_listed"]):
        return None
    edition = re.match(r"제?(\d+)[회기]\s*", title)
    rest = title[edition.end():] if edition else re.sub(r"^\d{4}(?:-\d{4})?\s*", "", title)
    key = next((k for k in KEYS if rest.startswith(k)), None)
    stage = re.search(r"(?:통합\s*)?(예선.*|본선.*|결승.*|준결승.*|도전.*|승자.*|패자.*|\d+(?:-\d+)?강.*|\d+국.*|\d+R.*|\d+-\d+$|\d+라운드.*)$", rest)
    return CONFIG["events"][key] if key else rest, int(edition[1]) if edition else None, round_name(stage[1] if stage else "")


def round_name(s):
    s = re.sub(r"\(최종국\)", "", s).strip()
    if m := re.match(r"(?:본선\s*)?(\d+)(?:-\d+)?강", s):   # "본선 16강" is the last 16, not just "main draw"
        return {"4": "準決賽", "8": "八強"}.get(m[1], m[1] + "強")
    if m := re.match(r"결승\s*(?:\d번기)?\s*(?:제?(\d)국)?", s):
        return "決賽" + (f"第 {m[1]} 局" if m[1] else "")
    if m := re.match(r"도전.*?(\d)국", s):
        return f"挑戰賽第 {m[1]} 局"
    if m := re.match(r"본선\s*(\d+)국|(\d+)국", s):
        return f"第 {m[1] or m[2]} 局"
    if m := re.match(r"(\d+)R|(\d+)라운드", s):
        return f"第 {m[1] or m[2]} 輪"
    if m := re.match(r"(\d+)-(\d+)$", s):
        return f"第 {m[1]} 輪"
    return {"예": "預選", "본": "本賽", "준": "準決賽"}.get(s[:1], "")


def name(s):
    return re.sub(r"^[ㅇᄋ○]\s*", "", s).strip()


def score(how):
    """"286수 백불계승" -> (seat of black when the winner sits first, margin, moves)"""
    color = re.search(r"(흑|백)", how)
    points = re.search(r"(\d+(?:\.\d+)?)집\s*승", how)
    margin = "R" if re.search(r"불계\s*승", how) else "T" if "시간승" in how else "F" if "기권승" in how else points[1] if points else ""
    moves = re.match(r"(\d+)수", how)
    return None if not color else int(color[1] == "백"), margin, int(moves[1]) if moves else None


def taipei(day, hh, mm):
    """Korea is an hour ahead: half past midnight there is still the day before here."""
    t = datetime(day.year, day.month, day.day, int(hh), int(mm)) - timedelta(hours=1)
    return t.date(), t.strftime("%H:%M")


def parse(page, today):
    table = [r for r in rows(page) if len(r) == 5 and re.fullmatch(r"\d{4}-\d\d-\d\d", r[0])]
    for day, title, winner, loser, how in table:
        event = event_of(title)
        if not event or re.search(r"&|\(아마", winner + loser):   # pairs and amateurs have no page on the site
            continue
        black, margin, moves = score(how)
        yield dict(observation(date.fromisoformat(day), event[0], event[2], name(winner), name(loser), winner=0, edition=event[1],
                               black=black, margin=margin), moves=moves)
    if table:
        return
    year, month = re.search(r'class="year">(\d{4})년', page), re.search(r'class="on"[^>]*>\s*(?:<button[^>]*>)?\s*(\d+)월', page)
    for block in re.findall(r"<li[^>]*>\s*<span class=\"dateNum[^\"]*\">(.*?)</li>", page, re.S):
        n = int(re.match(r"\d+", block)[0])
        day = date(int(year[1]) if year else today.year, int(month[1]) if month else today.month, n)
        text = re.sub(r"<[^>]+>", "\n", block)
        # "10:00 2회 신한은행 세계기선전 32-1강": no names yet, but the starting time of the day's session
        for hh, mm, title in re.findall(r"(\d\d):(\d\d):?\s*([^()\n]+?)\s*(?=\n|$)", text):
            event = event_of(title.strip())
            if event and event[0] in CONFIG["events"].values() and "리그" not in title:
                d, t = taipei(day, hh, mm)
                yield dict(observation(d, event[0], event[2], edition=event[1], end=d), time=t)
        for hh, mm, title, a, b in re.findall(r"(\d\d):(\d\d):?\s*([^()<>]*?)\(([^():<>]+):([^():<>]+)\)", text):
            event = event_of(" ".join(title.split()))
            # team matches (league clubs, pairs) are not games between two players
            if not event or "리그" in title or "&" in a + b:
                continue
            d, t = taipei(day, hh, mm)
            yield dict(observation(d, event[0], event[2], name(a), name(b), edition=event[1]), time=t)
