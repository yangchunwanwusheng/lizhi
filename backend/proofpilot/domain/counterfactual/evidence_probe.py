"""用两种工程解释的可观察差异选择下一轮取证，全部输入均为受控题设。"""

from .feedback import apply_prediction, assess_prediction


def answer_evidence_probe(answer: str, previous: dict | None, source: dict, evidence_id: str) -> dict | None:
    """只核对该场实际发出的选项；服务端依据源码和上轮原答重建题设。"""
    if not previous:
        return None
    issued = (previous.get("verify_prompt") or {}).get("question")
    if not issued or issued != previous.get("followup_question"):
        return None
    if issued == source["question"]:
        result = assess_prediction(answer, source, evidence_id)
        decision, followup = select_observation(answer, source)
        result["evidence_decision"] = decision
        if followup:
            apply_prediction(result, followup)
        else:
            result["followup_question"] = "你希望先确认哪个前提？可以指出代码位置，或说明缺少哪条运行记录。"
        return result

    # 历史普通追问可照常走语义评审；只重建由本策略实际发出的第二轮题。
    if not previous.get("evidence_decision"):
        return None
    _, followup = select_observation(previous["answer"], source)
    if not followup or issued != followup["question"] or previous["verify_prompt"]["choices"] != followup["choices"]:
        return None
    result = assess_prediction(answer, followup, evidence_id)
    result["followup_question"] = followup["discussion"]
    result["uncertainty"] = "只核对本次练习题设；此前的反馈与本次作答分别保留。"
    if result["verdict"] != "ungraded" and "reference_runs" in followup:
        result["observation_receipt"] = {
            "source": "controlled_retry_model",
            "selected_condition": previous["evidence_decision"]["condition"],
            "runs": followup["reference_runs"],
        }
    return result


def select_observation(answer: str, source: dict) -> tuple[dict, dict | None]:
    """选择澄清、源码定位、调换故障点或重试实验；自由解释保持未评分。"""
    choice = next((c["id"] for c in source["choices"] if c["label"] == answer.strip()), None)
    if choice is None:
        return {"action": "clarify", "reason": "还没有明确的两版预测，先听你说明需要确认的条件。"}, None
    if choice == source["answer_id"]:
        return _retry_probe()

    first_commits = source["answer_id"] == "no_yes"
    if choice in {"yes_no", "no_yes"}:
        decision = {"action": "locate_order", "reason": "两个结果与源码顺序相反，先核实你读的是哪个版本。"}
        labels = ["原版先执行commit", "改版先执行commit"]
        return decision, {
            "question": "先假设两个操作均成功。只看这次diff，哪个版本先执行commit？",
            "choices": [{"id": str(i), "label": label} for i, label in enumerate(labels)],
            "answer_id": "0" if first_commits else "1",
            "explanation": f"源码顺序核对结果为「{labels[0 if first_commits else 1]}」。",
            "discussion": "如果换成入队失败，刚定位的顺序如何影响已经提交的记录？",
        }

    decision = {"action": "change_fault", "reason": "你给两版选了相同结果，换一个故障点核对操作顺序是否会改变观察。"}
    expected = "yes_no" if first_commits else "no_yes"
    label = next(c["label"] for c in source["choices"] if c["id"] == expected)
    return decision, {
        "question": "改为enqueue在产生效果前抛错并中止。两版从同样的未提交记录开始，若执行到commit则提交成功且持久。没有其他写入。失败后，原版和改版分别有已提交记录吗？",
        "choices": source["choices"],
        "answer_id": expected,
        "explanation": f"核对已提交记录得到「{label}」。只有先执行commit的版本在入队失败前完成了提交。",
        "discussion": "实际系统中你会查哪条持久化记录，确认事务在哪一步结束？",
    }


def retry_trace(fault: str, *, reuse_key: bool) -> tuple[list[str], int]:
    """模拟相同业务的至多两次请求，返回实际尝试的键及已持久化工单数。"""
    if fault not in {"success", "before_write", "lost_reply"}:
        raise ValueError(f"未知故障条件 {fault}")
    keys = []
    orders = set()
    for attempt in range(2):
        key = "K1" if reuse_key or attempt == 0 else "K2"
        keys.append(key)
        if attempt == 0 and fault == "before_write":
            continue
        orders.add(key)
        if attempt == 0 and fault == "lost_reply":
            continue
        break
    return keys, len(orders)


def _retry_probe() -> tuple[dict, dict]:
    """选取能区分稳定键和逐次换键且尝试次数最少的观测条件。"""
    conditions = {
        "success": "第一次请求成功收到响应",
        "before_write": "第一次请求在写入前失败，随后重试一次",
        "lost_reply": "第一次已写入但响应丢失，随后重试一次",
    }
    runs = []
    for fault, description in conditions.items():
        stable_keys, stable_count = retry_trace(fault, reuse_key=True)
        fresh_keys, fresh_count = retry_trace(fault, reuse_key=False)
        runs.append(
            {
                "condition": fault,
                "description": description,
                "stable_keys": stable_keys,
                "stable_count": stable_count,
                "fresh_keys": fresh_keys,
                "fresh_count": fresh_count,
            }
        )
    distinguishing = [r for r in runs if r["stable_count"] != r["fresh_count"]]
    selected = min(distinguishing, key=lambda r: len(r["stable_keys"]))
    fault = selected["condition"]
    stable, fresh = selected["stable_count"], selected["fresh_count"]
    reason = "已经核对了提交顺序。现在选一个能检验两种重试实现是否等效的故障条件。"
    return {"action": "contrast_retry", "condition": fault, "reason": reason}, {
        "question": f"换一个工单任务。服务端在整个实验中按键去重，初始工单为空。{conditions[fault]}，其余请求成功。方案甲重用业务键，乙每次尝试换键。两版最终各有几条工单？",
        "choices": [{"id": f"{a}_{b}", "label": f"甲{a}条，乙{b}条"} for a in (1, 2) for b in (1, 2)],
        "answer_id": f"{stable}_{fresh}",
        "explanation": f"题设回放：甲依次使用{'、'.join(selected['stable_keys'])}，留下{stable}条；乙依次使用{'、'.join(selected['fresh_keys'])}，留下{fresh}条。",
        "discussion": "在你的项目中，换进程重试时业务键从哪里恢复？请指出能核查的代码或记录。",
        "reference_runs": runs,
    }
