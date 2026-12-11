"""Project committed B/C records into a session timeline for review and analysis."""

from datetime import UTC

from proofpilot.domain.counterfactual.feedback import review_view


def interview_timelines(records):
    sessions = {}
    opened = set()
    completed = {r.request_id for r in records if r.kind == "attempt" and r.data.get("challenge_receipt")}
    active = {}
    for row in records:
        data = row.data
        receipt = data.get("challenge_receipt") if row.kind == "attempt" else None
        session_id = (receipt or data).get("session_id")
        if not session_id:
            continue
        recorded_at = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
        timestamp = recorded_at.isoformat()
        event = None
        if row.kind == "event" and data.get("action") == "studio_interview":
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session["status"] = data["status"]
            if "started_at" not in session and data["status"] == "running" and data.get("elapsed_seconds") == 0:
                session["started_at"] = data.get("running_since") or timestamp
            if data["status"] == "finished":
                session["finished_at"] = timestamp
            challenge = data.get("challenge")
            previous = active.get(session_id)
            if challenge and challenge["id"] not in opened:
                opened.add(challenge["id"])
                event = dict(stage="practice_opened", title="进入实战", turn_id=challenge["turn_id"],
                             challenge_id=challenge["id"], lab_id=challenge["lab_id"], lab_title=challenge.get("lab_title"))
            elif previous and not challenge and f"challenge:{previous['id']}" not in completed:
                event = dict(stage="practice_left", title="离开实战，未提交", turn_id=previous["turn_id"],
                             challenge_id=previous["id"])
            active[session_id] = challenge
        elif receipt:
            tests = data.get("tests", [])
            summary = f"通过{sum(bool(t['passed']) for t in tests)}/{len(tests)}项测试" if tests else "本次没有测试成绩"
            event = dict(stage="practice_returned", title="实战提交，回到原场", turn_id=data["challenge_turn_id"],
                         receipt_id=row.id, question=receipt.get("question"), snapshot=receipt.get("run_snapshot"),
                         observations=receipt.get("observations", []), hinted=receipt.get("hinted"),
                         lab_title=data.get("title"), result_summary=summary)
            if row.request_id and row.request_id.startswith("challenge:"):
                event["challenge_id"] = row.request_id.removeprefix("challenge:")
        elif row.kind == "counterfactual_turn":
            turn = review_view(data)
            review = turn.get("previous_assessment_review") or {}
            receipt_id = turn.get("return_receipt_id") or review.get("receipt_id")
            event = dict(stage="return_followup" if receipt_id else "answer",
                         title="回场追问" if receipt_id else "面试作答", turn_id=row.id,
                         question=turn.get("question"), answer=turn.get("answer"), verdict=turn.get("verdict"),
                         evidence_ids=turn.get("evidence_ids", []), next_action=turn.get("next_action"),
                         next_question=turn.get("followup_question"), retained_quote=turn.get("retained_quote"),
                         snapshot=turn.get("assessment_snapshot"), answer_seconds=turn.get("answer_seconds"),
                         model=turn.get("model"), prompt_version=turn.get("prompt_version"),
                         interaction_mode=turn.get("interaction_mode"), followup_generation=turn.get("followup_generation"))
            if receipt_id:
                event.update(receipt_id=receipt_id, previous_turn_id=turn.get("parent_turn_id") or review.get("turn_id"),
                             previous_change=review.get("change"), reason=review.get("reason"))
            if data.get("voice_playbacks"):
                event["voice_playbacks"] = data["voice_playbacks"]
        if event:
            event.update(event_id=row.id, recorded_at=timestamp)
            session = sessions.setdefault(session_id, {"session_id": session_id, "events": []})
            session["events"].append(event)
    return list(sessions.values())
