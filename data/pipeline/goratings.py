"""Use the local export produced by parse_goratings.py. Never touch ratings."""
from registry import ROOT, read


def fetch():
    return read(ROOT / "data/work/games.json")


def parse(games, since, pairs):
    for day, black, white, winner, *_ in games:
        if day >= since and (day, tuple(sorted((black, white)))) in pairs:
            if winner not in ("B", "W"):
                raise ValueError("Invalid GoRatings result")
            yield dict(source="goratings", date=day, pair=[black, white], winner=int(winner == "W"),
                       margin="", black=0, url=f"https://www.goratings.org/en/players/{black}.html")
