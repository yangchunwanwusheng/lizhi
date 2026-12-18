"""从真实训练检查中截取能区分重试假设的最短投递序列。"""

from collections import Counter

from proofpilot.domain.challenges import TASKS
from proofpilot.domain.source_practice import run_snapshot

from .feedback import apply_prediction, assess_prediction, ungraded_feedback

LAB = "agent-python-idempotent-deliveries"
TOPICS = {
    "retry": "超时后重发原请求",
    "global_id": "不同任务使用同一请求号",
    "ignore_payload": "同一任务同号改内容",
    "fingerprint_only": "内容相同但请求号改变",
    "overwrite": "冲突后保留哪个版本",
}
_MODELS = ("contract", "retry", "ignore_payload", "global_id", "fingerprint_only", "overwrite")
_CHOICES = {"accept": "接收为新请求", "replay": "重放首次结果", "conflict": "拒绝这次冲突"}
_REASON = {
    "retry": "只看到客户端超时还不能确定写入状态。把故障放在写入之后，看重试是否产生第二次效果。",
    "ignore_payload": "固定任务和请求ID，只改变内容，区分重放和冲突。",
    "global_id": "固定请求ID和内容，只改变任务，核对去重范围。",
    "fingerprint_only": "固定任务和内容，只改变请求ID，核对内容相同是否足以判定重复。",
    "overwrite": "冲突之后再送入最初内容，核对哪一次指纹被保留下来。",
}


def offer_retry_probe(result: dict, answer: str) -> bool:
    """引用必须来自当前作答。归属未核实前不计分，题设始终与真实部署分开。"""
    focus = result.pop("retry_focus", "none")
    readiness = result.pop("retry_readiness", "unspecified")
    if result.get("next_action") != "wait":
        result["retry_topics"] = TOPICS
    quote = (result.get("retained_quote") or "").strip()
    if focus not in _REASON or not quote or quote not in answer or result.get("next_action") == "wait":
        return False

    question = select_retry_probe(focus)
    if not question:
        return False
    result.update(
        verdict="ungraded",
        next_action="clarify",
        route_basis="controlled_retry",
        next_step=question["question"],
        summary=f"我先核对你说的「{quote}」。这次只换一个重试条件。",
        strengths=[],
        gaps=[],
        uncertainty="只在给定训练条件下比较，不推断线上系统。",
        change_reason="先核对具体输入，不凭一句话判断是否掌握。",
        evidence_decision={
            "action": "retry_probe",
            "condition": focus,
            "reason": _REASON[focus],
            "initial_readiness": readiness,
            "steps": question["steps"],
            "deliveries": question["records"],
        },
    )
    apply_prediction(result, question)
    return True


def revise_topic(prior: dict, focus: str, answer: str, evidence_id: str):
    """候选人可明确指定待核对条件，不替他选择预测，也不执行代码。"""
    if (
        focus not in TOPICS or focus not in prior.get("retry_topics", {})
        or prior.get("challenge_receipt") or prior.get("challenge_declined") or prior.get("challenge_left")
        or prior.get("next_action") == "wait" or not answer.strip()
    ):
        return None
    result = ungraded_feedback(answer, [], evidence_id, {"mode":"candidate_choice"}, [])
    result.update(retry_focus=focus, retained_quote=answer.strip(), correction_of=prior["turn_id"])
    if not offer_retry_probe(result, answer):
        return None
    result["evidence_decision"].update(origin="candidate", source_turn=prior["turn_id"])
    result["summary"] = f"按你更正的条件继续核对「{TOPICS[focus]}」，先保留原话，不据此评分。"
    return result


def answer_retry_probe(answer: str, prior: dict, evidence_id: str, *, allow_invite: bool) -> dict | None:
    """重新计算服务端已发题目，只有明确选择原选项才核对并决定是否邀请实战。"""
    decision = prior.get("evidence_decision") or {}
    focus = decision.get("condition")
    if decision.get("action") != "retry_probe" or focus not in _REASON:
        return None
    question = select_retry_probe(focus)
    if not question or prior.get("followup_question") != question["question"]:
        return None
    issued = prior.get("verify_prompt") or {}
    if issued.get("question") != question["question"] or issued.get("choices") != question["choices"]:
        return None
    if answer.strip() not in _CHOICES.values():
        return None

    result = assess_prediction(answer, question, evidence_id)
    correct = result["verdict"] == "prediction_correct"
    # 本轮单独选择的邀请许可比上一轮模型对意愿的推测更直接。打开工作台仍需用户接受。
    invite = not correct and allow_invite and not prior.get("challenge_declined")
    goal = f"请实现 process_deliveries，重点核对「{question['test']}」。{_REASON[focus]}"
    if correct:
        follow = "这次预测符合给定规则。回到你的项目，哪条持久化记录能在重试时支持这个判断？"
    elif invite:
        result["challenge_goal"] = goal
        follow = "要去工作台实现刚才这条规则，还是先口头推演最后一次投递？"
    else:
        follow = "先按投递顺序推演。最后一次到来前，你认为已经保存了什么？"
    result.update(
        next_action="challenge" if invite else "clarify",
        next_step=follow,
        followup_question=follow,
        route_basis="retry_result",
        uncertainty="这是一道独立训练题，不是原仓库的运行结果。",
        evidence_decision={
            "action": "retry_result",
            "condition": focus,
            "test": question["test"],
            "reason": "已能区分两种规则，继续核对项目证据。" if correct else _REASON[focus],
            "source_turn": prior["turn_id"],
            "steps": question["steps"],
            "deliveries": question["records"],
            "invite_eligible": allow_invite,
        },
    )
    return result


def select_retry_probe(focus: str) -> dict | None:
    """在受控工作台用例前缀中先找与指定假设分歧的末步，再按长度、最坏剩余组及稳定顺序选择。"""
    if focus not in _REASON:
        return None
    best = None
    for case in TASKS[LAB]["tests"]:
        deliveries = case["input"][0]
        for length in range(2, len(deliveries) + 1):
            prefix = deliveries[:length]
            # 现有跨任务检查同时改变任务与内容。单独固定指纹，避免两个因素同时变化。
            if focus == "global_id" and length == 2 and prefix[0][0] != prefix[1][0] and prefix[0][1] == prefix[1][1]:
                prefix = [prefix[0], [prefix[1][0], *prefix[0][1:]]]
            outcomes = {model: _last_action(prefix, model) for model in _MODELS}
            actual = case["expected"][0][length - 1]
            if outcomes["contract"] != actual:
                raise ValueError("投递模拟器与训练检查定义不一致")
            if outcomes[focus] == actual:
                continue
            # 只改变一个条件。通用重试先核对相同请求的原样重放。
            if focus == "retry" and prefix[0] != prefix[-1]:
                continue
            if focus == "fingerprint_only" and prefix[0][2] != prefix[-1][2]:
                continue
            key = length, max(Counter(outcomes.values()).values())
            if best is None or key < best[0]:
                best = key, prefix, actual, case["name"]
    if not best:
        return None
    _, selected, expected, test = best
    sequence = " → ".join(f"({task}, {key}, {fingerprint})" for task, key, fingerprint in selected)
    return {
        "question": (
            "做个独立推演。每个任务内按请求ID去重，第一次写入成功但响应丢失。"
            "只允许相同内容重放，冲突不改变首次记录。按（任务，请求ID，内容指纹）依次送入：\n"
            f"{sequence}\n最后一次应如何处理？也可以直接解释，或更正我的理解。"
        ),
        "choices": [{"id": k, "label": v} for k, v in _CHOICES.items()],
        "answer_id": expected,
        "steps": len(selected),
        "test": test,
        "records": selected,
        "explanation": f"按本题给定的规则，最后一次应当「{_CHOICES[expected]}」。{_REASON[focus]}",
    }


def retry_task(focus: str) -> tuple[str, dict]:
    """重新装配本场投递训练。保留既有五项检查，并确保所问序列可单独核实。"""
    selected = select_retry_probe(focus)
    if not selected:
        raise ValueError("未找到对应投递条件")
    base = TASKS[LAB]
    records = selected["records"]
    tests = list(base["tests"])
    matched = next((case for case in tests if case["input"] == [records]), None)
    if not matched:
        actions = [_last_action(records[:i], "contract") for i in range(1, len(records) + 1)]
        effects = [entry for entry, action in zip(records, actions, strict=True) if action == "accept"]
        matched = {"name": "本轮单独核对 · " + selected["test"], "input": [records], "expected": [actions, effects]}
        tests.append(matched)
    task = {
        **base,
        "tests": tests,
        "focus_test": matched["name"],
        "title": "投递核对 · " + selected["test"],
        "prompt": f"本轮单独核对的序列为 {records!r}。同时保留原有训练检查。\n" + base["prompt"],
    }
    lab_id = "retry-" + run_snapshot(LAB, task, "").removeprefix("suite:")[:24]
    return lab_id, task


def _last_action(deliveries, model):
    """回放有限、带作用域的幂等键状态。只解释本题的顺序语义。"""
    saved = {}
    for task, request, fingerprint in deliveries:
        key = (task, request)
        if model == "global_id":
            key = request
        elif model == "fingerprint_only":
            key = (task, fingerprint)
        if model == "retry" or key not in saved:
            saved[key] = fingerprint
            action = "accept"
        elif model == "ignore_payload" or saved[key] == fingerprint:
            action = "replay"
        else:
            if model == "overwrite":
                saved[key] = fingerprint
            action = "conflict"
    return action
