"""一道题能拿来对照的依据：题面源码、面试官假设的改动、真跑出来的结果。"""

from __future__ import annotations

import ast
import json

from proofpilot.domain import live_check
from proofpilot.domain.reporting import questions
from proofpilot.domain.reporting.code_words import Sources

LIMIT = 3000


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
    """这道题里说过的话，跑出来是什么结果。说不出在哪种情形下、实际看到什么的，不能拿来说他错。"""
    ids = {row["turn_id"] for row in group}
    for row in ran or ():
        if row.get("turn_id") not in ids and row.get("answer_turn") not in ids:
            continue
        seen = row.get("outcome") or row.get("observed") or ""
        when = row.get("scene") or "，并且".join(row.get("when") or ())
        # 结果长到念不出来（比如整张表都变了），他对照不了，只留在当场核对那一节里看。
        if row.get("kind") == "holds" or seen and len(when) + len(seen) <= live_check.LONGEST:
            yield row, when, seen


def _verdict(row, when, seen):
    if row.get("kind") == "holds":
        return "跑出来确实如此"
    return f"{'大体是这样，不过有一种情形不一样' if row.get('kind') == 'partial' else '跑出来不是这样'}：{when}{'时，' if when else ''}{seen.rstrip('。')}"


def against(group, ran):
    """当场核对过、跑出来和他说的不一样的那几句，连同是不是整句都不对。"""
    return [(f"你说的“{row.get('quote', '')}”当场核对过，{_verdict(row, when, seen)}。", row.get("kind") != "partial")
            for row, when, seen in _checked(group, ran) if row.get("kind") != "holds"]


def _ran(group, ran):
    """只取这道题里说过的话跑出来的结果。对不上的写明是哪种情形、实际看到什么。"""
    lines = []
    for row, when, seen in _checked(group, ran):
        which = "改过的那一版" if row.get("altered") else "原来的代码"
        lines.append(f"他说“{row.get('quote', '')}”。拿{which}跑，{_verdict(row, when, seen)}。")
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
