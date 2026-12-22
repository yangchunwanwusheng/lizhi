"""Freeze a research baseline at interview close. It never feeds coaching or certification."""

import hashlib
import json
from collections import defaultdict

from proofpilot.domain.source_practice import comparison_input


def freeze(session_id: str, records, labs: dict, previously_seen: set[str]) -> list[dict]:
    """Select a specific not-yet-submitted retest per skill using only pre-close records."""
    used = set(previously_seen)
    answers = {}
    evidence = defaultdict(list)
    scopes = set()
    for row in records:
        data = row.data
        known_task = data.get("task_id") in used
        if row.kind in {"attempt", "hint"} or (row.kind == "event" and data.get("action") == "issue_challenge"):
            used.add(data.get("task_id"))
        if row.kind == "counterfactual_turn" and data.get("session_id") == session_id:
            answers[row.id] = data
        if row.kind != "attempt":
            continue
        receipt = data.get("challenge_receipt") or {}
        if receipt.get("session_id") != session_id or receipt.get("attempt_id") != row.id:
            continue
        turn_id = data["challenge_turn_id"]
        prior = answers.get(turn_id)
        skill = data.get("skill_id")
        scope = receipt.get("run_snapshot")
        # One independent prediction per frozen suite. A correct prediction of a failing
        # suite is positive evidence about prediction, not a successful coding attempt.
        if (
            known_task
            or not prior
            or not scope
            or prior.get("assessment_snapshot") != scope
            or scope in scopes
            or prior.get("skill_domain") != skill
            or data.get("split") != "train"
            or data.get("family_id") == "project-example"
            or data.get("execution") != "completed"
            or data.get("hinted")
            or receipt.get("hinted")
            or receipt.get("trial_count") != 0
        ):
            continue
        comparison = comparison_input(prior, receipt)
        if "unknown" in (comparison["predicted"], comparison["observed"]):
            continue
        scopes.add(scope)
        evidence[skill].append(
            {
                "turn_id": turn_id,
                "receipt_id": row.id,
                "scope": scope,
                "matched": comparison["predicted"] == comparison["observed"],
            }
        )

    plans = []
    for skill, facts in evidence.items():
        for lab_id, lab in labs.items():
            if (
                lab_id in used
                or lab.get("skill_id") != skill
                or lab.get("split") != "retest"
                or not lab.get("independent_retest")
                or lab.get("kind") != "python"
            ):
                continue
            # Predeclared neutral Beta(2,2) baseline. Never treat this as calibrated ability.
            observations = facts[:4]
            plan = {
                "policy": "receipt-beta22-v1",
                "session_id": session_id,
                "skill_id": skill,
                "lab_id": lab_id,
                "title": lab["title"],
                "task_digest": task_digest(lab_id, lab),
                "evidence": observations,
                "probability": (2 + sum(item["matched"] for item in observations)) / (4 + len(observations)),
            }
            plans.append({**plan, "digest": _digest(plan)})
            break
    return plans


def task_digest(lab_id: str, task: dict) -> str:
    """Bind both the task shown to the candidate and the grading conditions."""
    return _digest(
        [
            lab_id,
            task["function"],
            task["grade_version"],
            task["tests"],
            task["prompt"],
            task.get("starter"),
            task.get("skill_id"),
            task["family_id"],
        ]
    )


def _digest(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def review(records, labs: dict) -> list[dict]:
    """Read the original commitment; never rescore a later success in place of the first attempt."""
    active = {}
    results = []
    for row in records:
        data = row.data
        if row.kind == "event" and data.get("action") == "studio_interview":
            for _, result in active.values():
                result["status"] = "expired"
            active.clear()
            if data.get("status") != "finished":
                continue
            for plan in data.get("transfer_forecasts", []):
                result = {
                    "session_id": data["session_id"],
                    "event_id": row.id,
                    "lab_id": plan["lab_id"],
                    "title": plan["title"],
                    "policy": plan["policy"],
                    "digest": plan["digest"],
                    "n": len(plan["evidence"]),
                    "status": "pending",
                }
                results.append(result)
                if (
                    plan["session_id"] != data["session_id"]
                    or _digest({k: v for k, v in plan.items() if k != "digest"}) != plan["digest"]
                ):
                    result["status"] = "invalid"
                    continue
                active[plan["skill_id"]] = (plan, result)
            continue
        if row.kind not in {"attempt", "hint", "event"}:
            continue
        if row.kind == "event" and data.get("action") != "issue_challenge":
            continue
        lab = labs.get(data.get("task_id"), {})
        skill = data.get("skill_id") or lab.get("skill_id")
        if skill not in active:
            continue
        plan, result = active.pop(skill)
        result["outcome_id"] = row.id
        if data.get("task_id") != plan["lab_id"]:
            result["status"] = "intervened"
        elif row.kind != "attempt" or data.get("hinted") or data.get("hint_level") or data.get("family_hint_exposed") or data.get("seen_elsewhere"):
            result["status"] = "exposed"
        elif data.get("forecast_event") != result["event_id"]:
            result["status"] = "unlinked"
        elif data.get("task_digest") != plan["task_digest"] or not data.get("independent_retest"):
            result["status"] = "changed"
        elif data.get("execution") != "completed" or type(data.get("passed")) is not bool:
            result["status"] = "incomplete"
        else:
            probability = plan["probability"]
            result.update(
                status="observed",
                probability=probability,
                passed=data["passed"],
                brier=round((probability - int(data["passed"])) ** 2, 8),
                evidence=plan["evidence"],
            )
    for plan, result in active.values():
        lab = labs.get(plan["lab_id"])
        if not lab or task_digest(plan["lab_id"], lab) != plan["task_digest"]:
            result["status"] = "changed"
    return results
