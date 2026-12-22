"""Shared HTTP transport, HTML primitives and observation format."""
import html
import re
import time
import unicodedata
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

FOX = "https://www.foxwq.com/news/index.html"
JP = "https://www.nihonkiin.or.jp/match/2week.html"
TW = "https://www.haifong.org/"
RANK = r"[初一二三四五六七八九1-9]段"
NAME = r"[\u3400-\u9fff\uf900-\ufaff]{2,6}" + RANK


class Reader:
    def __init__(self, samples=None):
        self.samples = samples
        self.cache = {}
        self.last = 0

    def post(self, url, data):
        return self.get(url, "", data)

    def get(self, url, fixture, data=None):
        if self.samples:
            return (self.samples / (fixture + ".html")).read_text(encoding="utf8")
        key = (url, str(data))
        if key in self.cache:
            return self.cache[key]
        for attempt in range(3):
            time.sleep(max(0, self.last + 1.2 * (2 ** attempt) - time.monotonic()))
            try:
                send = requests.get if data is None else lambda u, **kw: requests.post(u, data=data, **kw)
                response = send(url, timeout=(5, 20), headers={
                    "User-Agent": "Mozilla/5.0 (compatible; go-schedule-bot/1.0)"
                })
                response.raise_for_status()
                try:
                    self.cache[key] = response.content.decode("utf-8-sig")
                except UnicodeDecodeError:
                    if "cyberoro" not in url:
                        raise
                    self.cache[key] = response.content.decode("cp949", "replace")   # the one source not in UTF-8
                return self.cache[key]
            except requests.RequestException:
                if attempt == 2:
                    raise
            finally:
                self.last = time.monotonic()


def plain(s):
    text = html.unescape(re.sub(r"<[^>]+>", "", s))
    return " ".join(unicodedata.normalize("NFKC", text).split())


def links(page):
    for path, text in re.findall(r"""<a\b[^>]*?\bhref=["']([^"']+)["'][^>]*>(.*?)</a>""", page, re.S | re.I):
        if plain(text):
            yield path, plain(text)


def fox_links(reader):
    for path, title in links(reader.get(FOX, "foxwq_news_tw")):
        match = re.fullmatch(r"/news/listid/id/(\d+)\.html", path)
        if match:
            yield urljoin(FOX, path), title, "foxwq_" + match[1]


def articles(reader, pages):
    for url, fixture in pages:
        if reader.samples and not (reader.samples / (fixture + ".html")).exists():
            continue
        try:
            page = reader.get(url, fixture)
        except (requests.RequestException, UnicodeError, OSError):
            page = None
        yield url, page


class Table(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.rows = []
        self.cell = None
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(plain("".join(self.cell)))
            self.cell = None
        if tag == "tr" and self.row:
            self.rows.append(self.row)


def nearest(today, month, day):
    candidates = []
    for year in range(today.year - 1, today.year + 2):
        try:
            candidates.append(date(year, int(month), int(day)))
        except ValueError:
            pass
    return min(candidates, key=lambda d: abs((d - today).days))


def number(s):
    if s.isdigit():
        return int(s)
    digits = "零一二三四五六七八九"
    if "十" in s:
        a, b = s.split("十")
        return digits.index(a or "一") * 10 + digits.index(b or "零")
    return digits.index(s.replace("首", "一"))


def observation(day, event, round_name, a="", b="", *, black=None, winner=None,
                margin="", edition=None, end=None, slot=0):
    # Sides are indices into the original pair. Unknown colors stay null.
    return dict(date=day.isoformat(), event=event, round=round_name, pair=[a, b],
                black=black, winner=winner, margin=margin, edition=edition,
                end=end.isoformat() if end else None, slot=slot)
