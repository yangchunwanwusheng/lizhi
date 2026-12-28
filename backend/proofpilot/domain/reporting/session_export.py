"""一场面试的复习笔记。只写学生复习要用的内容，不带记录编号和内部指标。"""

import re

from proofpilot.domain.reporting import questions
from proofpilot.domain.reporting.interview_notes import feedback_text

_REPLY_SOURCE = {"posting": "岗位原文", "company": "公司背景", "hypothetical": "模拟举例", "unknown": "还要向招聘方确认"}


def _quoted(text: str) -> str:
    return "\n".join("> " + line for line in text.splitlines() if line.strip())


def _literal(text: str) -> str:
    """标题由本人随手填写，导出时照字面显示，不让里面的符号变成标记或链接。"""
    return re.sub(r"([\\`*_\[\]<>&#|~$])", r"\\\1", text)


def _code(source: str) -> list[str]:
    fence = "````" if "```" in source else "```"
    return [fence + ("diff" if source.startswith(("---", "diff ", "@@")) else ""), source.rstrip(), fence]


def _point(number: int, point: dict, question: str) -> list[str]:
    lines = [f"### {number}. {question}", "我当时说的：", _quoted(point["quote"]), f"- 缺什么：{point['note']}"]
    if point.get("know"):
        lines.append(f"- 要懂的：{point['know']}")
    lines.append(f"- 今晚做：{point['practice']}")
    if point.get("say"):
        lines.append(f"- 可以这样说：{point['say']}")
    if point.get("variant"):
        lines.append(f"- 换个条件再问：{point['variant']}")
    return lines


def _attempt_label(attempt: dict, receipts: dict) -> str:
    """面试里发起的实战和事后自己练的要分得开。"""
    receipt = attempt.get("challenge_receipt") or receipts.get(attempt.get("id"))
    if not receipt or attempt.get("entry_source") == "report":
        return "实战提交"
    mode = {"vibe": " · Vibe Coding", "code": " · 独立编程"}.get(receipt.get("mode"), "")
    helped = " · 获得帮助" if attempt.get("review_phase") == "guided" or receipt.get("hinted") else ""
    return "面试实战" + mode + helped


def question_notes(root: dict) -> list[str]:
    notes = ["作答前给过提示。"] if root.get("hint") else []
    if root.get("asked"):
        notes.extend(["当时的问法：", _quoted(root["asked"])])
    return notes


def session_markdown(*, profile, turns, feedback, review, corrections, retry_notes, online, waiting, title="", checks=None) -> str:
    """turns是本场全部记录；review按轮次给出题面代码、重答和实战提交。"""
    by_turn = {row["turn_id"]: row for row in review}
    attempts = {row["turn_id"]: list(row.get("attempts", ())) for row in review}
    receipts = {t["challenge_receipt"]["attempt_id"]: t["challenge_receipt"] for t in turns if t.get("challenge_receipt")}
    # 交卷后接着答了追问的，实战结果跟着那一问走，和页面上看到的位置一致。
    handback = {t["return_receipt_id"]: t["turn_id"] for t in turns if t.get("return_receipt_id")}
    for origin, items in list(attempts.items()):
        for attempt in list(items):
            target = handback.get(attempt.get("id"))
            if target and target != origin and attempt.get("entry_source") != "report":
                items.remove(attempt)
                attempts.setdefault(target, []).append(attempt)
    answered = {t["turn_id"]: t for t in turns if t.get("answer_position") and not t.get("muted")}
    target = " · ".join(v for v in (profile.get("company"), profile.get("role")) if v)
    heading = _literal(title) or target
    blocks: list[list[str]] = [["# 面试复盘" + (f" · {heading}" if heading else "")]]
    if title and target:
        blocks.append([target])
    if conclusion := (feedback or {}).get("conclusion"):
        blocks.append([f"## {conclusion['headline']}", conclusion["basis"], "评语由模型根据本场回答写成，请对照原话看。"])
    for change in corrections:
        blocks.append([f"本场更正过分工：{change['name']}，{change.get('duty') or change.get('scope')}。"])
    points = (feedback or {}).get("points", [])
    gaps = [p for p in points if p["kind"] == "gap" and p["turn_id"] in answered]
    if gaps:
        blocks.append(["## 今晚先补"])
        blocks.extend(_point(i, p, p.get("question") or questions.of(answered[p["turn_id"]])["question"]) for i, p in enumerate(gaps, 1))
    if keeps := [p for p in points if p["kind"] == "keep" and p["turn_id"] in answered]:
        blocks.append(["## 答得好的"])
        blocks.extend([_quoted(p["quote"]), p["note"]] for p in keeps)
    if settled := [row for row in (feedback or {}).get("owed", ()) if row["verdict"]]:
        blocks.append(["## 说好复盘再对的"])
        blocks.extend([_quoted(row["said"]), f"{row['text']}这是模型的判断，没有真跑过。"] for row in settled)
    pending = [f"- [ ] {' '.join(t['answer'].split())}" for t in turns
               if t.get("stage_id") == "questions" and not (t.get("control") or t.get("retracted") or t.get("corrected_by") or t.get("muted"))
               and (t.get("reply_source") == "unknown" or t.get("engine") == "local") and t.get("answer")]
    if pending:
        blocks.append(["## 待向招聘方确认", *pending])
    blocks.append(["## 逐题回看"])
    asked = []
    added = {}
    for t in turns:
        if (owner := (t.get("decision") or {}).get("supplement_of")) and t.get("control_text") and not (t.get("retracted") or t.get("muted")):
            added.setdefault(owner, []).append(t["control_text"])
    for turn in turns:
        if turn.get("control") or turn.get("next_action") == "wait":
            continue
        if turn.get("stage_id") == "questions":
            asked.append(turn)
            continue
        key = turn["turn_id"]
        position = turn.get("answer_position")
        replaced = turn.get("corrected_by")
        head = f"第{position}问" if position else ("后来更正过的回答" if replaced else "对话记录")
        item = by_turn.get(key, {})
        root = questions.of(turn)
        lines = [f"### {head} · {root['question']}"]
        if source := item.get("source_diff"):
            lines.extend(["题面代码：", *_code(source)])
        if turn.get("withdrawn"):
            blocks.append([*lines, "这一答已撤回。"])
            continue
        lines.extend(question_notes(root))
        lines.extend(["我的回答：", _quoted(turn.get("answer") or "")])
        if turn.get("muted"):
            blocks.append([*lines, "你停用了这一答，没有评。"])
            continue
        if turn.get("first_said"):
            lines.extend(["后来在案卷里更正过，当时说的是：", _quoted(turn["first_said"])])
        lines.extend((checks or {}).get(key, ()))
        for text in added.get(key, ()):
            lines.extend(["后来补充：", _quoted(text)])
        if replaced:
            lines.append("这段后来更正过，以更正后的回答为准。")
        elif turn.get("retracted"):
            lines.append("这一问的原判断已撤回。")
        else:
            lines.append("讲评：" + feedback_text(turn, feedback, online=online, waiting=waiting))
        if check := turn.get("source_check"):
            lines.append("原函数核对：" + check.get("feedback", ""))
        for i, retry in enumerate(item.get("answers", ()), 1):
            lines.extend([f"第{i}次重答：", _quoted(retry["answer"])])
            if note := retry_notes.get(retry["id"]):
                lines.extend(f"- {label}：{note[key]}" for key, label in
                             (("strength", "变化"), ("priority", "还能改进"), ("next_step", "下一步")) if note.get(key))
        for attempt in attempts.get(key, ()):
            name = attempt.get("title") or "代码练习"
            passed = f"{attempt['passed_count']}/{attempt['total_count']}个用例通过" if attempt.get("total_count") else (
                attempt.get("feedback") or "")
            lines.append(f"{_attempt_label(attempt, receipts)}：{name}　{passed}")
        blocks.append(lines)
    if asked:
        blocks.append(["## 我问面试官的"])
        for turn in asked:
            if turn.get("withdrawn"):
                blocks.append(["- 这一问已撤回"])
                continue
            source = _REPLY_SOURCE.get(turn.get("reply_source"), "对话记录")
            blocks.append([f"- 我问：{turn.get('answer')}", f"- 回应（{source}）：{turn.get('followup_question') or '无'}"])
    return "\n\n".join("\n".join(block) for block in blocks) + "\n"
