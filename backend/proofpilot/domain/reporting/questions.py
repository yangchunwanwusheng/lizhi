"""复盘只认原题：同一道题答过几次、给过几级提示，都归到最初那一问。原始记录不改，只改复盘看到的视图。"""

from __future__ import annotations

import re

from proofpilot.domain import guide, live_dialogue
from proofpilot.domain.interview_modules import ENGLISH_HOSTS, NEXT_UP
from proofpilot.domain.interview_timeline import answer_positions

# 面试官换题、放慢和收口时说的固定话。它们只是接话，不是题目。
_SAID = sorted({
    line for group in (guide.LET_GO, (guide.SLOWER, guide.EASIER, guide.HARDER, guide.BACK, live_dialogue._MOVE_ALONG, live_dialogue._SWITCH,
                                      live_dialogue._LET_GO), zip(*live_dialogue._HEARD, strict=True), zip(*live_dialogue._ASIDE, strict=True))
    for pair in group for line in pair
}, key=len, reverse=True)
_HANDOVERS = sorted((line for pair in NEXT_UP.values() for line in pair), key=len, reverse=True)
_HOSTS = "|".join(map(re.escape, ENGLISH_HOSTS))
_CHAT = re.compile(
    rf"我是(?:{_HOSTS})[，。]|I'm (?:{'|'.join(map(re.escape, ENGLISH_HOSTS.values()))})\.\s*"
    r"|你好，[^。？?]{0,40}。|这(?:部分|个方向)(?:先|就)到这里。|我这边先问到这里。"
    # 复述他刚说过的话再收口：“好，异常类型由调用方指定，我清楚了。”
    r"|(?:好的?|嗯|行|明白了?)[，,][^。？?！!]{2,60}?(?:清楚|明白|有数|记下|了解)了。")


def bare_question(text: str, reply: str = "") -> str:
    """去掉题目前面的接话，只留题目。题设条件和“看下面这段代码”要留着，去掉就看不懂在问什么。"""
    rest = (text or "").strip()
    if reply and rest.startswith(reply):
        rest = rest[len(reply):].lstrip("。.，, ") or rest
    for line in _HANDOVERS:
        _, found, after = rest.partition(line)
        if found and after.strip():
            rest = after.strip()
            break
    while True:
        said = next((line for line in _SAID if rest.startswith(line)), "")
        cut = len(said) or (found.end() if (found := _CHAT.match(rest)) else 0)
        if not cut or not rest[cut:].strip():
            return rest
        rest = rest[cut:].strip()


def _given(turn):
    return (((turn.get("decision") or {}).get("help") or {}).get("level")) or 0


def with_questions(turns):
    """给每轮附上review：回答的是哪道原题、原题怎么问、作答之前提示到第几级。

    只有面试官记下了origin的几轮才并到一起。没有这个字段的旧记录和普通追问还是各算各的。
    """
    roots = {(t.get("session_id"), t["origin"]["question_id"]) for t in turns if t.get("origin")}
    # 撤回重答时，被改回作答的那条操作不算给过提示，那段话是在提示之前说的。
    dropped = {t.get("reclaim_of") for t in turns if t.get("reclaim_of")}
    replies, plain, helped, shown = {}, {}, {}, []
    for turn in turns:
        sid, origin = turn.get("session_id"), turn.get("origin") or {}
        raw = turn.get("question") or ""
        asked = plain.setdefault((sid, raw), bare_question(raw, replies.get(sid, "")))
        key = origin.get("question_id") or turn.get("question_id")
        if (sid, key) not in roots:
            key = turn.get("turn_id")
        text = origin.get("text") or raw
        question = plain.get((sid, text)) or bare_question(text)
        before = max(helped.get((sid, key), 0), (turn.get("assisted") or {}).get("level") or 0)
        review = {"question_id": key, "question": question, "hint": before}
        if asked != question:
            review["asked"] = asked
        shown.append({**turn, "review": review})
        if turn.get("turn_id") not in dropped:
            helped[(sid, key)] = max(helped.get((sid, key), 0), _given(turn))
        replies[sid] = (turn.get("decision") or {}).get("reply") or ""
    return shown


def of(turn):
    """取一轮的复盘视图。没有整理过的记录按它自己的题面和提示级别算。"""
    return turn.get("review") or {
        "question_id": turn.get("turn_id"), "question": bare_question(turn.get("question") or ""),
        "hint": (turn.get("assisted") or {}).get("level") or 0,
    }


def by_question(rows):
    """把有效回答按原题归组，组内按先后，组间按第一次回答的先后。"""
    groups = {}
    for row in rows:
        groups.setdefault(of(row)["question_id"], []).append(row)
    return list(groups.values())


def label_of(positions):
    """第3问；连着答的写成第3～5问，中间隔开的逐个列出。"""
    numbers = sorted(set(positions))
    if len(numbers) > 2 and numbers[-1] - numbers[0] == len(numbers) - 1:
        return f"第{numbers[0]}～{numbers[-1]}问"
    return f"第{'、'.join(map(str, numbers))}问"


def answers_of(group, positions):
    """按先后列出这道题的几次回答，写明哪几次是提示之后说的。"""
    return [{"turn_id": row["turn_id"], "position": positions.get(row["turn_id"]), "hint": of(row)["hint"]} for row in group]


def view(turns, session_id):
    """回读讲评时用：每条有效回答所在的那道题、几次回答和最高提示级别。"""
    from proofpilot.domain.reporting.interview_notes import select_answers

    own = [t for t in turns if t.get("session_id") == session_id]
    seen = own if all("review" in t for t in own) else with_questions(own)
    positions = answer_positions(seen)
    found = {}
    for group in by_question(select_answers(seen, session_id)):
        answers = answers_of(group, positions)
        entry = {"turn_ids": [row["turn_id"] for row in group], "answers": answers, "hint": max(a["hint"] for a in answers)}
        found.update({row["turn_id"]: entry for row in group})
    return found
