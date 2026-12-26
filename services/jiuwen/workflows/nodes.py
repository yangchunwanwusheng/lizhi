"""Workflow 节点函数：纯逻辑，不依赖 SDK 类型，可独立单测。

请求校验通过 ToolComponent 注册。裁决节点以原生 WorkflowComponent 执行，
用 ok 标志显式承载失败，由 runtime 转成 HTTP 错误。
"""

import json
import re
from itertools import pairwise

from pydantic import ValidationError

from workflows.contracts import (
    ASKS,
    EXCHANGE_LABELS,
    GUIDE_ACTIONS,
    RETRY_CONFLICTS,
    ActionProposal,
    Assessment,
    CodingHelp,
    EmployerQuestion,
    EpisodeReview,
    FailureReview,
    GapCheck,
    GuideTurn,
    InquiryTurn,
    InterviewObservation,
    InterviewOpening,
    LiveTurn,
    PracticeComparison,
    PracticeTransition,
    Question,
    ReceiptFollowup,
    RetryOpening,
    RuleOpening,
    SessionFeedback,
    SessionNotes,
    StageDialogue,
    StagePlan,
    dialogue_contract,
    duty_clauses,
    live_contract,
)
from workflows.episode_review import (
    episode_sources,
    graded,
    index_passages,
    original_ref,
    question_ref,
    review_choices,
)
from workflows.literal_probe import literal_probe

VALIDATE_INPUT_PARAMS = {
    "type": "object",
    "properties": {
        "claim": {"type": "string"},
        "answer": {"type": "string"},
        "question": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "object"}},
        "history": {"type": "array", "items": {"type": "string"}},
        "purpose": {"type": "string"},
        "mode": {"type": "string"},
        "candidates": {"type": "array", "items": {"type": "object"}},
    },
}

PURPOSE_MODELS = {
    "question": Question,
    "assessment": Assessment,
    "interview_turn": InterviewObservation,
    "action": ActionProposal,
    "stage_plan": StagePlan,
    "stage_dialogue": StageDialogue,
    "live_turn": LiveTurn,
    "practice_compare": PracticeComparison,
    "session_notes": SessionNotes,
    "episode_review": EpisodeReview,
    "session_feedback": SessionFeedback,
    "coding_help": CodingHelp,
    "receipt_followup": ReceiptFollowup,
}
# 逐题讲评的第二种用法：业务侧带上这个动作，只核对一条缺口成不成立。
CHECK_GAP = "check_gap"
PURPOSE_FIELDS = {
    purpose: list(model.model_fields) for purpose, model in PURPOSE_MODELS.items()
}


def validate_request_node(**inputs) -> dict:
    """图内授权与结构校验：重复 ID、空主张、空证据显式失败。"""

    evidence = inputs.get("evidence") or []
    ids = [item.get("id", "") for item in evidence if isinstance(item, dict)]
    if not ids or any(not evidence_id for evidence_id in ids):
        raise ValueError("Missing evidence")
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate evidence id")
    purpose = inputs.get("purpose") or "question"
    mode = inputs.get("mode") or "interview"
    row_blocks = {}
    quotes = {}
    offsets = {}
    review_decisions = []
    if purpose == "practice_compare" and (set(ids) != {"before","after"} or (inputs.get("max_tool_calls") or 8) < 2
            or any(item.get("source_type") != "self_declared" for item in evidence)):
        raise ValueError("专项对照只能读取两条经用户选择的问答。")
    if purpose == "practice_compare":
        for item in evidence:
            payload = json.loads(item["excerpt"])
            spans = payload.get("answer") if isinstance(payload, dict) else None
            prefix = "上次" if item["id"] == "before" else "这次"
            if not isinstance(spans, dict) or not 1 <= len(spans) <= 12 or any(
                key != f"{prefix}第{i}段" or not isinstance(quote, str) or not quote.strip()
                for i, (key, quote) in enumerate(spans.items(), 1)
            ):
                raise ValueError("前后两段回答必须分别提供连续的原句编号")
            row_blocks.update({key: item["id"] for key in spans})
    if purpose in {"episode_review", "session_feedback"}:
        budget = inputs.get("max_tool_calls", (inputs.get("budget") or {}).get("max_tool_calls", 8))
        if mode != "training" or len(evidence) > budget:
            raise ValueError("复盘只允许在训练模式下一次读完已选材料")
        revised = set()
        # 逐题讲评可以带上题面源码、改动和真跑出来的结果。它们只当依据，不是他的话。
        grounds = [item for item in evidence if item.get("source_type") == "repository"] if purpose == "session_feedback" else []
        spoken = [item for item in evidence if item not in grounds]
        edges = episode_sources(spoken, revised)
        row_blocks, quotes, spoken = index_passages(spoken, offsets)
        evidence = [*grounds, *spoken]
        if purpose == "episode_review":
            review_decisions = review_choices(list(row_blocks), edges, revised)
        elif any(item.get("action") == CHECK_GAP and item.get("eligible") is True for item in inputs.get("candidates") or []):
            review_decisions = [CHECK_GAP]
    if purpose == "receipt_followup" and sum(item.get("source_type") == "workbench_run" for item in evidence) != 1:
        raise ValueError("回场追问需要一份实际执行回执")
    has_rubric = any(item.get("source_type") == "question_rubric" for item in evidence)
    if has_rubric and (
        purpose != "assessment"
        or mode != "training"
        or len(evidence) != 1
        or not (inputs.get("question") or "").strip()
    ):
        raise ValueError("Invalid question rubric context")
    if not has_rubric and not (inputs.get("claim") or "").strip():
        raise ValueError("Empty claim")
    history = inputs.get("history") or []
    candidates = inputs.get("candidates") or []
    # 只有上游明确许可的布尔 True 可以进入白名单。
    eligible_candidates = [
        item
        for item in candidates
        if isinstance(item, dict)
        and item.get("action")
        and item.get("eligible") is True
    ]
    allowed_actions = list(
        dict.fromkeys(item["action"] for item in eligible_candidates)
    )
    if purpose == "practice_compare" and (
        not allowed_actions or not set(allowed_actions) <= {"parallel", "guided", "different"}
    ):
        raise ValueError("专项对照仅可使用本次允许的比较角度")
    if "stop" not in allowed_actions:
        allowed_actions.append("stop")
    return {
        "claim": inputs["claim"],
        "answer": inputs.get("answer") or "",
        "question": inputs.get("question") or "",
        "evidence": evidence,
        "purpose": purpose,
        "mode_hint": "训练场景（练习中的追问与评估）"
        if mode == "training"
        else "实战面试场景",
        "ids": ids,
        "row_blocks": row_blocks,
        "quotes": quotes,
        "offsets": offsets,
        "review_decisions": review_decisions,
        "evidence_types": {
            item["id"]: item.get("source_type", "unknown") for item in evidence
        },
        "history_text": "\n".join(f"- {item}" for item in history) or "（无）",
        "allowed_actions": allowed_actions,
        "candidates_json": (
            json.dumps({item["action"]: item.get("detail", "") for item in eligible_candidates}, ensure_ascii=False)
            if purpose == "live_turn" and "pivot" in allowed_actions else
            json.dumps(eligible_candidates, ensure_ascii=False)
            if eligible_candidates
            else "（无候选，无依据时给 stop）"
        ),
    }


async def retrieve_node(**inputs) -> dict:
    """调用有界检索子任务；budget 上限在子代理内部强制。"""

    from agents.retrieval import bounded_retrieval

    evidence = inputs.get("evidence") or []
    result = await bounded_retrieval(
        evidence=evidence,
        claim=inputs.get("claim") or "",
        max_tool_calls=int(inputs.get("max_tool_calls") or 8),
        request_id=inputs.get("request_id") or "inline",
    )
    if question := inputs.get("probe_question"):
        for item in evidence:
            if item["id"] in result["used_ids"] and (note := literal_probe(question, item)):
                result["digest"] += "\n" + note
    return result


# “但还差一处，line就问那处”：把写给它看的字段名也念了出来。连着那半句一起去掉。
_FIELD = r"(?<![A-Za-z_])(?:line|reply|open_point|basis_quote|evidence_ids)(?![A-Za-z_])\s*"
_TOLD_TO = r"(?=[就再只要写问先照]|接着|顺着|沿着|围绕)[^。？！]*"
# 半句的连着前面的逗号去掉；自成一句的整句去掉；“line=如果……”后面才是要问的话，只去掉标签。
_FIELD_NAMES = re.compile(rf"[，,；;]\s*{_FIELD}{_TOLD_TO}|{_FIELD}{_TOLD_TO}[。？！]?|{_FIELD}[=＝：:]\s*(?=[一-鿿“])")
_ASKING = re.compile(r"怎么|怎样|如何|为什么|什么|哪|多少|几[个次种步条]|吗|呢|是否|有没有|会不会|能不能|是不是|谁")


def _closed(line: str) -> str:
    """一句完整的问话只是漏了问号，补上就行，不值得整轮作废。话停在“怎么、是否”这类词上的是没写完，照旧退回。"""
    line = line.rstrip()
    if len(line) < 8 or line.endswith(("？", "?", "。", "！", "!", ".")) or not _ASKING.search(line):
        return line
    whole = re.search(r"[一-鿿A-Za-z0-9）)”]$", line) and not re.search(r"(?:怎么|怎样|如何|是否|会不会|能不能|的|和|在|把|被|对)$", line)
    return line + "？" if whole else line


def check_output_node(**inputs) -> dict:
    """裁决节点：检索错误、结构校验、引用闭合（⊆已读 ∩ ⊆授权）都在此判定。

    返回值即裁决 dict（{"ok", "error"|"payload"}），由 check 组件写入 state。
    """

    error_code = inputs.get("retrieve_error_code")
    if error_code not in (None, 0, "0"):
        return {
            "ok": False,
            "reason": "retrieval_failed",
            "error": f"检索子任务失败: {inputs.get('retrieve_error_message') or '未知错误'}",
        }
    purpose = inputs.get("purpose") or "question"
    # 图内预算双保险：检索子任务返回前已复查，这里再按预算上限拒绝任何漏网
    # （例如未来子任务实现变化时），模型不能经多次工具调用绕过预算。
    max_tool_calls = int(inputs.get("max_tool_calls") or 8)
    if int(inputs.get("retrieval_tool_calls") or 0) > max_tool_calls:
        return {
            "ok": False,
            "reason": "retrieval_budget_exceeded",
            "error": f"检索工具调用超预算: {inputs.get('retrieval_tool_calls')}>{max_tool_calls}",
        }
    receipts = {k for k, v in (inputs.get("evidence_types") or {}).items() if v == "workbench_run"}
    opening = purpose == "interview_turn" and not receipts
    contract = InterviewOpening if opening else PURPOSE_MODELS[purpose]
    if purpose == "session_feedback" and "draft_verdict" in inputs:
        contract = GapCheck
    if purpose == "live_turn":
        contract = live_contract(inputs.get("allowed_actions") or (), inputs.get("live_medium", "text"))
    if opening and "draft_rule_expression" in inputs:
        contract = RuleOpening
    elif opening and "draft_retry_condition" in inputs:
        contract = RetryOpening
    elif purpose == "stage_dialogue" and "draft_employer_topic" in inputs:
        contract = EmployerQuestion
    elif purpose == "stage_dialogue":
        contract = dialogue_contract("draft_trigger_quote" in inputs, "draft_exercise" in inputs)
    fields = list(contract.model_fields)
    draft = {field: inputs.get(f"draft_{field}") for field in fields}
    # 依据、接话和答复都可以缺，业务侧会核对并补上，不值得为它们丢掉整轮回复。
    for name in ("basis_quote", "bridge", "employer_reply", "reply", "clarity", "waiting", "asks"):
        if draft.get(name) is None:
            draft.pop(name, None)
    if isinstance(draft.get("basis_quote"), str):
        # 整段照抄会超长。截短后仍是原话的一部分。
        draft["basis_quote"] = draft["basis_quote"][:160]
    if purpose == "live_turn" and isinstance(draft.get("line"), str):
        draft["line"] = _closed(draft["line"])
    if isinstance(draft.get("reply"), str):
        draft["reply"] = draft["reply"][:400]  # 说得太长由业务侧在句末截断，不为它丢掉整轮
    if contract is GuideTurn and draft.get("action") is None:
        # 只开放了一个动作，不必再让模型填一遍。
        draft["action"] = next((a for a in inputs.get("allowed_actions") or () if a in GUIDE_ACTIONS), None)
    if issubclass(contract, InquiryTurn):
        choices = contract.moves(inputs.get("allowed_actions") or (), inputs.get("prior_refocus", False))
    if issubclass(contract, InquiryTurn) and "draft_move" in inputs:
        move = inputs["draft_move"]
        if not isinstance(move, str) or move not in choices:
            return {"ok": False, "reason": "action_basis_mismatch", "error": "回答类型和动作必须是本轮允许的组合"}
        draft["basis"], draft["action"] = choices[move]
    try:
        proposal = contract.model_validate(draft)
    except ValidationError as error:
        # 模型输出不合结构（缺字段/类型错/长度越界）时确定性拒绝，不让异常逃出节点。
        return {
            "ok": False,
            "reason": "output_schema_invalid",
            "error": "模型输出不符合结构要求: "
            + ", ".join(
                ".".join(map(str, item["loc"])) + ":" + item["type"]
                for item in error.errors(include_input=False)
            ),
        }
    used = set(inputs.get("used_ids") or [])
    authorized = set(inputs.get("authorized_ids") or [])
    if isinstance(proposal, EpisodeReview):
        sources = inputs.get("row_blocks") or {}
        if proposal.decision not in (inputs.get("review_decisions") or ()):
            return {"ok": False, "reason": "unauthorized_citation", "error": "复盘动作和原话必须是本次允许的组合"}
        selection, _, kind = proposal.decision.partition(":")
        focus, _, later = selection.partition(">")
        related = [later] if later else []
        if (proposal.strength is None) != (proposal.strength_at is None):
            return {"ok": False, "reason": "invalid_strength", "error": "亮点与位置必须同时提供"}
        refs = [focus, *related]
        if proposal.strength_at is not None:
            refs.append(proposal.strength_at)
        if not set(refs).issubset(sources):
            return {"ok": False, "reason": "unauthorized_citation", "error": "复盘引用必须是本次原答的行号"}
        cited = {sources[ref] for ref in refs}
    elif isinstance(proposal, SessionFeedback):
        sources = inputs.get("row_blocks") or {}
        # 长答会切成多段，同一道题也可能答了几次。每道题只留第一条讲评，不因此拒收。
        turns, seen = [], set()
        for row in proposal.turns:
            if question_ref(row.at) not in seen:
                seen.add(question_ref(row.at))
                turns.append(row)
        proposal = proposal.model_copy(update={"turns": turns})
        refs = [*(row.at for row in proposal.turns), *(row.at for row in proposal.points)]
        if not set(refs) <= sources.keys() or not all(map(graded, refs)):
            return {"ok": False, "reason": "unauthorized_citation", "error": "逐轮讲评只能指向本次已读原答的位置"}
        if any(not (inputs.get("quotes") or {}).get(ref) or ref not in (inputs.get("offsets") or {}) for ref in refs):
            return {"ok": False, "reason": "invalid_support", "error": "所选片段没有已读原话"}
        if used != authorized:
            return {"ok": False, "reason": "incomplete_review", "error": "本次复盘材料未完整读取"}
        sentences = [row.note for row in proposal.turns] + [text for row in proposal.points for text in (row.note, row.practice)]
        if any(not text.endswith(("。", "？", "！", ".", "?", "!")) for text in sentences):
            return {"ok": False, "reason": "incomplete_coaching", "error": "逐轮讲评需要包含句末标点的完整句子"}
        cited = {sources[ref] for ref in refs}
    elif isinstance(proposal, GapCheck):
        sources, found = inputs.get("row_blocks") or {}, proposal.where != "none"
        if found and (proposal.where not in sources or not (inputs.get("quotes") or {}).get(proposal.where)
                      or proposal.where not in (inputs.get("offsets") or {})):
            return {"ok": False, "reason": "unauthorized_citation", "error": "复核只能指向本次已读原答的位置"}
        if used != authorized:
            return {"ok": False, "reason": "incomplete_review", "error": "本次复核材料未完整读取"}
        if proposal.verdict == "said" and not found:
            return {"ok": False, "reason": "invalid_support", "error": "说他已经讲到了，就要指出是哪一句"}
        # 一处都没找到也是读完整道题之后的结论，依据就是这道题本身。
        cited = {sources[proposal.where] if found else next(iter(sources.values()))}
    else:
        cited = set(proposal.evidence_ids)
    allowed_actions = set(inputs.get("allowed_actions") or []) or {"stop"}
    if purpose == "practice_compare" and proposal.opportunity not in allowed_actions:
        return {"ok": False, "reason": "invalid_angle", "error": "对照角度与提问方式不符"}
    if purpose == "practice_compare" and any(
        (inputs.get("row_blocks") or {}).get(ref) != block
        for ref, block in ((proposal.before_ref, "before"), (proposal.after_ref, "after"))
    ):
        return {"ok": False, "reason": "invalid_pair_ref", "error": "两次对照的原句编号与场次不符"}
    if purpose == "practice_compare" and (cited != {"before", "after"} or used != cited or authorized != cited):
        return {"ok": False, "reason": "invalid_pair", "error": "跨场对照只可引用并且必须引用本人选择的前后两答"}
    if purpose == "stage_plan" and proposal.focus not in allowed_actions - {"stop"}:
        return {"ok": False, "reason": "stage_not_allowed", "error": "推荐的面试环节不在本场可选范围"}
    if purpose == "live_turn" and proposal.action not in allowed_actions:
        return {"ok": False, "reason": "action_not_allowed", "error": "本场没有开放这项操作"}
    if purpose in {"stage_dialogue", "receipt_followup", "live_turn"} and receipts and not receipts.intersection(cited):
        return {"ok": False, "reason": "missing_review", "error": "实战回场必须引用本次运行回执"}
    if purpose == "action" and proposal.action not in allowed_actions:
        # 行动合法性由候选集确定性约束：action 必须属于候选集合或 stop，
        # 模型不得自创行动（即使引用了合法证据）。
        return {
            "ok": False,
            "reason": "action_not_allowed",
            "error": f"行动不在候选集合内: {proposal.action}",
        }
    if purpose != "action" and not cited:
        return {"ok": False, "reason": "missing_citation", "error": "未引用任何证据"}
    if not cited.issubset(used):
        return {
            "ok": False,
            "reason": "unread_citation",
            "error": f"引用了未读取的证据: {sorted(cited - used)}",
        }
    if not cited.issubset(authorized):
        return {
            "ok": False,
            "reason": "unauthorized_citation",
            "error": f"引用越权: {sorted(cited - authorized)}",
        }
    if purpose == "live_turn" and proposal.action == "new_evidence" and "reply" not in cited:
        return {"ok": False, "reason": "missing_current_answer", "error": "跟进新依据必须引用本轮回答"}
    if purpose == "live_turn" and proposal.action == "reconcile" and not {"h1", "reply"} <= cited:
        return {"ok": False, "reason": "missing_anchor", "error": "核对前后说法需要同时引用起点h1和本轮reply"}
    if purpose == "action" and not cited and proposal.action != "stop":
        # 无证据弃答的确定性裁决：action 无引用时唯一合法行动是显式停止。
        return {
            "ok": False,
            "reason": "action_requires_citation",
            "error": "无证据引用的下一行动只能是 stop",
        }
    payload = proposal.model_dump()
    if purpose == "live_turn":
        for name in ("reply", "line"):
            if isinstance(payload.get(name), str):
                payload[name] = _FIELD_NAMES.sub("", payload[name])
    if purpose == "live_turn":
        if proposal.action != "next":
            payload.pop("bridge", None)
        if payload.get("asks") in {"", ASKS[0]}:
            payload["waiting"] = payload["asks"] = ""
        for name in ("reply", "clarity", "waiting", "asks"):
            if not payload.get(name):
                payload.pop(name, None)
    if purpose == "live_turn" and "draft_interaction" in inputs:
        chosen = inputs["draft_interaction"]
        intent = EXCHANGE_LABELS.get(chosen, chosen) if isinstance(chosen, str) else None
        duty = inputs.get("draft_duty_quote")
        if "draft_duty_ref" in inputs:
            duty = duty_clauses(inputs.get("utterance") or "").get(inputs["draft_duty_ref"])
        if intent not in ("answer", "scope", "repeat", "rephrase", "wait", "role", "role_answer", "decline",
                          "answer_term", "answer_employer", "ask_employer", "topic", "amend", "amend_answer"):
            return {"ok": False, "reason": "invalid_interaction", "error": "未识别本轮发言类型"}
        if (permitted := inputs.get("allowed_exchanges")) and intent not in permitted:
            return {"ok": False, "reason": "invalid_interaction", "error": "本轮原话不支持这个发言类型"}
        if intent in ("role", "role_answer"):
            if (not isinstance(duty, str) or not 2 <= len(duty.strip()) <= 240
                    or duty not in (inputs.get("utterance") or "") or "reply" not in used):
                return {"ok": False, "reason": "invalid_role_quote", "error": "分工更正必须来自本轮原话"}
            payload["duty_quote"] = duty.strip()
        payload["interaction"] = intent
    if purpose in {"episode_review", "practice_compare", "session_notes"}:
        fields = ("priority", "effect", "next_step", "strength", "observation", "next_question")
        if any(field in payload and payload[field] is not None and not payload[field].endswith(("。", "？", "！", ".", "?", "!")) for field in fields):
            return {"ok": False, "reason": "incomplete_coaching", "error": "复盘建议需要包含句末标点的完整句子"}
    if isinstance(proposal, InquiryTurn):
        basis = payload.pop("basis")
        if "draft_move" not in inputs and (basis, proposal.action) not in choices.values():
            return {"ok": False, "reason": "action_basis_mismatch", "error": "回答类型和动作必须是本轮允许的组合"}
        if basis == "off_target" and proposal.action in {"observe", "restore"}:
            payload["refocused"] = True
        if basis == "declined" and proposal.action == "pivot":
            # 只传控制信号，不回传模型的自由转述或拒谈正文。
            payload["refusal_closed"] = True
        # 只把契约校验过的分类给议程使用，禁止保留模型转述作为个人事实。
        payload["answer_signal"] = basis
        payload.pop("open_point", None)
        if proposal.action in {"observe", "new_evidence", "tradeoff", "counterexample", "repair", "restore", "reconcile", "pivot"} and (
            len(proposal.line) < 4 or not proposal.line.endswith(("？", "?", "。", "！", "!", "."))
        ):
            return {"ok": False, "reason": "incomplete_question", "error": "追问需至少四个字符，且带有完整的句末标点"}
    if isinstance(proposal, EpisodeReview):
        if used != authorized:
            return {"ok": False, "reason": "incomplete_review", "error": "本次复盘材料未完整读取"}
        quotes = inputs.get("quotes") or {}
        offsets = inputs.get("offsets") or {}
        if any(not quotes.get(ref) or ref not in offsets for ref in (focus, later, proposal.strength_at) if ref):
            return {"ok": False, "reason": "invalid_support", "error": "所选片段没有已读原话"}
        payload.pop("decision")
        if kind != "advance":
            payload.pop("transfer_check")
        payload.update(
            kind=kind, priority_at=original_ref(focus), strength_at=original_ref(proposal.strength_at) if proposal.strength_at is not None else None,
            focus_quote=quotes[focus], related=[original_ref(later)] if later else [],
            example=quotes[later] if later else None,
            focus_offset=offsets[focus], support_offset=offsets[later] if later else None,
            # 与重点问题一样，从已读块取出模型选中的那一段，而非用亮点评语反向搜索。
            strength_quote=quotes[proposal.strength_at] if proposal.strength_at else None,
            strength_offset=offsets[proposal.strength_at] if proposal.strength_at else None,
        )
        payload["evidence_ids"] = sorted(cited)
    if isinstance(proposal, EmployerQuestion):
        if "answer_employer" not in allowed_actions:
            return {"ok":False,"reason":"wrong_stage","error":"当前不是反问环节"}
        payload.update(anchor="", need="none", link="independent", next_action=stage_action(payload,allowed_actions))
    elif purpose == "stage_dialogue":
        if isinstance(proposal, PracticeTransition) and proposal.exercise not in allowed_actions - {"stop"} | {"keep"}:
            return {"ok":False,"reason":"exercise_not_allowed","error":"训练任务不在已开放范围内"}
        anchor = proposal.anchor.strip()
        if anchor and anchor not in (inputs.get("answer") or ""):
            # 未能核对引文时不能以它为依据推荐实验或宣称疑点已解答。
            payload["anchor"] = ""
        else:
            payload["anchor"] = anchor
        if payload["link"] != "independent" and ("prior" not in cited or not payload["anchor"]):
            payload["link"] = "independent"
        if isinstance(proposal, FailureReview):
            record_failure_coverage(payload, inputs.get("answer") or "")
        payload["next_action"] = stage_action(payload, allowed_actions)
    if purpose == "interview_turn":
        if opening:
            readiness = payload.pop("readiness")
            if contract is RetryOpening:
                condition = payload.pop("retry_condition")
                response = payload.pop("retry_belief")
                retention = payload.pop("retry_retention")
                claim = (condition, retention if condition == "冲突后的存储状态" else response)
                payload["retry_interpretation"] = {"condition": claim[0], "belief": claim[1]}
                payload["retry_focus"] = RETRY_CONFLICTS.get(claim, "none")
                payload["retry_readiness"] = readiness
            state = payload.pop("evidence_state")
            outputs = {s.strip() for s in payload.pop("feasible_outputs") if s.strip()}
            boundary = allowed_actions & {"verify_boundary", "explain_revision", "clarify_value", "discuss_boundary"}
            if boundary:
                payload["boundary_readiness"] = readiness
            if readiness == "speaking":
                action = "wait"
            elif boundary:
                # Only a server-verified disagreement may propose opening the single-case task.
                basis = next(iter(boundary)) if len(boundary) == 1 else "discuss_boundary"
                if basis == "verify_boundary" and (readiness == "oral_only" or _lacks_independent_source(
                    cited, inputs.get("evidence_types") or {}
                )):
                    basis = "discuss_boundary"
                payload["route_basis"] = basis
                action = "challenge" if basis == "verify_boundary" else "clarify"
            elif ("verify_prediction" in allowed_actions and readiness != "oral_only"
                  and proposal.verdict == "contradicted"):
                # A counterexample to the specification does not determine coverage of an unseen suite.
                action = "challenge"
                payload["route_basis"] = "disputed_executable_prediction"
                payload["next_step"] = "我们对这组检查的预测有分歧。要保留原文件跑一次，还是先口头推演？"
            elif state == "resolved" or (state == "runnable_gap" and len(outputs) == 1 and proposal.verdict == "supported"):
                action = "advance"
            elif state == "runnable_gap" and readiness == "practice_permitted" and len(outputs) == 2:
                action = "challenge"
            else:
                action = "clarify"
                if state == "runnable_gap" and len(outputs) == 1 and proposal.verdict != "supported":
                    payload["next_step"] = "请说说两种解释对同一个输入分别会得到什么结果，哪项观察能区分它们？"
            payload["next_action"] = action
        observation = payload.pop("prior_claim_test", "no_receipt")
        if receipts and (not receipts.intersection(cited) or observation == "no_receipt"):
            return {"ok": False, "reason": "missing_review", "error": "回场复核须引用本次回执并说明原判状态"}
        answer = inputs.get("answer") or ""
        if _withdraws_and_requests_time(answer):
            payload.pop("route_basis", None)
            payload.update(retained_quote="", next_action="wait", verdict="insufficient", strengths=[], gaps=[],
                           summary="候选人收回了本轮判断，并要求继续思考。", next_step="可以继续想，准备好再告诉我。")
        prior = inputs.get("prior_verdict")
        prior_snapshot, run_snapshot = inputs.get("prior_snapshot"), inputs.get("run_snapshot")
        if not receipts:
            change = "none"
        elif prior_snapshot and run_snapshot and prior_snapshot != run_snapshot:
            change = "unresolved"
            payload["change_reason"] = (
                f"原判绑定 {prior_snapshot}，本次执行绑定 {run_snapshot}。"
                "回执可用于核对本次提交；还需在原判绑定的代码上验证同一条件。"
            )
        elif observation == "inconclusive" or prior not in {"supported", "contradicted"}:
            change = "unresolved"
        else:
            change = "confirm" if (observation == "supports_claim") == (prior == "supported") else "retract"
        payload["previous_change"] = change
    if (
        purpose in {"assessment", "interview_turn"}
        and cited
        and _lacks_independent_source(cited, inputs.get("evidence_types") or {})
    ):
        payload["verdict"] = "insufficient"
    if isinstance(proposal, SessionFeedback):
        # 原话与偏移取自已读片段；评语只保留模型自己的短句，不接受它复写原话。
        quotes = inputs.get("quotes") or {}
        offsets = inputs.get("offsets") or {}

        def located(row):
            return {**row.model_dump(), "at": original_ref(row.at), "quote": quotes[row.at], "offset": offsets[row.at]}

        payload = {
            "turns": [located(row) for row in proposal.turns],
            "points": [located(row) for row in proposal.points],
            "evidence_ids": sorted(cited),
        }
    if isinstance(proposal, GapCheck):
        at = proposal.where
        found = at != "none"
        payload = {
            "check": {**payload, "at": original_ref(at) if found else None, "quote": inputs["quotes"][at] if found else "",
                      "offset": inputs["offsets"][at] if found else None},
            "evidence_ids": sorted(cited),
        }
        payload["check"].pop("where")
    payload["tool_calls"] = int(inputs.get("retrieval_tool_calls") or 0)
    payload["retrieval_used_ids"] = sorted(used)
    return {"ok": True, "payload": payload}


def record_failure_coverage(payload: dict, answer: str) -> None:
    """三处可回读且互不重叠的自述足够结束这道口头题，不代表已经验证事实。"""
    quotes = {key:payload.pop(f"{key}_quote").strip() for key in ("trigger","effect","check")}
    if (not payload["anchor"] or payload["intent"] != "answer"
            or payload["need"] in {"contrast","reconcile","runnable"} or payload["link"] == "continues"):
        return
    if any(len(part) < 2 or part not in answer for part in quotes.values()):
        return
    spans = sorted((answer.index(part), answer.index(part) + len(part)) for part in quotes.values())
    if any(end > following for (_, end), (following, _) in pairwise(spans)):
        return
    payload.update(coverage=quotes, need="resolved", unresolved="")


def stage_action(payload: dict, allowed_actions: set[str]) -> str:
    """模型识别语义，服务端只在本轮允许的动作集合中选取下一步。"""
    intent = payload["intent"]
    if intent in {"withdraw", "thinking"}:
        return "wait"
    if "answer_employer" in allowed_actions:
        return "finish" if intent=="no_questions" else "answer"
    if intent in {"clarify_question", "oral_only", "ask_employer"} or not payload["anchor"]:
        return "clarify"
    if payload["need"] == "resolved":
        return "advance"
    if intent == "correct":
        return "clarify"
    if payload["need"] == "runnable" and "invite_practice" in allowed_actions:
        return "challenge"
    return "clarify"


def _withdraws_and_requests_time(answer: str) -> bool:
    """仅处理候选人末句同时明确撤回全部判断和请求思考时间的情况。"""
    return bool(re.search(
        r"(?:^|[。！？\n])\s*我(?:先|想)?收回(?:刚才|前面|之前)?(?:对.{0,8}的|的)?(?:判断|结论|说法)"
        r"[^『「“\"。！？]{0,24}(?:让我想(?:一想|一下)|给我一点时间|还没想好)[。！\s]*$", answer
    ))


def _lacks_independent_source(cited: set[str], evidence_types: dict[str, str]) -> bool:
    """只认后端授权快照提供的类型；未声明身份的旧请求保守标为证据不足。"""
    return all(evidence_types.get(evidence_id) not in {"repository", "workbench_run"} for evidence_id in cited)
