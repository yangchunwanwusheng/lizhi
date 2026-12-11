"""Workflow 节点函数：纯逻辑，不依赖 SDK 类型，可独立单测。

请求校验通过 ToolComponent 注册。裁决节点以原生 WorkflowComponent 执行，
用 ok 标志显式承载失败，由 runtime 转成 HTTP 错误。
"""

import json
import re

from pydantic import ValidationError

from workflows.literal_probe import literal_probe

from workflows.contracts import (
    ActionProposal,
    Assessment,
    InterviewObservation,
    InterviewOpening,
    Question,
)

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
}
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
        "evidence_types": {
            item["id"]: item.get("source_type", "unknown") for item in evidence
        },
        "history_text": "\n".join(f"- {item}" for item in history) or "（无）",
        "allowed_actions": allowed_actions,
        "candidates_json": (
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
    fields = list(contract.model_fields)
    draft = {field: inputs.get(f"draft_{field}") for field in fields}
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
    cited = set(proposal.evidence_ids)
    used = set(inputs.get("used_ids") or [])
    authorized = set(inputs.get("authorized_ids") or [])
    allowed_actions = set(inputs.get("allowed_actions") or []) or {"stop"}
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
    if purpose == "action" and not cited and proposal.action != "stop":
        # 无证据弃答的确定性裁决：action 无引用时唯一合法行动是显式停止。
        return {
            "ok": False,
            "reason": "action_requires_citation",
            "error": "无证据引用的下一行动只能是 stop",
        }
    payload = proposal.model_dump()
    if purpose == "interview_turn":
        if opening:
            readiness = payload.pop("readiness")
            state = payload.pop("evidence_state")
            outputs = {s.strip() for s in payload.pop("feasible_outputs") if s.strip()}
            if readiness == "speaking":
                action = "wait"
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
    payload["tool_calls"] = int(inputs.get("retrieval_tool_calls") or 0)
    payload["retrieval_used_ids"] = sorted(used)
    return {"ok": True, "payload": payload}


def _withdraws_and_requests_time(answer: str) -> bool:
    """仅处理候选人末句同时明确撤回全部判断和请求思考时间的情况。"""
    return bool(re.search(
        r"(?:^|[。！？\n])\s*我(?:先|想)?收回(?:刚才|前面|之前)?(?:对.{0,8}的|的)?(?:判断|结论|说法)"
        r"[^『「“\"。！？]{0,24}(?:让我想(?:一想|一下)|给我一点时间|还没想好)[。！\s]*$", answer
    ))


def _lacks_independent_source(cited: set[str], evidence_types: dict[str, str]) -> bool:
    """只认后端授权快照提供的类型；未声明身份的旧请求保守标为证据不足。"""
    return all(evidence_types.get(evidence_id) not in {"repository", "workbench_run"} for evidence_id in cited)
