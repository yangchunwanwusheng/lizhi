"""将已确认的题面、作答与实战回执送入内部 openJiuwen 服务。"""

import json
from uuid import uuid4

import httpx
from fastapi import HTTPException

from proofpilot.core.config import get_settings

PREMISE_PROBE = {
    "probe_id": "cf-premise-pg-isolation",
    "symbol": "Read Committed",
    "path": "内置题库/事务可见性",
    "question": "在 PostgreSQL 默认 Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接反驳题干前提不成立，检验前提核验机制。）",
    "unified_diff": "题干含错误前提。事务不能读取另一事务尚未提交的行。唯一键冲突可能需要等待，提交后以新语句回读，回滚则重新判定。",
}


async def assess_turn(body, probe, last_turn, origin, prediction, *, challenge_available=False):
    """评估服务器恢复的源码题，保留可核对的模型和用量回执。"""
    settings = get_settings()
    trace = uuid4().hex
    evidence = [
        {
            "id": probe["probe_id"],
            "path": probe["path"],
            "excerpt": probe["unified_diff"][:3000],
            "source_type": "question_rubric" if origin == "rubric" else "repository",
            "repository_role": None
            if origin == "rubric"
            else ("reference_project" if origin == "example" else "user_project"),
        }
    ]
    receipt = (last_turn or {}).get("challenge_receipt")
    if prediction and not receipt:
        # Keep hypothetical conditions visibly separate from repository observations.
        evidence[0]["excerpt"] += "\n受控题设（独立队列，提交抛错后函数中止）：" + prediction["explanation"]
        evidence[0]["excerpt"] = evidence[0]["excerpt"][:3000]
    repository_snapshot = f"repo:{body.scan_id}:{probe['probe_id']}"[:160]
    if receipt:
        evidence.append(
            {
                "id": receipt["attempt_id"],
                "path": "workbench/result",
                "excerpt": receipt["question"]
                + ("\n本次记录为使用提示。" if receipt["hinted"] else "\n本次未记录平台提示。")
                + "\n"
                + receipt["source_excerpt"]
                + "\n测试观察：" + json.dumps(receipt.get("observations", []), ensure_ascii=False)[:800],
                "source_type": "workbench_run",
            }
        )
    request = {
        "purpose": "assessment" if origin == "rubric" else "interview_turn",
        "request_id": trace,
        "trace_id": trace,
        "mode": "training",
        "session_id": body.session_id or "",
        "mission_id": body.mission_id,
        "revision": body.scan_id or "",
        "question": body.question[:1500],
        "answer": body.answer,
        "claim": "依据实际题面、源码改动和候选人最后确认的解释判断其推演。区分两版代码。下一步请用中文向候选人问一个可验证的具体问题。",
        "history": [f"问：{t['question'][:500]} 答：{t['answer'][:800]}" for t in body.history[-12:]],
        "evidence": evidence,
    }
    request["claim"] += " 当前有同技能训练工作台。" if challenge_available else " 当前没有可进入的匹配工作台。"
    words = [w for w in getattr(body, "speech_uncertain_words", []) if w in body.answer]
    if words:
        request["history"] = request["history"][-11:] + ["语音听写低置信片段：" + json.dumps(words, ensure_ascii=False)]
    if receipt:
        prior = {k: last_turn.get(k) for k in ("turn_id", "question", "answer", "retained_quote")}
        if last_turn.get("verdict") in {"supported", "contradicted", "insufficient"}:
            request["prior_verdict"] = last_turn["verdict"]
        # A separate training task cannot establish a fact about the original repository snapshot.
        request["prior_snapshot"] = last_turn.get("assessment_snapshot") or repository_snapshot
        request["run_snapshot"] = receipt.get("run_snapshot") or ("lab-attempt:" + receipt["attempt_id"])
        request["history"] = request["history"][-11:] + ["待复核的原场问答：" + json.dumps(prior, ensure_ascii=False)]
        if request["prior_snapshot"] == request["run_snapshot"]:
            request["claim"] += " 服务端核实本次执行与原判绑定同一份提交。请核对此次运行的条件和实际输出。"
        else:
            request["claim"] += " 本次执行与原判的快照不同。请核对本次提交上的解释，并单独说明原判的适用范围。"
    elif origin == "rubric":
        request["claim"] = "依据题库参考，核对候选人是否识别了题干中不成立的前提。"
    async def invoke(payload):
        timeout = payload.get("budget", {}).get("total_timeout_s", 150) + 5
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            response = await client.post(
                settings.jiuwen_url + "/interview",
                json=payload,
                headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
            )
            response.raise_for_status()
        value = response.json()
        if value.get("request_id") != payload["request_id"] or value.get("engine") != "openjiuwen":
            raise HTTPException(502, "面试工作流回执与请求不一致")
        return value

    try:
        result = await invoke(request)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(
            status if status in {429, 502, 503, 504} else 502, "openJiuwen未完成本轮评审，回答草稿已保留"
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(503, "无法连接openJiuwen面试服务，回答草稿已保留") from exc
    # The oral question may change the wording, never the independently decided route or verdict.
    if (getattr(body, "interaction_mode", "text") == "voice" and not receipt
            and result.get("next_action") == "clarify" and result.get("retained_quote") and not words):
        refinement_id = uuid4().hex
        refinement = dict(request, purpose="question", request_id=refinement_id, trace_id=refinement_id,
                          claim="围绕候选人已经说明的对象，用一句话追问尚缺的一项证据。"
                                "相邻事实不能自行改写成因果。保留听清的关系，只问仍缺的一项证据。",
                          budget={"total_timeout_s": 12},
                          history=[*request["history"][-10:], "本轮原话：" + body.answer[:800],
                                   "已记录的主张：" + result["retained_quote"] + "。待核实：" + result["next_step"]])
        try:
            spoken = await invoke(refinement)
        except (httpx.HTTPError, HTTPException) as exc:
            result["followup_generation"] = {"status": "unavailable", "request_id": refinement_id,
                                              "error": type(exc).__name__}
        else:
            result["next_step"] = spoken["question"]
            result["followup_generation"] = {"status": "generated", "request_id": refinement_id,
                                              "usage": spoken["usage"], "evidence_ids": spoken["evidence_ids"]}
    usage = result["usage"]
    usage.update(
        mode="openjiuwen",
        prompt_tokens=usage.get("input_tokens"),
        completion_tokens=usage.get("output_tokens"),
        usage_complete=usage.get("complete") is True,
    )
    result.update(
        premise_status="unchecked",
        quote_alignments=[],
        rejected_false_gaps=[],
        followup_question=result["next_step"] or f"在{probe['symbol']}中，哪个运行结果能检验你刚才的判断？",
        workflow_trace=[
            {
                "node": "assessment",
                "engine": "openJiuwen " + result["sdk_version"],
                "status": "ok",
                "duration_ms": result["usage"]["elapsed_ms"],
                "detail": trace,
            }
        ],
    )
    if result.get("next_action") == "challenge" and not challenge_available:
        result.update(next_action="clarify", followup_question="当前没有匹配的实战题。你会用哪个输入区分这两种解释？")
    if result.get("next_action") == "wait":
        result["followup_question"] = "你可以继续讲，准备好再提交。"
    elif result.get("next_action") == "advance":
        result["followup_question"] = "本题已讨论完，可以选择下一题。你还有要补充的内容吗？"
    if origin != "rubric":
        result["assessment_snapshot"] = request.get("run_snapshot") or repository_snapshot
    if receipt and result.get("previous_change") in {"retract", "confirm", "unresolved"}:
        result["previous_assessment_review"] = {
            "turn_id": last_turn["turn_id"], "prior_verdict": last_turn["verdict"],
            "receipt_id": receipt["attempt_id"], "change": result["previous_change"],
            "reason": result["change_reason"],
        }
    return result
