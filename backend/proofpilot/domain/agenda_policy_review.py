"""本地复盘决策轨迹。按独立场次提出策略候选，不读私记，不修改当前策略。"""
from __future__ import annotations

from collections import Counter
from typing import Any

from proofpilot.domain.interview_timeline import answer_positions

SPLITS = ("development", "holdout")
COUNTERS = (
    "answers", "scope_requests", "replay_loops", "deep_chains", "repeated_questions",
    "unsupported_references", "cross_project_errors", "invalid_credits",
)
# 只列有可核查反例的候选。主动澄清本身不是缺陷。
CANDIDATES = {
    "replay_loops": ("检查澄清与重听分流", "保留本人明确要求的重复播放，检查同题的连续自动重播。"),
    "deep_chains": ("限制同一缺口的连续追问", "保留双引用矛盾核对，确认有新条件才继续深挖。"),
    "repeated_questions": ("重新审查目标选择", "核查题面是否只是换了语气词，同时保留有区分力的反例。"),
    "unsupported_references": ("收紧题面依据", "检查未展示的符号和引用范围，保留有明确出处的技术问题。"),
}


def _counts(turns):
    counts = Counter()
    by_id = {}
    for row in turns:
        if not isinstance(row, dict) or not row.get("turn_id"):
            raise ValueError("每条记录需要有效的事件ID")
        if row["turn_id"] in by_id and row != by_id[row["turn_id"]]:
            raise ValueError("同一事件ID出现不同内容")
        by_id[row["turn_id"]] = row
    excluded = {row.get("correction_of") for row in by_id.values() if not row.get("retracted")}
    counts["answers"] = len(answer_positions(by_id.values()))
    previous = None
    for key, row in by_id.items():
        if key in excluded or row.get("retracted"):
            continue
        decision = row.get("decision") or {}
        intent = decision.get("intent")
        reason = decision.get("wording_reason")
        if intent == "clarify_scope":
            counts["scope_requests"] += 1
        if reason == "interrupted_question" or intent == "repeat":
            # 只把相邻且有相同题目标识的记录列为需复核，不推断本人动机。
            current = row.get("question_id") or row.get("question")
            if current and previous == current:
                counts["replay_loops"] += 1
            previous = current
        else:
            previous = None
        if decision.get("depth", 0) >= 3 and decision.get("asked_target") and (
            decision["asked_target"] == decision.get("next_target")
        ):
            counts["deep_chains"] += 1
        if reason == "repeated_question":
            counts["repeated_questions"] += 1
        if reason == "unverified_reference":
            counts["unsupported_references"] += 1
        # 独立复核标记只能来自输入的人工/合同核验结果，不能由模型给自己认证。
        for field in ("cross_project_errors", "invalid_credits"):
            if (row.get("review_flags") or {}).get(field) is True:
                counts[field] += 1
    return counts


def summarize(sessions: list[dict[str, Any]]) -> dict:
    """不输出标识符、正文或路径。留出组只评估，不参与提出候选。"""
    seen = set()
    projects = {s: set() for s in SPLITS}
    totals = {s: Counter() for s in SPLITS}
    hits = Counter()
    for entry in sessions:
        split = entry.get("split")
        sid = entry.get("session_id")
        project = entry.get("project_key")
        if split not in totals or not sid or not project or not isinstance(entry.get("turns"), list):
            raise ValueError("缺少分组、场次、项目或有序事件")
        if sid in seen:
            raise ValueError("场次重复，无法独立计数")
        seen.add(sid)
        projects[split].add(project)
        if any(t.get("session_id", sid) != sid for t in entry["turns"]):
            raise ValueError("事件属于另一场次")
        counts = _counts(entry["turns"])
        totals[split].update(counts)
        totals[split]["sessions"] += 1
        if split == "development":
            hits.update(k for k in CANDIDATES if counts[k])
    if projects["development"] & projects["holdout"]:
        raise ValueError("同一项目不能同时用于开发和留出验证")
    report = {
        split: {"projects": len(projects[split]), "sessions": totals[split]["sessions"],
                **{k: totals[split][k] for k in COUNTERS}}
        for split in SPLITS
    }
    report["proposals"] = [
        {"metric": name, "affected_sessions": hits[name], "title": title, "review": review,
         "status": "needs_review"}
        for name, (title, review) in CANDIDATES.items() if hits[name] >= 2
    ]
    return report


def compare(baseline, candidate):
    """配对比较仅供人工审阅，输入签名由外部固定回放器生成。"""
    before, after = summarize(baseline), summarize(candidate)
    def pairs(rows):
        return {(r["project_key"], r.get("case_id"), r.get("input_digest")) for r in rows
                if r["split"] == "holdout" and r.get("case_id") and r.get("input_digest")}
    keys = pairs(baseline)
    if (not keys or keys != pairs(candidate) or len(keys) != before["holdout"]["sessions"]
            or len(keys) != after["holdout"]["sessions"]):
        raise ValueError("留出回放需要相同的项目、案例和输入摘要，每个案例一对")
    delta = {k: after["holdout"][k] - before["holdout"][k] for k in COUNTERS}
    blocking = any(after["holdout"][key] for key in ("cross_project_errors", "invalid_credits"))
    return {"baseline": before, "candidate_holdout": after["holdout"], "holdout_delta": delta,
            "paired_cases": len(keys), "status": "blocked" if blocking else "needs_review",
            "notice": "对照表只供复核。检查未标注风险、用例覆盖及有价值的深入追问后，再由负责人决定。"}
