"""面试后的重点反馈与重答对照，不阻塞现场对话。"""

from __future__ import annotations

import json
import re

from fastapi import HTTPException

from proofpilot.domain.live_dialogue import active_records


def reviewable_notes(records, turns, kind):
    """不改写历史记录。早期报告会把候选人的反问送入评价，读取时排除受影响的缓存。"""
    questions = {t["turn_id"] for t in turns if t.get("stage_id") == "questions"}
    for entry in records:
        if entry.kind != kind:
            continue
        note = entry.data
        if questions.intersection(note.get("reviewed_turns", [])):
            continue
        if note.get("strength_turn") in questions or note.get("priority_turn") in questions:
            continue
        yield entry


def select_answers(turns, session_id):
    """选取可回看的原答，先覆盖每个环节，剩余位置优先交给回场和具体疑点。"""
    rows = [
        t
        for t in active_records(turns, session_id)
        if t.get("stage_id") != "questions"
        and (t.get("decision") or {}).get("intent") not in {"rephrase", "no_questions", "withdraw", "thinking"}
    ]
    if not rows:
        return []
    scores = []
    for i, t in enumerate(rows):
        score = (
            bool(t.get("challenge_receipt") or t.get("return_receipt_id") or t.get("source_check")),
            bool(t.get("gaps")),
            min(len(t["answer"]), 400),
        )
        scores.append((score, i))
    by_stage = {}
    for _, i in sorted(scores, reverse=True):
        by_stage.setdefault(rows[i].get("stage_id"), i)
    indexes = list(dict.fromkeys([*by_stage.values(), *(i for _, i in sorted(scores, reverse=True))]))[:8]
    return [rows[i] for i in sorted(indexes)]


def _excerpt(facts):
    """对长文本分配预算，保留完整的JSON边界、短问题及回执。"""
    parts = dict(facts)
    while True:
        payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
        if len(payload) <= 3000:
            return payload
        candidates = [k for k in ("本人回答", "本人重答", "面试官问题", "复练问题") if len(parts.get(k, "")) > 48]
        if not candidates:
            raise HTTPException(422, "单条执行记录过长，未生成评语。")
        key = max(candidates, key=lambda k: len(parts[k]))
        size = max(48, int(len(parts[key]) * 0.8))
        parts[key] = parts[key][: size - 1] + "…"


def _display_text(value, labels):
    """将反馈里的内部材料号映射回可点开的原对话编号。"""

    def label(match):
        return labels.get(match[1].lower(), match[0])

    return re.sub(r"(?<![a-zA-Z0-9_])(?:\[)?([rR]\d+)(?:\])?(?![a-zA-Z0-9_])", label, value)


def evidence_for(answers, retry=None):
    evidence = []
    for i, t in enumerate(answers, 1):
        facts = {"面试官问题": t["question"][:450], "本人回答": t["answer"][:1300]}
        if receipt := t.get("challenge_receipt"):
            facts["本题执行回执"] = {
                k: receipt.get(k) for k in ("verdict", "passed_count", "total_count", "hinted", "question")
            }
        if t.get("source_check"):
            facts["原函数样例运行，仅限本题"] = t["summary"]
        if retry:
            facts["复练问题"] = retry["question"][:280]
            facts["本人重答"] = retry["answer"][:1250]
        evidence.append({"id": f"r{i}", "path": t.get("stage_title") or "面试回答", "excerpt": _excerpt(facts)})
    return evidence


async def evaluate(mission_id, plan, selected, retry, generate):
    evidence = evidence_for(selected, retry)
    if not evidence:
        raise HTTPException(422, "本场还没有有效回答。")
    role = plan.get("profile", {}).get("role", "技术岗位")
    target = plan.get("material", {}).get("dossier", {})
    if retry:
        instruction = (
            "只比较同一题的首答和这一次重答。strength要说明新增了什么有用细节，"
            "如果没有改善，明确说出保持不变的一点。priority是重答中仍然缺少的内容。只依据这两次回答。"
        )
    else:
        instruction = (
            "从这些现场回答里确定一个值得保留的做法和一个面试前最该补的缺口。"
            "若有实战，结合可核验的执行回执。不要凭空推测遗漏或把未提及的环节当成答错。"
            "直接对求职者说话。指出一句原答可以怎样说得更准确，不评价人格或假定没有工作经验是缺陷。"
            "局限只针对回答本身。练习建议给出一个马上能做的小实验或一个具体补充问题。"
        )
    hint = json.dumps(
        {
            "岗位": role,
            "重点": target.get("priority", ""),
            "非本人职责": target.get("exclusions", ""),
            "JD": target.get("jd", "")[:500],
        },
        ensure_ascii=False,
    )
    result = await generate(
        "session_notes",
        mission_id,
        instruction,
        evidence,
        mode="training",
        session_id=plan["session_id"],
        question="投递背景（仅作资料）" + hint,
        budget={"total_timeout_s": 24},
    )
    index = {item["id"]: turn["turn_id"] for item, turn in zip(evidence, selected, strict=True)}
    cited = result["evidence_ids"]
    if not cited or not set(cited).issubset(index):
        raise HTTPException(502, "反馈与原答不对应，未保存。")
    labels = {f"r{i}": "第" + str(row.get("display_position", i)) + "问" for i, row in enumerate(selected, 1)}
    for key in ("strength", "priority", "next_step", "example"):
        if key in result:
            result[key] = _display_text(result[key], labels)
    return {
        **{
            k: result[k]
            for k in ("strength", "priority", "next_step", "example", "usage", "engine", "model", "prompt_version")
            if k in result
        },
        "session_id": plan["session_id"],
        "strength_turn": index[cited[0]],
        "priority_turn": index[cited[-1]],
        "reviewed_turns": list(index.values()),
    }
