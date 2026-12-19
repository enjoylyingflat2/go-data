"""Read dated score blocks only, never infer winners from headlines."""
import re
from datetime import date

from common import NAME, TW, articles, links, nearest, observation, plain


def fetch(reader):
    pages = {}
    for url, title in links(reader.get(TW, "haifong_home")):
        if re.fullmatch(r"https://(?:www\.)?haifong\.org/news/content/[A-Fa-f0-9]+", url):
            if not re.search("公告|簡章", title):
                article = url.split("/")[-1]
                pages[url] = "haifong_news_kiseon" if article == "5FA4EC10B67908FE03D01459B044AE53" else article
    yield from articles(reader, list(pages.items())[:10])


def parse(page, today):
    title = re.search(r"<title[^>]*>.*?(\d{4})/(\d+)/(\d+)", page, re.S)
    paragraphs = re.findall(r"<p\b[^>]*>(.*?)</p>", page, re.S | re.I)
    event = re.search(r"第(\d+)[屆期]([\w「」『』・]+?)(?=今|昨|於|在|[,，。])",
                      " ".join(map(plain, paragraphs[:3])))
    if not title or not event:
        return
    published = date(*map(int, title.groups()))
    current = None
    for block in paragraphs:
        for line in re.split(r"<br\s*/?>", block, flags=re.I):
            text = plain(line)
            header = re.fullmatch(r"(\d+)/(\d+)\s*:\s*(.{1,24}?)(?:成績|賽果|結果)", text)
            if header:
                current = nearest(published, header[1], header[2]), header[3]
                continue
            if re.match(r"\d+/\d+", text):
                current = None
            match = re.fullmatch(fr"({NAME})\s*持([黑白])(中盤|半目|\d+(?:\.\d+)?目|超時)勝\s*({NAME})", text)
            if current and match:
                margin = {"中盤": "R", "半目": "0.5", "超時": "T"}.get(match[3], match[3].rstrip("目"))
                yield observation(current[0], event[2], current[1], match[1], match[4],
                                  black=int(match[2] == "白"), winner=0, margin=margin, edition=int(event[1]))
