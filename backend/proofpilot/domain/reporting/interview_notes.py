"""面试后的重点反馈与重答对照，不阻塞现场对话。"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from proofpilot.domain.live_dialogue import LENSES, active_records
from proofpilot.domain.reporting.episode_review import review_episode

SOURCE_REVIEW_VERSION = "episode-source-v22"


class EpisodeInsight(BaseModel):
    """工作流提出的调整及用于定位的原文，不接收模型提供的内部记录ID。"""

    kind: Literal["advance", "distinguish", "amend", "clarify", "boundary", "retain", "correct"]
    focus_quote: str = Field(min_length=1, max_length=3000)
    example: str | None = Field(min_length=1, max_length=3000)
    effect: str = Field(min_length=2, max_length=200)


def _checked_source(row):
    """只在用户明确勾选、并由原函数核对入口执行时采信预测。"""
    return (
        row.get("stage_id") == "project"
        and (row.get("decision") or {}).get("intent") == "source_check"
        and (row.get("source_check") or {}).get("prediction") in ("pass", "fail")
        and not row.get("challenge_receipt")
    )


def reviewable_notes(records, turns, kind, *, historical=None):
    """只回读仍能定位到同一场全部有效来源的反馈，不改写历史记录。"""
    sessions = defaultdict(list)
    for turn in turns:
        sessions[turn.get("session_id")].append(turn)
    valid, last_answer = {}, {}
    for sid, rows in sessions.items():
        selected = select_answers(rows, sid)
        if selected:
            last_answer[sid] = selected[-1]["turn_id"]
        valid.update({t["turn_id"]: t for t in selected})
    for entry in records:
        if entry.kind != kind:
            continue
        note = entry.data
        refs = set(note.get("reviewed_turns", [])) | set(note.get("related_turns", []))
        refs.update(note[key] for key in ("strength_turn", "priority_turn") if note.get(key))
        if not refs or not refs.issubset(valid):
            continue
        if not _current_strength(note, valid):
            continue
        if "insight" in note and not _current_quotes(note, valid):
            continue
        if kind == "session_notes":
            # 更新生成缓存键不能阻止报告列表直接读取旧建议。保留原记录，未核实的结论不再展示。
            primary = valid.get(note.get("priority_turn"), {})
            if _checked_source(primary):
                insight = note.get("insight") or {}
                if insight.get("source_receipt_version") != SOURCE_REVIEW_VERSION or insight.get("source_receipt_bound") is not True:
                    continue
            if _checked_source(valid.get(note.get("strength_turn"), {})):
                continue
        sources = {valid[key].get("session_id") for key in refs}
        if len(sources) != 1 or ("session_id" in note and note["session_id"] not in sources):
            continue
        if (
            kind == "session_notes"
            and (note.get("insight") or {}).get("kind") == "retain"
            and note.get("schema_version") not in {"episode_review-v11", "episode_review-v12"}
            and note.get("priority_turn") != last_answer.get(next(iter(sources)))
        ):
            # 旧版单点“保留”无法区分后来补充与推翻。仅作为旧稿回看，避免替代当前建议。
            if historical is not None:
                historical.append(note)
            continue
        yield entry


def _current_strength(note, valid):
    """亮点评语和原话各自保存。重读时核对同一原答中的精确位置，包括重复句。"""
    ref = note.get("strength_turn")
    quote, offset = note.get("strength_quote"), note.get("strength_offset")
    if quote is None and offset is None:
        return not (note.get("schema_version") == "episode_review-v12" and (ref or note.get("strength")))
    return (
        ref in valid and bool(note.get("strength"))
        and isinstance(quote, str) and bool(quote.strip())
        and type(offset) is int and offset >= 0
        and valid[ref]["answer"].startswith(quote, offset)
    )


def _current_quotes(note, valid):
    """回显时重核主答和补充，旧原文不得借独立嵌套引用留在报告中。"""

    insight = note["insight"]
    priority = note.get("priority_turn")
    if not isinstance(insight, dict) or priority not in valid:
        return False
    if insight.get("kind") == "correct" and not valid[priority].get("correction_of"):
        # 旧工作流可把被改口的那条旧答误标为最后版本，缺少后文时不能确认。
        return False
    focus = insight.get("focus_quote")
    if not isinstance(focus, str) or not focus or focus not in valid[priority]["answer"]:
        return False

    support = insight.get("support_turn")
    quote = insight.get("support_quote")
    related = note.get("related_turns") or []
    if insight.get("kind") == "amend" and note.get("priority") != _amendment_priority(quote):
        return False
    if insight.get("kind") not in {"advance", "distinguish", "amend"}:
        return support is None and quote is None and not related
    return (
        related == [support]
        and support != priority
        and support in valid
        and isinstance(quote, str)
        and bool(quote)
        and quote in valid[support]["answer"]
        and (note.get("example") is None if insight["kind"] in {"distinguish", "amend"} else note.get("example", quote) == quote)
    )


def select_answers(turns, session_id):
    """按本场顺序保留全部有效原答。材料块预算在送审时处理。"""
    excluded = {"rephrase", "clarify_question", "ask_employer", "no_questions", "withdraw", "thinking"}
    rows = [
        t
        for t in active_records(turns, session_id)
        if t.get("stage_id") != "questions"
        and (t.get("decision") or {}).get("intent") not in excluded
        and (t.get("answer") or "").strip()
    ]
    return _with_handback_receipts(rows)


def _with_handback_receipts(rows):
    """按同场、邀请题、提交编号定位回场回答；对照和整场复盘共享这份视图，不改原记录。"""
    shown = [dict(t) for t in rows]
    handbacks = {}
    for target in shown:
        parent, attempt = target.get("parent_turn_id"), target.get("return_receipt_id")
        if parent and attempt:
            handbacks.setdefault((target["session_id"], parent, attempt), target)
    for origin in rows:
        receipt = origin.get("challenge_receipt")
        if not receipt:
            continue
        sid = origin["session_id"]
        if receipt.get("session_id", sid) != sid:
            raise HTTPException(409, "执行回执与当前场次不符，未生成反馈。")
        target = handbacks.get((sid, origin["turn_id"], receipt.get("attempt_id")))
        if target is None or target["turn_id"] == origin["turn_id"]:
            continue
        if target.get("challenge_receipt") or target.get("source_check"):
            raise HTTPException(409, "同一回答有多条执行回执，请核对原始提交。")
        owner = next(row for row in shown if row["turn_id"] == origin["turn_id"])
        owner.pop("challenge_receipt")
        target["challenge_receipt"] = receipt
    return shown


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

    return re.sub(r"(?<![a-zA-Z0-9_])(?:\[)?([rRtT]\d+(?:[pP]\d+)?)(?:[sS]\d+)?(?:\])?(?![a-zA-Z0-9_])", label, value)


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
    for key in ("strength", "priority", "next_step", "effect"):
        if result.get(key):
            result[key] = _display_text(result[key], labels)
    if not retry:
        _ground_episode(result, selected, sources, excluded_pairs)
        _apply_source_receipt(result, selected, sources, excluded_pairs)
        if result.get("schema_version") == "episode_review-v12" and sources.get("strength_turn"):
            ref = sources["strength_turn"]
            if ref in sources["coverage"]["partial_turns"]:
                # 读到的是片段，后文可能更正。不能把截断的原答当成确定亮点。
                sources["strength_turn"] = result["strength"] = None
            else:
                sources.update(strength_quote=result.get("strength_quote"), strength_offset=result.get("strength_offset"))
                valid = {row["turn_id"]: row for row in selected}
                if not _current_strength({**sources, "schema_version": result["schema_version"],
                                          "strength": result.get("strength")}, valid):
                    raise HTTPException(502, "亮点原话与回答位置不一致，未保存。")
    note = {
        **{
            k: result[k]
            for k in (
                "strength",
                "priority",
                "next_step",
                "example",
                "usage",
                "engine",
                "model",
                "prompt_version",
                "schema_version",
            )
            if k in result
        },
        "session_id": plan["session_id"],
        **sources,
    }
    return transfer_feedback(note) if note.get("schema_version") == "episode_review-v12" else note


def _answered_check(turns, index, excluded_pairs):
    """只判断核对后是否已回应同一追问，不把后文拼回预测或当作已解释正确。"""
    if index + 1 >= len(turns):
        return False
    current, following = turns[index:index + 2]
    ids = {current["turn_id"], following["turn_id"]}
    return (
        current["session_id"] == following["session_id"]
        and following.get("stage_id") == current["stage_id"]
        and (not following.get("probe_id") or following["probe_id"] == current.get("probe_id"))
        and not following.get("source_check")
        and not following.get("correction_of")
        and bool(current.get("followup_question"))
        and current["followup_question"] == following["question"]
        and following.get("display_position", index + 2) == current.get("display_position", index + 1) + 1
        and not any(ids == set(pair) for pair in excluded_pairs or ())
    )


def _apply_source_receipt(result, selected, sources, excluded_pairs):
    """以本题实际选项和同版执行结果核对预测，不能从测试数目推演失败原因。"""
    checked = {row["turn_id"]: i for i, row in enumerate(selected) if _checked_source(row)}
    # 一次选择即使碰巧命中，也不足以支撑模型对本人实现或能力的表扬。
    if sources.get("strength_turn") in checked:
        sources["strength_turn"] = result["strength"] = None
    index = checked.get(sources["priority_turn"])
    insight = sources.get("insight")
    if index is None or not insight:
        return
    record = selected[index]["source_check"]
    insight.update(source_receipt_bound=True, source_receipt_version=SOURCE_REVIEW_VERSION)
    prediction = "全部通过" if record["prediction"] == "pass" else "至少一项不通过"
    if record.get("execution") != "completed":
        result["priority"] = f"你预测{prediction}。这次运行未完成，暂时无法核对。"
        insight.update(kind="boundary", effect="没有完整运行结果，不能判断预测是否命中。")
        result["next_step"] = "保留这版函数与输入，先核对运行中断的位置，再用同一组样例重试。"
        return
    total, passed = record["total_count"], record["passed_count"]
    matched = record["matches_prediction"]
    result["priority"] = (
        f"你预测{prediction}。本场版本共运行{total}项，通过{passed}项，"
        + ("与预测一致。" if matched else "与预测不同。")
    )
    insight["kind"] = "retain" if matched else "boundary"
    if passed < total:
        public_failure = any(
            test.get("passed") is False
            and isinstance(test.get("expected_preview"), str)
            and isinstance(test.get("actual_preview"), str)
            for test in record.get("tests", ())
        )
        if public_failure:
            insight["effect"] = "一项反例就能排除整组全过。仅凭结果还不能区分实现偏差与样例预期有误。"
            if sources["coverage"]["complete"] and _answered_check(selected, index, excluded_pairs):
                result["next_step"] = "重答时把运行前的判断和实测结果分开讲。原因未知就保留这个边界，试着只改一个输入条件再核对。"
            else:
                result["next_step"] = "选一项未通过的样例，先说预期来自哪条需求，再按代码顺序指出实际结果在哪一步分开。"
        else:
            insight["effect"] = "汇总说明至少一项与预期不同，没有给出具体输入，无法据此定位失败原因。"
            result["next_step"] = "自行构造一对只改变一个条件的输入，写出各自的预期值，再按本场代码逐步核对。"
    else:
        insight["effect"] = "通过的只是本组输入，不能据此断定其他边界也满足要求。"
        result["next_step"] = "挑一个影响返回值的条件，只把输入移到它的边界另一侧，先预测哪一步会变，再核对结果。"


# 允许引用后文只证明这段话确实存在，无法证明因果。把跨题关联变成可核实的问题。
_TRANSFER_CHECKS = {
    "mechanism": (
        "换一种实现，也可能出现后文这个结果吗？",
        "先讲决定结果的那一步，再讲你看到的现象。若只看过输出，就指出还需要核对哪条规则。",
    ),
    "cause": (
        "这个现象还可能由什么原因造成？",
        "找出一条能区分两种解释的记录。没有这条依据，就把原因表述为推测。",
    ),
    "timing": (
        "你能确认的是事情发生、系统记录，还是看到结果的时点？",
        "把同一次操作按先后顺序重讲，只给有记录的步骤标时间。把无法确定的间隔留空。",
    ),
    "scope": (
        "后文实际覆盖了哪些样本或条件？换一批输入，结论还成立吗？",
        "把本次核对的范围和结果放在同一句里，再举出一个还没验证的边界。",
    ),
    "ownership": (
        "后文哪一步是你亲手做的？哪些只是你看到或听到的？",
        "先讲自己的操作。如果还用到了别人提供的信息，再交代消息的来源。",
    ),
    "comparison": (
        "两次比较的对象和条件一致吗？",
        "先指出变化的条件，再讲比较结果。如果还有其他变化，就不要把差别归到单一原因上。",
    ),
    "direct": (
        "只听后面这句话，能回答原题要你判断的事吗？",
        "先用一句话回答原题，再挑后文里能支撑它的那一步。若后文只交代了背景，就别把它当作依据。",
    ),
}


def transfer_feedback(note):
    """后文是待核对的证据。禁止模型在联系两题时直接替用户断定实现、因果或做过的事。"""
    insight = note.get("insight") or {}
    if insight.get("kind") != "advance" or insight.get("source_receipt_bound"):
        return note
    check = insight.get("transfer_check")
    prompt, practice = _TRANSFER_CHECKS.get(check if isinstance(check, str) else None, _TRANSFER_CHECKS["direct"])
    # 同一个推断可能同时出现在点评、重点和练法中。只保留可定位的原话与待核对的问题。
    quote = insight.get("support_quote")
    priority = (f"你后来补充过：“{quote}”" if isinstance(quote, str) and 0 < len(quote) <= 112
                else "后面有一段补充。先对照原题，确认其中哪一部分能作为依据。")
    highlight = note.get("strength_quote") if note.get("strength_turn") else None
    return {**note, "insight": {**insight, "effect": prompt}, "priority": priority, "next_step": practice,
            "strength": highlight, "strength_turn": note.get("strength_turn") if highlight else None}


def _amendment_priority(quote):
    """只陈列经核对的后文，不让模型把尚未确定的结果改写成新事实。"""
    if isinstance(quote, str) and 0 < len(quote) <= 112:
        return f"你后来的原话是：“{quote}”"
    return "后文还有一段补充，请对照两次原话，确认最初的说法还能成立到哪一步。"


def _ground_episode(result, selected, sources, excluded_pairs):
    """用原题及核过的原话说明关联；拆开的事件不得借自由文本重新合并。"""
    priority = sources["priority_turn"]
    related = sources["related_turns"]
    positions = {t["turn_id"]: t.get("display_position", i) for i, t in enumerate(selected, 1)}
    answers = {t["turn_id"]: t["answer"].strip() for t in selected}
    if "kind" in result or result.get("schema_version") in {
        "episode_review-v2",
        "episode_review-v5",
        "episode_review-v6",
        "episode_review-v7",
        "episode_review-v11",
        "episode_review-v12",
    }:
        try:
            insight = EpisodeInsight.model_validate(result)
        except ValidationError as exc:
            raise HTTPException(502, "复盘缺少原话或调整依据，未保存。") from exc
        if insight.kind in {"advance", "distinguish", "amend"}:
            if len(related) != 1 or positions[related[0]] <= positions[priority] or not insight.example:
                raise HTTPException(502, "对照必须来自后续另一题的原话，未保存。")
        elif related or insight.example:
            raise HTTPException(502, "这条建议不应借用其他原答，未保存。")

        group = {priority, *related}
        focus = next(t for t in selected if t["turn_id"] == priority)
        frozen = focus.get("probe_id") and focus.get("stage_id") == "project"
        split = any(group.intersection(pair) for pair in excluded_pairs or ())
        partial = group.intersection(sources["coverage"]["partial_turns"])
        # 与第三题拆分只取消那一对。已授权的待区分原话仍可并列核对，
        # 不将它们传给兼容旧版的示范拼接逻辑，也不采纳可能借用已拆材料的转述。
        # 原函数的单题预测由本地回执重新生成全部判语，拆分后仍可单独核对这次选择。
        receipt_only = _checked_source(focus) and not related
        if (not split or insight.kind == "distinguish" or receipt_only) and not partial and not (frozen and related):
            support = related[0] if related else None
            original_answers = {t["turn_id"]: t["answer"] for t in selected}
            focus_offset = result.get("focus_offset")
            support_offset = result.get("support_offset")
            if result.get("schema_version") in {"episode_review-v6", "episode_review-v7", "episode_review-v11", "episode_review-v12"} and (
                focus_offset is None or (support and support_offset is None)
            ):
                raise HTTPException(502, "复盘缺少原答的准确位置，未保存。")
            focus_quote = _located_sentence(insight.focus_quote, original_answers[priority], focus_offset)
            detail = _located_sentence(insight.example, original_answers[support], support_offset) if support else None
            sources["insight"] = {
                "kind": insight.kind,
                "focus_quote": focus_quote,
                "support_turn": support,
                "support_quote": detail,
                "effect": insight.effect,
            }
            # 待区分的说法仅供核对，不能当成可以移入原答的示范。
            result["example"] = detail if insight.kind == "advance" else None
            # 保持早期工作流的内部回放契约。面向用户的历史读取入口统一再次核对。
            if insight.kind == "advance" and result.get("schema_version") == "episode_review-v12":
                check = result.get("transfer_check")
                if isinstance(check, str) and check in _TRANSFER_CHECKS:
                    sources["insight"]["transfer_check"] = check
            if insight.kind == "amend":
                # 被推翻的原答只用于定位，不能顺手成为亮点或被推荐为可直接复用的说法。
                if sources.get("strength_turn") == priority:
                    sources["strength_turn"] = result["strength"] = None
                n, m = positions[priority], positions[support]
                # 模型选中了一对原话，但不能据此认定后一句必然完全推翻前一句。
                result["priority"] = _amendment_priority(detail)
                sources["insight"]["effect"] = f"第{m}问改变了最初的判断，还是收窄了能确认的范围？"
                result["next_step"] = (
                    f"重答第{n}问时，把第{m}问里能确认的变化放在前面。"
                    "暂时无法核实的部分，说明还缺什么依据。"
                )
            if insight.kind == "distinguish":
                n, m = positions[priority], positions[support]
                # 定位和建议是两路输入。原话有效也不能把其他题的判断混进这对原话。
                if split or not _comparison_refs_match(result, n, m):
                    result["priority"] = f"第{n}问和第{m}问说的是同一件事吗？两句话各自适用于什么情况？"
                    result["next_step"] = f"重答第{n}问，先说明适用条件。亲自确认过的和仍然不确定的分开讲。"
                    sources["insight"]["effect"] = "把两句话对应的条件分开讲，听者才能判断它们是否适用于同一件事。"
            if (
                frozen
                and insight.kind == "retain"
                and not (focus.get("source_check") or focus.get("challenge_receipt"))
            ):
                # 未经执行的源码口述只能保留为本人判断，不认证题面和个人示例等价。
                result["priority"] = f"第{positions[priority]}问里可以保留你的判断，重讲时还要把它和题面条件对上。"
                sources["insight"]["effect"] = "先讲操作顺序和触发条件，才能判断你说的结果是否适用于原题。"
                result["next_step"] = "按原题的顺序走一遍。你的例子里，哪一步的条件和题面一致，哪一步有差别？"
            return
        # 此时不能让未经核验的跨题判断通过自然语言重新进入建议。
        if partial:
            result["example"] = None
            sources["related_turns"] = []
            result["priority"] = f"第{positions[priority]}问的材料没有读全，暂时无法判断。"
            result["next_step"] = "先核对原题与完整回答，再决定哪句最能回应问题。"
            return

    # 兼容旧工作流。涉及用户拆分或固定题面时也只展示能独立核对的内容。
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
        sources["related_turns"] = []
        result["priority"] = f"第{positions[priority]}问要你按题面推演，{refs}里看到的结果不能直接当成这题的答案。"
        result["next_step"] = f"按原题{prompt}里的条件，从第一处可能改变结果的操作开始，讲清接下来会发生什么。"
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


def _comparison_refs_match(result, first: int, second: int) -> bool:
    """材料号已转成界面题号。对照建议只能显式指向这两题，不能另引一个未核对的来源。"""
    allowed = {str(first), str(second)}
    for field in ("priority", "effect", "next_step"):
        text = result[field]
        if not set(re.findall(r"第\s*(\d+)\s*问", text)) <= allowed:
            return False
        if re.search(r"\[[tT]\d+(?:[pP]\d+)?(?:[sS]\d+)?\]", text):
            return False
    return True


def _located_sentence(anchor: str, answer: str, offset: int | None = None) -> str:
    """将短语还原到原答整句，保留可能落在短语之外的否定及分工。"""

    if offset is None:
        # 旧工作流没有位置时只接受唯一命中，避免把肯定句放回更早的否定语境。
        offset = answer.find(anchor)
        if offset >= 0 and answer.find(anchor, offset + 1) >= 0:
            raise HTTPException(502, "这段原话在回答中出现多次，无法确认引用位置。")
    if type(offset) is not int or offset < 0 or not answer.startswith(anchor, offset):
        raise HTTPException(502, "复盘摘录无法在对应回答中定位，未保存。")
    start = offset
    stop = start + len(anchor)
    left = 0
    for boundary in re.finditer(r"(?<=[。！？!?])|(?<=\.)\s+|[\r\n]+", answer):
        if boundary.end() <= start:
            left = boundary.end()
        elif boundary.start() >= stop:
            return answer[left : boundary.start()].strip()
    return answer[left:].strip()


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
