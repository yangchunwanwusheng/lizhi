"""面试后的重点反馈与重答对照，不阻塞现场对话。"""

from __future__ import annotations

import json
import re
from collections import defaultdict

from fastapi import HTTPException

from proofpilot.domain.live_dialogue import active_records
from proofpilot.domain.reporting.episode_review import review_episode


def reviewable_notes(records, turns, kind):
    """只回读仍能定位到同一场全部有效来源的反馈，不改写历史记录。"""
    sessions = defaultdict(list)
    for turn in turns:
        sessions[turn.get("session_id")].append(turn)
    valid = {}
    for sid, rows in sessions.items():
        valid.update({t["turn_id"]: sid for t in select_answers(rows, sid)})
    for entry in records:
        if entry.kind != kind:
            continue
        note = entry.data
        refs = set(note.get("reviewed_turns", [])) | set(note.get("related_turns", []))
        refs.update(note[key] for key in ("strength_turn", "priority_turn") if note.get(key))
        if not refs or not refs.issubset(valid):
            continue
        sources = {valid[key] for key in refs}
        if len(sources) != 1 or ("session_id" in note and note["session_id"] not in sources):
            continue
        yield entry


def select_answers(turns, session_id):
    """按本场顺序保留全部有效原答。材料块预算在送审时处理。"""
    excluded = {"rephrase", "clarify_question", "ask_employer", "no_questions", "withdraw", "thinking"}
    return [
        t
        for t in active_records(turns, session_id)
        if t.get("stage_id") != "questions"
        and (t.get("decision") or {}).get("intent") not in excluded
        and (t.get("answer") or "").strip()
    ]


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

    return re.sub(r"(?<![a-zA-Z0-9_])(?:\[)?([rRtT]\d+(?:p\d+)?)(?:\])?(?![a-zA-Z0-9_])", label, value)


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


async def evaluate(mission_id, plan, selected, retry, generate, excluded_pairs: list[tuple[str, str]] | None = None):
    """同题重答保留原工作流，整场复盘逐行定位来源。"""
    if not selected:
        raise HTTPException(422, "本场还没有有效回答。")
    if select_answers(selected, plan["session_id"]) != selected:
        raise HTTPException(409, "本场有效回答已经变化，请刷新后重试。")
    role = plan.get("profile", {}).get("role", "技术岗位")
    target = plan.get("material", {}).get("dossier", {})
    hint = "投递背景（仅作资料）" + json.dumps(
        {
            "岗位": role,
            "重点": target.get("priority", ""),
            "非本人职责": target.get("exclusions", ""),
            "JD": target.get("jd", "")[:500],
        },
        ensure_ascii=False,
    )
    if retry:
        if len(selected) != 1 or retry.get("review_turn_id", selected[0]["turn_id"]) != selected[0]["turn_id"]:
            raise HTTPException(409, "重答与本题不匹配。")
        result = await generate(
            "session_notes",
            mission_id,
            "只比较同一题的首答和这一次重答。strength要说明新增了什么有用细节，"
            "如果没有改善，明确说出保持不变的一点。priority是重答中仍然缺少的内容。只依据这两次回答。",
            evidence_for(selected, retry),
            mode="training",
            session_id=plan["session_id"],
            question=hint,
            budget={"total_timeout_s": 24},
        )
        if set(result.get("evidence_ids") or []) != {"r1"}:
            raise HTTPException(502, "反馈与原答不对应，未保存。")
        turn_id = selected[0]["turn_id"]
        labels = {"r1": f"第{selected[0].get('display_position', 1)}问"}
        sources = {"strength_turn": turn_id, "priority_turn": turn_id, "reviewed_turns": [turn_id]}
    else:
        result, labels, sources = await review_episode(
            mission_id, plan["session_id"], selected, hint, generate, excluded_pairs
        )
    for key in ("strength", "priority", "next_step", "example"):
        if result.get(key):
            result[key] = _display_text(result[key], labels)
    return {
        **{
            k: result[k]
            for k in ("strength", "priority", "next_step", "example", "usage", "engine", "model", "prompt_version")
            if k in result
        },
        "session_id": plan["session_id"],
        **sources,
    }
