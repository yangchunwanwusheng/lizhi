"""一道题能拿来对照的依据：题面源码、面试官假设的改动、真跑出来的结果。"""

from __future__ import annotations

import ast
import asyncio
import json
import re
from dataclasses import dataclass

from sqlalchemy import select

from proofpilot.domain import duel, live_check
from proofpilot.domain.reporting import questions
from proofpilot.domain.reporting.code_words import Sources

LIMIT = 3000
# 他说了某个调用会得到什么，比如“pluralize("blorp")出来还是blorp”。这是跑一遍才知道对错的话。
_CALLED = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_.]*\([^()]*['\"“‘\d][^()]*\)")


_RESULT = re.compile(r"返回|得到|变成|出来|还是|结果|输出|等于|报错|抛")


# 散场时最后一句常常还在跑，等它跑完再讲评，不然讲评和跑出来的结果各说各的。
WAIT = 30


async def heard(db, session_id):
    """当场核对过的话，连同没有结论的。大意和跑出来一致的算站得住。等不到结果的先不说。"""
    if task := live_check._tasks.get(session_id):
        await asyncio.wait({task}, timeout=WAIT)
    found = await live_check.report(db, session_id)
    known = {row["id"] for row in found}
    rows = await db.execute(select(live_check.LiveCheck, duel.Duel).join(duel.Duel, duel.Duel.id == live_check.LiveCheck.duel_id)
                            .where(live_check.LiveCheck.session_id == session_id).order_by(live_check.LiveCheck.created_at))
    return found + [{"id": row.id, "turn_id": row.turn_id, "quote": row.quote, "kind": "holds" if row.fair == "same" else "unsure"}
                    for row, said in rows if row.id not in known and said.state != "running"]


def probe_of(plan, group):
    """屏幕上摆着源码的环节才有。换过题目的那几轮不拿这段源码去评。"""
    stage = next((s for s in plan.get("stages", ()) if s.get("id") == group[0].get("stage_id")), {})
    probe = stage.get("probe") or {}
    shown = any(not row.get("probe_id") or row["probe_id"] == probe.get("probe_id") for row in group)
    return probe if probe.get("before_code") and shown else {}


def _fit(code, diff):
    """源码太长时先去掉函数说明，再取改动附近的一段，不从头硬截。"""
    if len(code) <= LIMIT:
        return code
    lines = code.splitlines()
    try:
        node = ast.parse(code).body[0]
        if ast.get_docstring(node):
            doc = node.body[0]
            lines = lines[:doc.lineno - 1] + lines[doc.end_lineno:]
    except (SyntaxError, ValueError, AttributeError, IndexError, TypeError):
        pass  # 不是能单独解析的Python就按行取
    removed = [line[1:].strip() for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]
    center = next((i for i, line in enumerate(lines) if line.strip() and line.strip() in removed), 0)
    first = last = center
    size = len(lines[center]) if lines else 0
    while size < LIMIT - 60 and (first > 0 or last < len(lines) - 1):
        for step in (first - 1, last + 1):
            if 0 <= step < len(lines) and not first <= step <= last:
                if size + len(lines[step]) + 1 > LIMIT - 60:
                    return _marked(lines, first, last)
                size += len(lines[step]) + 1
                first, last = min(first, step), max(last, step)
    return _marked(lines, first, last)


def _marked(lines, first, last):
    kept = "\n".join(lines[first:last + 1])[:LIMIT - 60]
    return ("# 前面略\n" if first else "") + kept + ("\n# 后面略" if last < len(lines) - 1 else "")


def _checked(group, ran):
    """这道题里说过的话，跑出来是什么结果。只有真说错了的才算说错，没有结论的不评对错。"""
    ids = {row["turn_id"] for row in group}
    return [row for row in ran or () if row.get("turn_id") in ids or row.get("answer_turn") in ids]


def proven(group, ran):
    """这道题里有没有哪句话跑出过结论。没跑出结论的不算。"""
    ids = {row["turn_id"] for row in group}
    return any(row.get("turn_id") in ids and row.get("kind") != "unsure" for row in ran or ())


def explained(group, ran):
    """这道题就是请他找原因的，而且他指对了。"""
    ids = {row["turn_id"] for row in group}
    return any(row.get("answer_turn") in ids and row.get("turn_id") not in ids and row.get("verdict") == "right" for row in ran or ())


def _verdict(row):
    kind = row.get("kind")
    if kind == "unsure":
        return "这句没能用代码核对"
    if kind == "holds":
        return "确实是这样"
    when = row.get("scene") or "，并且".join(row.get("when") or ())
    seen = (row.get("outcome") or row.get("observed") or "").rstrip("。")
    # 结果长到念不出来（比如整张表都变了），这里只说有出入，细节在当场核对那一节里看。
    if not seen or len(when) + len(seen) > live_check.LONGEST:
        return "大体是这样，有一种情形不一样，见当场核对" if kind == "partial" else "和说的不一样，见当场核对"
    return f"{'大体是这样，有一种情形不一样' if kind == 'partial' else '不是这样'}：{when}{('，' if row.get('scene') else '时，') if when else ''}{seen}"


def _unrun(group, ran):
    """说了某个调用会得到什么、却没有拿去跑的那一句。最多挑一句。"""
    checked = [row.get("quote") or "" for row in _checked(group, ran)]
    for row in group:
        for part in re.split(r"[。！？；\n]", row.get("answer") or ""):
            if _CALLED.search(part) and _RESULT.search(part) and not any(quote and (quote in part or part.strip() in quote) for quote in checked):
                return next((c for c in part.split("，") if _CALLED.search(c)), part).strip()
    return ""


@dataclass(frozen=True)
class Remark:
    """他说过、又有核对结果的一句，和写进讲评的那句话。"""

    line: str
    said: str
    kind: str  # holds、fails、partial、unsure
    claim: str = ""
    fixed: bool = False  # 面试官请他找原因，他当场指对了
    practice: str = ""

    @property
    def wrong(self):
        return self.kind == "fails"

    def about(self, text):
        """这几个字说的是不是这一句。"""
        mine, words = marks(self.said) | marks(self.claim), marks(text)
        return bool(words) and len(words & mine) * 2 >= min(len(words), len(mine))


def marks(text):
    """拆成能对照的字眼：英文和数字按词，中文按字，虚字不算。"""
    return set(re.findall(r"[a-z0-9_]+|[一-鿿]", (text or "").lower())) - set("的了吗呢吧啊你他我它是在和与或有没不被把就都也还这那个")


def remarks(group, ran):
    """写进讲评的核对结果。他在别的题上解释原因的，不算这道题说错。"""
    ids, found = {row["turn_id"] for row in group}, []
    for row in _checked(group, ran):
        if row.get("turn_id") not in ids:
            continue
        said, kind = row.get("quote") or "", row.get("kind")
        fixed = kind == "fails" and row.get("verdict") == "right"
        line = f"你说的“{said}”，" + (f"{_verdict(row)}。" if kind == "unsure" else f"当场跑过，结果{_verdict(row)}。") + ("后来请你找原因，你指对了是哪一步。" if fixed else "")
        when = row.get("scene") or "，并且".join(row.get("when") or ())
        practice = (f"对着代码走一遍“{when}”这种情形，说清是哪一步让结果和你想的不一样。" if when and len(when) <= 60
                    else "打开当场核对那一节，对着代码把跑出来的情形走一遍，说清是哪一步让结果和你想的不一样。")
        found.append(Remark(line, said, kind, row.get("text") or "", fixed, practice))
    if left := _unrun(group, ran):
        found.append(Remark(f"你说的“{left}”，这句没能用代码核对。", left, "unsure"))
    return found


def _ran(group, ran):
    """交给模型看的核对结果。"""
    lines = [f"他说“{row.get('quote', '')}”。拿{'改过的那一版' if row.get('altered') else '原来的代码'}跑，结果{_verdict(row)}。"
             if row.get("kind") != "unsure" else f"他说“{row.get('quote', '')}”。{_verdict(row)}。" for row in _checked(group, ran)]
    if explained(group, ran):
        lines.append("上面说错的那句是他前面说的。这一问请他找原因，他指对了是哪一步。")
    return "\n".join(lines)[:LIMIT]


def evidence(plan, group, ran=None):
    """交给讲评和复核的依据。没有源码的环节是空的。"""
    probe = probe_of(plan, group)
    found = []
    if probe:
        diff = probe.get("unified_diff") or ""
        found.append({"id": "code", "path": probe.get("path") or "题面源码", "excerpt": _fit(probe["before_code"], diff)})
        if diff:
            found.append({"id": "diff", "path": "面试官假设的改动", "excerpt": diff[:LIMIT]})
    if result := _ran(group, ran):
        found.append({"id": "ran", "path": "真跑出来的结果", "excerpt": result})
    return [{**item, "source_type": "repository"} for item in found]


def sources(plan, group, rows, ran=None):
    """核对代码写法时能对照的全部原文：依据、题面、本人整场说过的话和他自己交的材料。"""
    probe = probe_of(plan, group)
    return Sources(
        probe.get("before_code", ""), probe.get("after_code", ""), probe.get("unified_diff", ""), probe.get("path", ""), probe.get("symbol", ""),
        _ran(group, ran), json.dumps(plan.get("material") or {}, ensure_ascii=False),
        *(row.get("question") or "" for row in group), *(questions.of(row)["question"] for row in group),
        *(row.get("answer") or "" for row in rows), code=bool(probe),
    )
