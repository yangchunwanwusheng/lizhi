"""引文核对：模型说“依据他这句话”时，逐段在原话里找到位置。找不到就不算依据。"""

from __future__ import annotations

import re

_SKIP = re.compile(r"[\W_]+")
_JOIN = re.compile(r"…+|\.{2,}|\n+")
_CLAUSE = re.compile(r"[，。；！？、：,;!?:\s]+")
SHORTEST = 4


def _flat(text: str) -> tuple[str, list[int]]:
    """去掉标点空白并统一大小写，同时记下每个字在原文里的位置。"""
    chars, places = [], []
    for i, ch in enumerate(text):
        if not _SKIP.fullmatch(ch):
            for one in ch.lower():
                chars.append(one)
                places.append(i)
    return "".join(chars), places


def _find(piece: str, flats) -> dict | None:
    wanted = _flat(piece)[0]
    if len(wanted) < SHORTEST:
        return None
    for key, (body, places) in flats:
        at = body.find(wanted)
        if at >= 0:
            return {"line": key, "start": places[at], "end": places[at + len(wanted) - 1] + 1}
    return None


def locate(quote: str, lines: list[tuple[str, str]]) -> list[dict]:
    """返回引文在各行里的位置。省略号连接的几段分别定位，整段对不上时按分句找，至少七成的字要有出处。"""
    flats = [(key, _flat(text)) for key, text in lines]
    pieces = [p for p in _JOIN.split(quote) if _flat(p)[0]]
    spans, found, total = [], 0, 0
    for piece in pieces:
        size = len(_flat(piece)[0])
        total += size
        if hit := _find(piece, flats):
            spans.append(hit)
            found += size
            continue
        for clause in _CLAUSE.split(piece):
            if hit := _find(clause, flats):
                spans.append(hit)
                found += len(_flat(clause)[0])
    if not total or found / total < 0.7:
        return []
    spans.sort(key=lambda s: (str(s["line"]), s["start"]))
    return [s for i, s in enumerate(spans) if s not in spans[:i]]
