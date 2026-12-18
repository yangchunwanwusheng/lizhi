"""面试后的重点反馈与重答对照，不阻塞现场对话。"""

from __future__ import annotations

import json
import re
from collections import defaultdict

from fastapi import HTTPException

from proofpilot.domain.live_dialogue import LENSES, active_records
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
        # 保留结尾的更正和复练题末尾的条件，防止把前半句当成最终回答。
        marker = "…（中间省略）…"
        head = (size - len(marker)) // 2
        parts[key] = facts[key][:head] + marker + facts[key][-(size - head - len(marker)) :]


def _display_text(value, labels):
    """将反馈里的内部材料号映射回可点开的原对话编号。"""

    def label(match):
        return labels.get(match[1].lower(), match[0])

    return re.sub(r"(?<![a-zA-Z0-9_])(?:\[)?([rRtT]\d+(?:p\d+)?)(?:\])?(?![a-zA-Z0-9_])", label, value)


def evidence_for(answers, retry=None):
    """同题对照先保留完整原文，再按序列化后的实际长度限额。"""
    evidence = []
    for i, t in enumerate(answers, 1):
        facts = {"面试官问题": t["question"], "本人回答": t["answer"]}
        if receipt := t.get("challenge_receipt"):
            facts["本题执行回执"] = {
                k: receipt.get(k) for k in ("verdict", "passed_count", "total_count", "hinted", "question")
            }
        if t.get("source_check"):
            facts["原函数样例运行，仅限本题"] = t["summary"]
        if retry:
            facts["复练问题"] = retry["question"]
            facts["本人重答"] = retry["answer"]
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
    if lens := LENSES.get(plan.get("review_lens")):
        hint = f"本次复盘重点：{lens}。先核对这次是否已经讲清，追问围绕同一重点。\n{hint}"
    if retry:
        if len(selected) != 1 or retry.get("review_turn_id", selected[0]["turn_id"]) != selected[0]["turn_id"]:
            raise HTTPException(409, "重答与本题不匹配。")
        evidence = evidence_for(selected, retry)
        result = await generate(
            "session_notes",
            mission_id,
            "只比较同一题的首答和这一次重答。区分补充、更正和没有变化，练习只围绕本人实际参与的部分。",
            evidence,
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
        shown = json.loads(evidence[0]["excerpt"])["本人重答"]
        sample = result.get("example")
        if retry["answer"].strip() == selected[0]["answer"].strip() or not sample or sample not in shown:
            result["example"] = None
        else:
            result["example"] = _spoken_example(sample, [retry["answer"]])
    else:
        result, labels, sources = await review_episode(
            mission_id, plan["session_id"], selected, hint, generate, excluded_pairs
        )
    for key in ("strength", "priority", "next_step"):
        if result.get(key):
            result[key] = _display_text(result[key], labels)
    if not retry:
        _ground_episode(result, selected, sources, excluded_pairs)
    return {
        **{
            k: result[k]
            for k in ("strength", "priority", "next_step", "example", "usage", "engine", "model", "prompt_version")
            if k in result
        },
        "session_id": plan["session_id"],
        **sources,
    }


def _ground_episode(result, selected, sources, excluded_pairs):
    """用原题及核过的原话说明关联；拆开的事件不得借自由文本重新合并。"""
    priority = sources["priority_turn"]
    related = sources["related_turns"]
    positions = {t["turn_id"]: t.get("display_position", i) for i, t in enumerate(selected, 1)}
    answers = {t["turn_id"]: t["answer"].strip() for t in selected}
    # 只有原题之后的回答才可能是“后来补充”。较早的说法可能已被本人修订。
    forward = [key for key in related if positions[key] > positions[priority]]
    backwards_only = bool(related and not forward)
    sources["related_turns"] = related = forward
    original = answers[priority]
    group = {priority, *related}
    complete = group.difference(sources["coverage"]["partial_turns"])
    sample = result.get("example")
    result["example"] = None if sample == original else _spoken_example(sample, [answers[key] for key in complete])

    split = any(group.intersection(pair) for pair in excluded_pairs or ())
    if not related and not split and not backwards_only:
        return
    # 长答只摘模型选中且能核对的原句，避免截掉后半句的限制条件。
    quote = original if len(original) <= 56 else _spoken_example(result.get("priority"), [original])
    anchor = f"回到第{positions[priority]}问。"
    if priority in complete and quote and len(quote) <= 100:
        anchor = f"第{positions[priority]}问你说「{quote.removesuffix('。')}」。"
    focus = next(t for t in selected if t["turn_id"] == priority)
    question = focus["question"].strip()
    prompt = f"「{question}」" if len(question) <= 80 else f"第{positions[priority]}问"
    if backwards_only and not split:
        result["priority"] = f"{anchor}这次回答里，最想让对方记住哪一点？"
        result["next_step"] = f"再答一次{prompt}，先说你最后确认的判断，再说依据。"
        return
    if not related:
        # 结构化引用通过核对也不代表模型没有在自然语言中借用已拆开的分工或数据。
        result["priority"] = f"{anchor}两段经历已经分开，重答时只讲这次你亲自参与的部分。"
        result["next_step"] = f"再答一次{prompt}，说清哪一步是你亲手做的。如果没有参与，直接说明就好。"
        return

    refs = "、".join(f"第{positions[key]}问" for key in related)
    if focus.get("probe_id") and focus.get("stage_id") == "project":
        # 同一个项目也可能有不同故障和版本。回忆可以对照，不能替代题面条件。
        result["example"] = None
        result["priority"] = f"第{positions[priority]}问和{refs}说的是同一版代码、同一组条件吗？"
        result["next_step"] = f"先按原题{prompt}里的条件说出预期结果。若和自己的例子不同，再指出差在哪一步。"
        return
    result["priority"] = f"{anchor}{refs}讲的也是这件事吗？"
    # 关联仍待确认。只让用户对照这次原题与明确选中的补充，不预设两段已经有关联。
    available = [key for key in related if key in complete]
    for key in available:
        detail = _spoken_example(result["example"], [answers[key]])
        if detail and len(detail) <= 100:
            result["next_step"] = f"如果是，重答{prompt}时，试着用第{positions[key]}问的原话展开——「{detail}」"
            return
    for key in available:
        detail = answers[key] if len(answers[key]) <= 100 else _sentences(answers[key])[-1]
        if len(detail) <= 100:
            result["next_step"] = f"如果是，带着第{positions[key]}问的这段原话再答一次{prompt}——「{detail}」"
            return
    result["next_step"] = f"如果是，从{refs}找一句自己的原话，带着这个细节再答一次{prompt}。"


def _spoken_example(example: str | None, originals: list[str]) -> str | None:
    """只展示能定位到同一条本人原话的连续整句，避免截掉否定、跨题拼接或代写业绩。"""
    if not example:
        return None
    sample = _sentences(example)
    if not 1 <= len(sample) <= 3:
        return None
    for answer in originals:
        parts = _sentences(answer)
        if any(parts[i : i + len(sample)] == sample for i in range(len(parts) - len(sample) + 1)):
            return example
    return None


def _sentences(text: str) -> list[str]:
    """只按句末标点或换行分隔，不在逗号、数字或技术名中间断开。"""
    return [s.strip() for s in re.split(r"(?<=[。！？!?])|(?<=\.)\s+|[\r\n]+", text) if s.strip()]
