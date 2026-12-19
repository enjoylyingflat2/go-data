"""The result table puts the winner first. Only a triangle denotes black."""
import re
from collections import Counter

from common import JP, Table, nearest, observation


def fetch(reader):
    yield JP, reader.get(JP, "nihonkiin_2week")


def parse(page, today):
    slots = Counter()
    day = None
    for row in Table(page).rows:
        if len(row) == 1:
            day = nearest(today, *re.fullmatch(r"(\d+)月(\d+)日", row[0]).groups())
            continue
        event, _, stage = row[0].partition(" ")
        if len(row) == 4:
            _, a, _, b = row
            key = day, event, stage
            if not a and not b:
                slots[key] += 1
            yield observation(day, event, stage, a, b, slot=slots[key] if not a and not b else 0)
        elif len(row) == 6:
            _, left, a, score, right, b = row
            black = 0 if left == "△" else 1 if right == "△" else None
            if score == "不戦勝":
                margin = "F"
            else:
                m = re.fullmatch(r"([黒白])(中押|半目|\d+目半?)", score)
                if not m or black is None or (black == 0) != (m[1] == "黒"):
                    raise ValueError("Unrecognized result or conflicting triangle")
                margin = {"中押": "R", "半目": "0.5"}.get(m[2], m[2].replace("目半", ".5").replace("目", ""))
            yield observation(day, event, stage, a, b, black=black, winner=0, margin=margin)
        else:
            raise ValueError("Unexpected column count")
