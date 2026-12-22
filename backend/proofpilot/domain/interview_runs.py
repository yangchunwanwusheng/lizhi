"""工作台回场的只读投影。核对已存在的记录，不重跑、不重判、不改写原始回执。"""

import hashlib

_KEYS = ("challenge_id", "task_version", "case_scope_id", "run_id", "source_sha256")
_VERSION_KEYS = ("task_version", "case_scope_id", "run_id")
HELP = {
    "none": "本次没有工作台协助记录",
    "advice": "收到文字建议，未记录代码采纳",
    "proposal": "看过代码提案，未记录采纳",
    "applied": "有采纳代码提案的记录",
}
UNKNOWN = "这次实战暂不能验证。先继续口述，你会怎样核对自己的判断？"


def _kind(data, receipt):
    advice, proposed, applied = (data.get(key) for key in ("provided_advice", "provided_proposals", "applied_proposals"))
    if not all(type(n) is int and n >= 0 for n in (advice, proposed, applied)) or applied > proposed:
        return None
    assisted = bool(advice or proposed)
    if any(v is not assisted for v in (receipt.get("hinted"), data.get("hinted"), data.get("ai_assisted"))):
        return None
    return "applied" if applied else "proposal" if proposed else "advice" if advice else "none"


def _verified(row, receipt, freeze, turn_id, sid):
    data = row.data
    context = freeze.get("context") or {}
    task = freeze.get("frozen_task") or {}
    run = data.get("run_result") or {}
    if not sid or receipt.get("session_id") != sid or row.id != receipt.get("attempt_id"):
        return False
    required = {"mission_id": getattr(row, "mission_id", None), "interview_session_id": sid, "linked_turn": turn_id, "challenge_id": data.get("challenge_id"),
                "entry_source": "interview", "task_id": data.get("task_id")}
    if any(not value or context.get(k) != value or data.get(k) != value for k, value in required.items()):
        return False
    if (not receipt.get("mode") or receipt.get("mode") != context.get("mode")
            or receipt.get("mode") != data.get("workbench_mode")):
        return False
    if any(not isinstance(data.get(k), str) or not data[k].strip() or data[k] != receipt.get(k) for k in _KEYS):
        return False
    if any(task.get(k) != data[k] for k in ("task_version", "case_scope_id")):
        return False
    source = data.get("source")
    if not isinstance(source, str) or hashlib.sha256(source.encode()).hexdigest() != data["source_sha256"]:
        return False
    if data.get("execution") != "completed" or not receipt.get("question") or not data.get("verdict"):
        return False
    if any(run.get(k) != data.get(k) for k in (*_VERSION_KEYS, "source_sha256", "execution", "passed",
                                             "passed_count", "total_count", "verdict")):
        return False
    if any(receipt.get(k) != data.get(k) for k in ("passed_count", "total_count", "verdict", "hidden_summary")):
        return False
    if type(data.get("passed")) is not bool or receipt.get("suite_passed") is not data["passed"]:
        return False
    passed, total = data.get("passed_count"), data.get("total_count")
    if type(passed) is not int or type(total) is not int or not (0 <= passed <= total and total > 0):
        return False
    return True


def project(records):
    """按真实attempt行号定位。缺少新字段的历史记录仍可读，不授予新版的已核实标记。"""
    turns = {(getattr(r, "mission_id", None), r.id): r.data.get("session_id")
             for r in records if r.kind == "counterfactual_turn"}
    freezes = {}
    for row in records:
        if row.kind == "event" and row.data.get("action") == "workbench_challenge":
            key = (getattr(row, "mission_id", None), (row.data.get("context") or {}).get("challenge_id"))
            freezes[key] = row.data if key not in freezes else {}
    result = {}
    for row in records:
        data = row.data
        if row.kind != "attempt" or not (receipt := data.get("challenge_receipt")):
            continue
        turn_id = data.get("challenge_turn_id")
        mid = getattr(row, "mission_id", None)
        sid = turns.get((mid, turn_id))
        freeze = freezes.get((mid, data.get("challenge_id")), {})
        versioned = any(k in item for item in (data, receipt, freeze.get("frozen_task") or {}) for k in _VERSION_KEYS)
        if not versioned and (not sid or sid == receipt.get("session_id")) and receipt.get("attempt_id", row.id) == row.id:
            result[row.id] = {k: v for k, v in receipt.items() if k not in {"verification", "help_kind"}}
            continue
        kind = _kind(data, receipt)
        if not kind or not _verified(row, receipt, freeze, turn_id, sid):
            result[row.id] = {
                "verification": "unverified", "session_id": sid, "attempt_id": row.id,
                "question": UNKNOWN, "hinted": None,
            }
            continue
        # 只从当前已绑定的运行中取公开用例。既不回传隐藏输入，也不采信任意摘录。
        checks = [{"name": t["name"], "passed": t["passed"]} for t in data["run_result"].get("tests", [])
                  if not t.get("not_run") and isinstance(t.get("name"), str) and type(t.get("passed")) is bool]
        result[row.id] = {
            **{k: receipt[k] for k in (*_KEYS, "attempt_id", "session_id", "question", "hinted", "suite_passed",
                                       "passed_count", "total_count", "verdict", "mode")},
            "practice_seconds": receipt.get("practice_seconds"), "hidden_summary": receipt.get("hidden_summary"),
            "observations": checks[:6], "source_excerpt": data["source"][:700],
            "verification": "verified", "help_kind": kind,
        }
    return result
