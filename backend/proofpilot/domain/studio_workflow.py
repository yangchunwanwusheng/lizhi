"""将已确认的题面、作答与实战回执送入内部 openJiuwen 服务。"""

import asyncio
import json
import logging
from functools import cache
from uuid import uuid4

import httpx
from fastapi import HTTPException

from proofpilot.core.config import get_settings
from proofpilot.domain.counterfactual.feedback import review_view
from proofpilot.domain.counterfactual.retry_probe import offer_retry_probe
from proofpilot.domain.source_practice import (
    CONSENT,
    PREDICTIONS,
    apply_plan,
    check_first_prediction,
    comparison_input,
    explain_review,
    offer_rule_check,
)

PREMISE_PROBE = {
    "probe_id": "cf-premise-pg-isolation",
    "symbol": "Read Committed",
    "path": "内置题库/事务可见性",
    "question": "在 PostgreSQL 默认 Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接反驳题干前提不成立，检验前提核验机制。）",
    "unified_diff": "题干含错误前提。事务不能读取另一事务尚未提交的行。唯一键冲突可能需要等待，提交后以新语句回读，回滚则重新判定。",
}


@cache
def _certificates():
    """读一遍系统证书要二三十毫秒，还会卡住别的请求，每次调用都重读，接话就慢一截。

    只共用这一份：它不记连接、不记身份，也不挂在哪个事件循环上。连接照旧每次新开、用完就关，取消了也不会把半截响应留给下一句。
    """
    return httpx.create_ssl_context(trust_env=False)


async def invoke_workflow(payload):
    """统一校验内部调用身份，繁忙、断线和超时由用户选择是否重试。"""
    settings = get_settings()
    timeout = payload.get("budget", {}).get("total_timeout_s", 150) + 5
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, verify=_certificates()) as client:
            response = await client.post(
                settings.jiuwen_url + "/interview",
                json=payload,
                headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
            )
            response.raise_for_status()
    except asyncio.CancelledError:
        if payload.get("purpose") == "live_turn" and payload.get("request_id"):
            # 断开本地HTTP连接不会让独立的工作流进程停止。按原请求号撤销，不能重试生成。
            try:
                async with asyncio.timeout(1), httpx.AsyncClient(timeout=1, trust_env=False, verify=_certificates()) as control:
                    cancelled = await control.delete(
                        settings.jiuwen_url + "/requests/" + payload["request_id"],
                        headers={"Authorization": f"Bearer {settings.jiuwen_service_token}"},
                    )
                    cancelled.raise_for_status()
            except (TimeoutError, httpx.HTTPError) as exc:
                logging.getLogger(__name__).warning("未能确认工作流取消 (%s)", type(exc).__name__)
        raise
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        reasons = {429: "面试服务繁忙", 502: "回复未通过证据核对", 503: "面试服务暂不可用", 504: "面试服务响应超时"}
        if status in {503, 504} and exc.response.headers.get("X-Workflow-Failure") == "connect":
            raise HTTPException(status, "未连上模型服务，请稍后再试。",
                                headers={"X-Workflow-Failure": "connect"}) from exc
        # 模型选了本轮没开放的去向。带上原因，现场可以换个允许的接法，不必让整轮作废。
        refused = status == 502 and exc.response.headers.get("X-Workflow-Failure") == "action"
        raise HTTPException(status if status in reasons else 502, reasons.get(status, "工作流未完成") + "，请稍后重试。",
                            headers={"X-Workflow-Failure": "action"} if refused else None) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "等待面试回复超时，请核对记录后重试。") from exc
    except httpx.RequestError as exc:
        raise HTTPException(503, "无法连接openJiuwen面试服务，请检查连接后重试。") from exc
    try:
        value = response.json()
    except ValueError:
        raise HTTPException(502, "面试工作流回执格式不正确，请稍后重试。") from None
    if not isinstance(value, dict) or value.get("request_id") != payload["request_id"] or value.get("engine") != "openjiuwen":
        raise HTTPException(502, "面试工作流回执与请求不一致")
    return value


def receipt_followup(result: dict, receipt: dict) -> dict:
    """实测输出由运行器提供。模型只能选择下一项核对，不再生成一份竞争判词。"""
    if receipt["attempt_id"] not in result.get("evidence_ids", []):
        raise HTTPException(502, "回场工作流未引用本次实战。")
    focus = result["focus"]
    checks = receipt.get("observations", [])
    observed = receipt.get("focus_test") or (checks[0] if checks else None)
    if not observed and focus != "wait":
        focus = "reproduce"
    fact = "这次执行没有可核对的测试输出。"
    if observed and "actual_preview" in observed and "expected_preview" in observed:
        fact = (f"「{observed['name']}」实测 {observed['actual_preview']}，"
                f"样例预期 {observed['expected_preview']}。")
    elif observed:
        # 普通训练与隔离执行可能只公开通过状态，不能把未公开的输出当成空值。
        fact = f"检查「{observed['name']}」{'通过' if observed['passed'] else '未通过'}。"
    options = {
        "trace": "如果只能记录一个中间值，你会选哪一步来验证刚才的解释？",
        "boundary": "换一个能区分两种实现的输入，你会怎样预测结果？",
        "scope": "这次运行能证明原项目的哪一点，哪些条件还需要单独核实？",
        "reproduce": "要让这次检查可复现，你会先核对哪个输入或执行条件？",
        "wait": "我先等你把想法说完。",
        "advance": "这一轮的观察已记录，可以转到下一环节，或继续补充。",
    }
    return {
        **result, "focus": focus, "verdict": "ungraded", "next_action": focus if focus in {"advance", "wait"} else "clarify",
        "summary": fact + "本次口头解释单独记录，未计入技术评分。", "next_step": options[focus],
        "strengths": [], "gaps": [], "uncertainty": "回执只覆盖这次实际执行的条件。",
    }


async def assess_turn(body, probe, last_turn, origin, prediction, *, challenge_available=False, stage_context=None):
    """评估服务器恢复的源码题，保留可核对的模型和用量回执。"""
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
    first_answer = (not last_turn and not body.history) or bool((last_turn or {}).get("awaiting_first_answer"))
    if prediction and not receipt:
        # Keep hypothetical conditions visibly separate from repository observations.
        evidence[0]["excerpt"] += "\n受控题设（独立队列，提交抛错后函数中止）：" + prediction["explanation"]
        evidence[0]["excerpt"] = evidence[0]["excerpt"][:3000]
    repository_snapshot = probe.get("assessment_snapshot") or f"repo:{body.scan_id}:{probe['probe_id']}"[:160]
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
        evidence[-1]["excerpt"] = evidence[-1]["excerpt"][:3000]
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
    if probe.get("lab_id"):
        request["claim"] = (
            "本题只读原文件，没有改版。只评估候选人对这组固定训练检查的预测，区分规范正确性与实际通过。"
            "若源码已有充分证据就继续。若尚不能确定全部通过或至少一项失败、已获实战许可，"
            "可原样运行工作台，用这两个结果区分。训练任务要求如下。\n" + probe["lab_prompt"]
        )
    if probe.get("project_task"):
        if first_answer and last_turn:
            # Keep withdrawn material in the transcript only, outside the new assessment.
            request.update(question=probe["question"][:1500], history=[])
        request["claim"] = (
            "只判断所选独立函数在候选人提供的这些输入上是否符合预期。没有加载项目其余部分。"
            "区分传入实参、规范和实际返回值。运行预测命中不代表已解释正确。回场单独核对本人解释。\n" + probe["lab_prompt"]
        )
        facts = probe.get("input_facts")
        if facts:
            request["claim"] += "\n服务端按Python实参核算，请直接使用这些长度：" + "；".join(facts)
        if (body.session_id and first_answer
                and body.answer.strip().removesuffix(CONSENT).strip() not in PREDICTIONS
                and len(probe["project_task"]["tests"][0]["input"]) == 1):
            request["propose_rule"] = True
    request["claim"] += " 当前有同技能训练工作台。" if challenge_available else " 当前没有可进入的匹配工作台。"
    # 新版将许可与原话分开，旧记录和明确口述仍沿用原判断。
    prediction_permitted = getattr(body, "allow_prediction_invitation", False) or body.answer.strip().endswith(CONSENT)
    if (last_turn or {}).get("challenge_declined"):
        request["claim"] += " 候选人已拒绝上轮实战邀请，本轮先继续口头追问。"
    elif challenge_available and not receipt and probe.get("lab_id") and prediction_permitted:
        if body.answer.strip().removesuffix(CONSENT).strip() in PREDICTIONS:
            request["claim"] += " 候选人已允许在预测有分歧时提议实战，尚未接受邀请。"
            request["candidates"] = [{
                "action": "verify_prediction", "eligible": True, "detail": probe["practice_goal"],
            }]
    words = [w for w in getattr(body, "speech_uncertain_words", []) if w in body.answer]
    if first_answer and prediction and body.session_id and not words and probe.get("skill_domain") == "permissions-recovery":
        request["inspect_retry"] = True
    if words:
        request["history"] = request["history"][-11:] + ["语音听写低置信片段：" + json.dumps(words, ensure_ascii=False)]
    plan = (last_turn or {}).get("pending_case")
    if plan:
        request["claim"] = (
            f"本轮只讨论 {plan['call']}，候选人已确认复述并填写预测 {plan['predicted']}。"
            "这是一条独立的新输入，还没有执行。用户已在界面选择由面试官决定是否建议实战，"
            "这允许提议，不能替他打开工作台。单纯解释返回值不等于拒绝实战。"
            "若本轮明确拒绝才填oral_only，若撤回或需要思考填speaking，其余填practice_permitted。"
            "不要评价之前的样例。"
        )
        request["candidates"] = [{"action": plan["action"], "eligible": True, "detail": plan["reason"]}]
    elif last_turn and last_turn.get("rule_offer") and not receipt:
        choice = getattr(body, "rule_response", None)
        if choice == "confirm":
            request["claim"] += "\n用户已明确确认上一轮规则的复述。只评价这次新输入的预测和解释。"
            if check := last_turn.get("new_input_check"):
                request["claim"] += "\n服务器运行原函数观察如下。\n" + json.dumps(
                    {k: check[k] for k in ("call", "predicted", "actual", "matched", "execution") if k in check},
                    ensure_ascii=False,
                )
        else:
            request["claim"] += "\n上一轮复述未获确认或已被纠正，不可据此扣分。只用当前原话，保留候选人的更正。"
    if receipt:
        request["purpose"] = "receipt_followup"
        request["claim"] = "已收到本轮提交的运行记录。只选择接下来要核实的一步。"
        prior = {k: last_turn.get(k) for k in ("turn_id", "question", "answer", "retained_quote")}
        if boundary := receipt.get("focused_case"):
            request["claim"] = (
                f"独立边界检查只核对 {boundary['call']} 是否返回本人预测的 {boundary['predicted']}。"
                "不要据此改判其他输入。先对照本次回执，再评价新的口头解释。"
            )
            prior["prediction"] = boundary["predicted"]
        if last_turn.get("verdict") in {"supported", "contradicted", "insufficient"}:
            request["prior_verdict"] = last_turn["verdict"]
        # A separate training task cannot establish a fact about the original repository snapshot.
        request["prior_snapshot"] = last_turn.get("assessment_snapshot") or repository_snapshot
        request["run_snapshot"] = receipt.get("run_snapshot") or ("lab-attempt:" + receipt["attempt_id"])
        if probe.get("lab_id"):
            request["prior_snapshot"] = last_turn.get("assessment_snapshot") or ""
            request["run_comparison"] = comparison_input(last_turn, receipt)
        request["history"] = request["history"][-11:] + ["待复核的原场问答：" + json.dumps(prior, ensure_ascii=False)]
        if check := last_turn.get("new_input_check"):
            request["claim"] += (
                "另有一次回场新输入检查。只用它核对本轮预测和解释，旧主张只按原测试复核。"
                "变体是用来选题的假设，并非候选人的改动或错误。以下为服务端独立观察。\n"
                + json.dumps({k: check[k] for k in ("call", "predicted", "actual", "matched", "execution") if k in check},
                             ensure_ascii=False)
            )
        if request["prior_snapshot"] == request["run_snapshot"]:
            request["claim"] += " 服务端核实本次执行与原判绑定同一份提交。请核对此次运行的条件和实际输出。"
        else:
            request["claim"] += " 本次执行与原判的快照不同。请核对本次提交上的解释，并单独说明原判的适用范围。"
    elif origin == "rubric":
        request["claim"] = "依据题库参考，核对候选人是否识别了题干中不成立的前提。"
    if stage_context:
        request["history"] = (stage_context["history"] + request["history"])[-12:]
        request["claim"] = stage_context["instructions"] + "\n" + request["claim"]
    result = await invoke_workflow(request)
    if receipt:
        result = receipt_followup(result, receipt)
        if not probe.get("lab_id"):
            result.update(previous_change="unresolved", change_reason="本次是独立训练，不能据此裁决原项目实现。")
    # A verified local question already has exact wording. Do not buy a second
    # generation only to discard it or let it change the input being checked.
    if first_answer and probe["probe_id"] in result.get("evidence_ids", []):
        if interpretation := result.get("retry_interpretation"):
            interpretation["readiness"] = result.get("retry_readiness")
        if request.get("inspect_retry"):
            offer_retry_probe(result, body.answer)
        check_first_prediction(result, probe, body.answer, allow_invitation=prediction_permitted)
        if request.get("propose_rule") and not words:
            offer_rule_check(result, probe, body.answer)
    result.pop("rule_expression", None)
    result.pop("rule_summary", None)
    if plan:
        apply_plan(result, probe, plan)
    # The oral question may change the wording, never the independently decided route or verdict.
    if (getattr(body, "interaction_mode", "text") == "voice" and not receipt and not plan
            and not result.get("rule_offer") and not result.get("static_review") and not result.get("verify_prompt")
            and result.get("next_action") == "clarify" and result.get("retained_quote") and not words):
        refinement_id = uuid4().hex
        refinement = dict(request, purpose="question", request_id=refinement_id, trace_id=refinement_id,
                          claim="围绕候选人已经说明的对象，用一句话追问尚缺的一项证据。"
                                "相邻事实不能自行改写成因果。保留听清的关系，只问仍缺的一项证据。",
                          budget={"total_timeout_s": 12},
                          history=[*request["history"][-10:], "本轮原话：" + body.answer[:800],
                                   "已记录的主张：" + result["retained_quote"] + "。待核实：" + result["next_step"]])
        try:
            spoken = await invoke_workflow(refinement)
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
    if receipt and result.get("next_action") == "challenge":
        result.update(next_action="clarify", followup_question="这次结果支持了哪项判断？还有哪个边界没有测到？")
    if result.get("next_action") == "challenge" and (last_turn or {}).get("challenge_declined"):
        result.update(next_action="clarify", followup_question="先不打开工作台。你会怎样从代码推导出这个结果？")
    if result.get("next_action") == "challenge" and not challenge_available:
        result.update(next_action="clarify", followup_question="当前没有匹配的实战题。你会用哪个输入区分这两种解释？")
    if (result.get("next_action") == "challenge" and first_answer and probe.get("lab_id")
            and body.answer.strip() in PREDICTIONS and not prediction_permitted):
        result.update(next_action="clarify", followup_question="请先口头解释，哪个输入最能核对这次预测？")
        result.pop("challenge_goal", None)
    if result.get("next_action") == "wait":
        result["followup_question"] = "你可以继续讲，准备好再提交。"
    elif result.get("next_action") == "advance" and not result.get("static_review"):
        result["followup_question"] = "本题已讨论完，可以选择下一题。你还有要补充的内容吗？"
    if origin != "rubric" and not result.get("case_decision"):
        result["assessment_snapshot"] = request.get("run_snapshot") or repository_snapshot
    if receipt and probe.get("lab_id"):
        review = result.get("receipt_review")
        if not review or review.get("receipt_id") != receipt["attempt_id"]:
            raise HTTPException(502, "工作流没有返回对应的原文件核对记录")
        result["change_reason"] = explain_review(review)
        if review["change"] == "retract":
            result["followup_question"] = "刚才的判断有误，我撤回原判。" + result["followup_question"]
        if boundary := receipt.get("focused_case"):
            result["change_reason"] = f"仅核对 {boundary['call']}。{result['change_reason']}"
        result["workflow_trace"][0]["detail"] += f" · receipt_review {receipt['attempt_id']} {review['basis']}"
    if receipt and result.get("previous_change") in {"retract", "confirm", "unresolved"}:
        result["previous_assessment_review"] = {
            "turn_id": last_turn["turn_id"], "prior_verdict": last_turn["verdict"],
            "receipt_id": receipt["attempt_id"], "change": result["previous_change"],
            "reason": result["change_reason"],
        }
    return review_view(result)
