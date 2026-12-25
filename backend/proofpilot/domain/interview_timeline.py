"""Project committed B/C records into a session timeline for review and analysis."""

from datetime import UTC

from proofpilot.domain import interview_runs
from proofpilot.domain.counterfactual.feedback import review_view


def merged_turn_ids(records):
    """交卷后又接着说的，整段记在后一条上。前半句不再单独算一答，记录仍留在库里。"""
    return {row.data["continues"] for row in records if row.kind == "counterfactual_turn" and row.data.get("continues")}


def retracted_turn_ids(records):
    """只撤销同场原轮次的评价，原答和后续解释仍作为独立事实保留。"""
    return {
        (row.data["session_id"], review["turn_id"])
        for row in records
        if row.kind == "counterfactual_turn" and row.data.get("session_id")
        and (review := row.data.get("previous_assessment_review"))
        and review.get("change") == "retract"
        and review.get("turn_id") == row.data.get("parent_turn_id") and review.get("turn_id")
        and review.get("receipt_id") == row.data.get("return_receipt_id") and review.get("receipt_id")
    } | {
        (row.data["session_id"], row.data["continues"])
        for row in records if row.kind == "counterfactual_turn" and row.data.get("continues")
    }


def answer_positions(turns):
    """保留原始事件，给尚有效的回答按场编号。澄清、反问、更正前原答不占题号。

    停用和撤回的不算有效作答，不在返回里；那一轮确实发生过，后面几轮的编号不往前挪。"""
    replaced = {
        (t.get("session_id"), t["correction_of"]) for t in turns
        if t.get("correction_of") and not t.get("retracted")
    }
    by_session = {}
    positions = {}
    for t in turns:
        sid, key = t.get("session_id"), t.get("turn_id")
        if not key or key in positions or (sid, key) in replaced:
            continue
        if t.get("control") or t.get("retracted") or t.get("stage_id") == "questions":
            continue
        if t.get("next_action") in {"wait", "control"} or (t.get("decision") or {}).get("intent") in {
            "rephrase", "clarify_question", "ask_employer", "no_questions", "withdraw", "thinking",
        }:
            continue
        if not (t.get("answer") or "").strip() and not t.get("withdrawn"):
            continue
        by_session[sid] = by_session.get(sid, 0) + 1
        if not t.get("muted"):
            positions[key] = by_session[sid]
    return positions


def interview_timelines(records):
    runs = interview_runs.project(records)
    sessions = {}
    opened = set()
    declined = set()
    retracted = retracted_turn_ids(records)
    merged = merged_turn_ids(records)
    completed = {r.request_id for r in records if r.kind == "attempt" and r.data.get("challenge_receipt")}
    completed.update("challenge:" + r.data["challenge_id"] for r in records
                     if r.kind == "attempt" and r.data.get("challenge_receipt") and r.data.get("challenge_id"))
    active = {}
    stages = {}
    for row in records:
        data = row.data
        receipt = runs.get(row.id) if row.kind == "attempt" else None
        session_id = (receipt or data).get("session_id")
        if not session_id:
            continue
        recorded_at = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
        timestamp = recorded_at.isoformat()
        event = None
        if row.kind == "interview_plan":
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session["plan"] = data
        elif row.kind == "event" and data.get("action") == "studio_interview":
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session["status"] = data["status"]
            if "stage_history" in data:
                session["stage_history"] = data["stage_history"]
            if data.get("exercise_choices"):
                session["exercise_choices"] = data["exercise_choices"]
            if "started_at" not in session and data["status"] == "running" and data.get("elapsed_seconds") == 0:
                session["started_at"] = data.get("running_since") or timestamp
            if data["status"] == "finished":
                session["finished_at"] = timestamp
            challenge = data.get("challenge")
            previous = active.get(session_id)
            if challenge and challenge["id"] not in opened:
                opened.add(challenge["id"])
                event = dict(stage="practice_opened", title="进入实战", turn_id=challenge["turn_id"],
                             origin=challenge.get("origin"), goal=challenge.get("goal"),
                             mode=challenge.get("mode"),
                             challenge_id=challenge["id"], lab_id=challenge["lab_id"], lab_title=challenge.get("lab_title"))
            elif (decline := data.get("declined_turn_id")) and decline not in declined:
                declined.add(decline)
                event = dict(stage="practice_declined", title="本轮选择口头讨论", turn_id=decline)
            elif previous and not challenge and f"challenge:{previous['id']}" not in completed:
                event = dict(stage="practice_left", title="离开实战，未提交", turn_id=previous["turn_id"],
                             challenge_id=previous["id"])
            active[session_id] = challenge
        elif row.kind == "observation":
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session.setdefault("observations", []).append({**data["result"], "recorded_at": timestamp})
        elif row.kind == "coding_help":
            event = dict(stage="coding_help", title="向编码助手请求协作", turn_id=data["turn_id"],
                         question=data["prompt"], answer=data["explanation"], hinted=True,
                         challenge_id=data["challenge_id"], model=data.get("model"))
        elif receipt and receipt.get("verification") == "unverified":
            event = dict(stage="practice_returned", title="实战回场，暂不能验证", turn_id=data.get("challenge_turn_id"),
                         receipt_id=row.id, question=receipt["question"], execution="unverified",
                         result_summary="本次执行缺少可核对的同版本回执", verification="unverified")
        elif receipt:
            tests = data.get("tests", [])
            if data.get("execution") != "completed":
                summary = "执行未完成，无完整测试成绩"
            elif data.get("source_channel")=="workbench" and data.get("total_count") is not None:
                summary = f"通过{data['passed_count']}/{data['total_count']}项测试"
            else:
                summary = f"通过{sum(bool(t['passed']) for t in tests)}/{len(tests)}项测试" if tests else "本次没有测试成绩"
            event = dict(stage="practice_returned", title="实战提交，回到原场", turn_id=data["challenge_turn_id"],
                         receipt_id=row.id, question=receipt.get("question"), snapshot=receipt.get("run_snapshot"),
                         observations=receipt.get("observations", []), hinted=receipt.get("hinted"),
                         source_sha256=data.get("source_sha256"), source_excerpt=receipt.get("source_excerpt"),
                         execution=data.get("execution"), trial_count=receipt.get("trial_count"),
                         mode=receipt.get("mode"), assistance=receipt.get("assistance", []),
                         practice_seconds=receipt.get("practice_seconds"),
                         lab_title=data.get("title"), result_summary=summary)
            if receipt.get("verification") == "verified":
                event.update(verification="verified", help_kind=receipt["help_kind"],
                             task_version=receipt["task_version"], case_scope_id=receipt["case_scope_id"],
                             run_id=receipt["run_id"])
                event.update(passed_count=receipt["passed_count"], total_count=receipt["total_count"],
                             verdict=receipt["verdict"])
            if row.request_id and row.request_id.startswith("challenge:"):
                event["challenge_id"] = row.request_id.removeprefix("challenge:")
            elif data.get("challenge_id"):
                event["challenge_id"] = data["challenge_id"]
            if receipt.get("focus_test"):
                event["focus_test"] = receipt["focus_test"]
        elif row.kind == "counterfactual_turn" and row.id not in merged:
            turn = review_view(data)
            if turn.get("stage_id"):
                stages[row.id] = turn["stage_id"]
            review = turn.get("previous_assessment_review") or {}
            receipt_id = turn.get("return_receipt_id") or review.get("receipt_id")
            event = dict(stage="return_followup" if receipt_id else "answer",
                         title="回场追问" if receipt_id else "面试作答", turn_id=row.id,
                         question=turn.get("question"), answer=turn.get("answer"), verdict=turn.get("verdict"),
                         goal=turn.get("challenge_goal"),
                         route_basis=turn.get("route_basis"),
                         evidence_ids=turn.get("evidence_ids", []), next_action=turn.get("next_action"),
                         next_question=turn.get("followup_question"), retained_quote=turn.get("retained_quote"),
                         snapshot=turn.get("assessment_snapshot"), answer_seconds=turn.get("answer_seconds"),
                         model=turn.get("model"), prompt_version=turn.get("prompt_version"),
                         interaction_mode=turn.get("interaction_mode"), followup_generation=turn.get("followup_generation"))
            if turn.get("assisted"):
                event["assisted"] = turn["assisted"]
            if turn.get("control"):
                # 现场按钮不是作答：时间线记操作名与面试官的回应。
                event.update(stage="control", title=turn.get("control_label") or "现场操作")
            if turn.get("deferred_verdict"):
                event.update(title="等待补充（未评分）", deferred_verdict=turn["deferred_verdict"])
            if turn.get("stage_id"):
                event.update(stage_title=turn["stage_title"], host=turn["host"], reason=turn.get("reason"), decision=turn.get("decision"),
                             summary=turn.get("summary"), gaps=turn.get("gaps", []), board=turn.get("board"),
                             correction_of=turn.get("correction_of"), oral_only=turn.get("oral_only", False))
            if turn.get("suggestion"):
                event["suggestion"]=turn["suggestion"]
            if (session_id, row.id) in retracted:
                event.update(retracted=True, withdrawn_summary=turn.get("summary"))
            if turn.get("new_input_check"):
                event["new_input_check"] = turn["new_input_check"]
            if turn.get("rule_offer"):
                event["rule_offer"] = turn["rule_offer"]
            if turn.get("case_decision"):
                event["case_decision"] = turn["case_decision"]
            if turn.get("evidence_decision"):
                event["evidence_decision"] = turn["evidence_decision"]
            if turn.get("rule_response"):
                event.update(rule_response=turn["rule_response"], previous_turn_id=turn["parent_turn_id"])
            if turn.get("static_review"):
                event["static_review"] = turn["static_review"]
                event["static_summary"] = turn["summary"]
            if receipt_id:
                event.update(receipt_id=receipt_id, previous_turn_id=turn.get("parent_turn_id") or review.get("turn_id"),
                             receipt_review=turn.get("receipt_review"), workflow_previous_change=turn.get("workflow_previous_change"),
                             previous_change=review.get("change"), reason=review.get("reason"))
            if data.get("voice_playbacks"):
                event["voice_playbacks"] = data["voice_playbacks"]
        if event:
            if stage_id := stages.get(event.get("turn_id")):
                event["stage_id"] = stage_id
            event.update(event_id=row.id, recorded_at=timestamp)
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session["events"].append(event)
    for session in sessions.values():
        # 同场双向索引让历史与当前口径一致，保留原文供本人核对。
        by_turn = {item["turn_id"]: item for item in session["events"] if item.get("turn_id") and item["stage"] in {"answer", "return_followup"}}
        for item in by_turn.values():
            previous = by_turn.get(item.get("correction_of"))
            if previous and not item.get("retracted"):
                previous["corrected_by"] = item["turn_id"]
    return list(sessions.values())
