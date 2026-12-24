"""源码面试场次。以数据库中的操作快照和已完成回答计算活动时间与下一问。"""

from collections import Counter
from datetime import datetime
from uuid import uuid4

from proofpilot.core.errors import StateConflictError
from proofpilot.domain import approach, interview_plan, tempo
from proofpilot.domain.counterfactual.feedback import review_view
from proofpilot.domain.interview_timeline import merged_turn_ids, retracted_turn_ids


def latest_clock(records):
    """回答和手动操作共用版本序列，便于多窗口提交时检测冲突。"""
    clock = None
    for row in records:
        data = row.data
        if row.kind == "event" and data.get("action") == "studio_interview":
            clock = dict(data)
        elif clock and row.kind == "counterfactual_turn" and data.get("session_id") == clock["session_id"]:
            clock["revision"] = max(clock["revision"], data["session_revision"])
    return clock


_STAGE_STATE = ("stage_index", "stage_start", "stage_history", "handoff", "return_anchor", "minutes", "replans")


def reopen_stage(records, clock, turn_id):
    """上一答把场次带进了下一环节，本人又接着说。退回原来的环节重新决定，计时照走。"""
    # 一答可能分几次说完，每次都转过场，要退到最初那句之前。
    joined = {row.id: row.data.get("continues") for row in records if row.kind == "counterfactual_turn"}
    parts = [turn_id]
    while joined[parts[-1]]:
        parts.append(joined[parts[-1]])
    at = next(i for i, row in enumerate(records) if row.id == parts[-1])
    before = latest_clock([r for r in records[:at] if (r.data.get("handoff") or {}).get("turn_id") not in parts])
    return {**{k: v for k, v in clock.items() if k not in _STAGE_STATE},
            **{k: before[k] for k in _STAGE_STATE if k in before}}


def active_seconds(clock, now: datetime) -> float:
    """只累加运行区间，使用服务端时间，暂停期间维持原值。"""
    elapsed = clock["elapsed_seconds"]
    if clock["status"] == "running":
        elapsed += max(0.0, (now - datetime.fromisoformat(clock["running_since"])).total_seconds())
    elif (challenge := clock.get("challenge")) and challenge.get("counts_in_session"):
        elapsed += max(0.0, (now - datetime.fromisoformat(challenge["opened_at"])).total_seconds())
    return elapsed


def change_clock(clock, operation, duration, now):
    """生成下一次操作快照。结束仅由显式操作触发。"""
    revision = clock["revision"] + 1 if clock else 1
    if operation == "start":
        if clock and clock["status"] != "finished":
            raise StateConflictError("请先结束当前面试")
        return {
            "action": "studio_interview",
            "session_id": uuid4().hex,
            "revision": revision,
            "duration_minutes": duration,
            "status": "running",
            "elapsed_seconds": 0,
            "running_since": now.isoformat(),
        }
    if not clock or clock["status"] == "finished":
        raise StateConflictError("没有进行中的面试")
    state = {**clock, "revision": revision}
    if operation in {"resume", "finish"}:
        state["elapsed_seconds"] = active_seconds(clock, now)
        state.pop("challenge", None)
    if operation == "resize":
        state["duration_minutes"] = duration
    elif operation == "resume":
        if clock["status"] != "paused":
            raise StateConflictError("面试当前未暂停")
        state.update(status="running", running_since=now.isoformat())
    else:
        if operation == "pause" and clock["status"] != "running":
            raise StateConflictError("面试当前未运行")
        state.update(
            status="paused" if operation == "pause" else "finished",
            elapsed_seconds=active_seconds(clock, now),
            running_since=None,
        )
    return state


def session_view(records, clock, scan, now, *, just_answered=None):
    """根据场内已谈及的源码、回答缺口和最近三轮活动用时安排下一步。"""
    if not clock:
        return None
    merged = merged_turn_ids(records)
    turns = [
        review_view(r.data) for r in records if r.kind == "counterfactual_turn" and r.data.get("session_id") == clock["session_id"]
        and r.id not in merged
    ]
    if just_answered is not None:
        turns.append(just_answered)
    elapsed = int(active_seconds(clock, now))
    pacing = next_probe(clock["duration_minutes"], elapsed, turns, scan)
    plan = interview_plan.plan_for(records, clock)
    return {
        **({"agenda": interview_plan.stage_progress(clock, plan, elapsed, turns)} if plan else {}),
        "session_id": clock["session_id"],
        "revision": clock["revision"],
        "status": clock["status"],
        "duration_minutes": clock["duration_minutes"],
        "elapsed_seconds": elapsed,
        "as_of": now.isoformat(),
        "challenge": clock.get("challenge"),
        "pacing": pacing,
        **(_rhythm(records, clock, plan, elapsed, merged) if plan and plan.get("live") else {}),
    }


def _rhythm(records, clock, plan, elapsed, merged):
    """面试间顶上那几行：现在的快慢、改过的安排、面到第几段、还剩多久。"""
    sid = clock["session_id"]
    dropped = retracted_turn_ids(records)
    turns = [{**review_view(r.data), "turn_id": r.id, **({"retracted": True} if (sid, r.id) in dropped else {})}
             for r in records if r.kind == "counterfactual_turn" and r.data.get("session_id") == sid and r.id not in merged]
    reclaimed = {t.get("reclaim_of") for t in turns}
    index, stages = clock["stage_index"], plan["stages"]
    return {
        "tempo": tempo.state([t for t in turns if t["turn_id"] not in reclaimed], sid, approach.bound(plan).value("level", 2)).view(),
        "replans": clock.get("replans") or [],
        "approaches": [{"id": a["id"], "line": a["line"]} for a in plan.get("approaches") or ()], **approach.announced(plan),
        "outlook": {
            "index": index + 1, "total": len(stages),
            "minutes_left": max(0, -(-(clock["duration_minutes"] * 60 - elapsed) // 60)),
            "next": stages[index + 1]["title"] if index + 1 < len(stages) else "",
        },
    }


def next_probe(minutes, elapsed, turns, scan):
    """时间充足时追问具体缺口并轮换覆盖，临近结束时给出口头可答的小问题。"""
    target = minutes * 60
    remaining = target * 1.1 - elapsed
    durations = [turn["answer_seconds"] for turn in turns[-3:]]
    typical = sum(durations) / len(durations) if durations else 180
    probes = (scan or {}).get("counterfactual_probes", [])
    in_scan = [t for t in turns if scan and t.get("scan_id") == scan["scan_id"] and t.get("probe_index") is not None]
    counts = Counter(t["probe_index"] for t in in_scan)
    last = turns[-1] if turns else {}
    idx = last.get("probe_index") if scan and last.get("scan_id") == scan["scan_id"] else None
    fallback = min(range(len(probes)), key=lambda i: (counts[i], i == idx, i)) if probes else None

    if elapsed >= target or (elapsed >= target * 0.9 and (not last.get("gaps") or remaining < typical)):
        return {
            "kind": "close",
            "label": "可以收尾。若想继续，用一个具体结果核对刚才的判断。",
            "probe_index": idx if idx is not None else fallback,
        }
    if elapsed >= target * 0.9 or (durations and remaining < typical + min(480, target * 0.08)):
        return {
            "kind": "focus",
            "label": "这一轮集中核实一个细节。",
            "probe_index": idx if idx is not None else fallback,
        }
    if idx is not None and last.get("next_action") == "wait":
        return {"kind": "probe", "label": "留在这道题，准备好再继续。", "probe_index": idx}
    if idx is not None and last.get("rule_offer"):
        return {"kind": "probe", "label": "先核对面试官的理解，可以直接更正。", "probe_index": idx}
    if idx is not None and last.get("case_decision"):
        return {"kind": "probe", "label": "这一轮只讨论刚选出的新输入。", "probe_index": idx}
    if idx is not None and (last.get("evidence_decision") or {}).get("action") in {"retry_probe", "retry_result"}:
        return {"kind": "probe", "label": "按这组投递顺序核对，不将推演当成项目实测。", "probe_index": idx}
    if idx is not None and last.get("verify_prompt"):
        return {"kind": "probe", "label": "用本题两版代码的具体结果核对刚才的推演。", "probe_index": idx}
    if idx is not None and counts[idx] == 1 and last.get("gaps"):
        return {"kind": "probe", "label": "刚才的回答还有一处可以用源码核实，继续这道题。", "probe_index": idx}
    return {"kind": "advance", "label": "从本场讨论较少的源码题继续。", "probe_index": fallback}


def short_followup(answer: str, probe: dict | None, previous: str) -> str:
    """在选中的源码问题里，用作答者原话发出一项可观察的短追问。"""
    excerpt = answer.strip()[:45]
    subject = f"在 {probe['symbol']} 中" if probe and probe.get("symbol") else "在这段代码里"
    question = f"你刚才说「{excerpt}」。{subject}，看到什么结果能核实这一点？"
    if question == previous:
        question = f"{subject}，哪一种不同的结果会让你修改刚才的判断？"
    return question
