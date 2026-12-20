"""以独立版的面试与提交记录组装复盘。"""

from collections import defaultdict
from urllib.parse import quote

from proofpilot.domain import coach
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.counterfactual.feedback import review_view
from proofpilot.domain.evidence import repository_identity


def practice_prompt(turn: dict) -> str:
    """围绕原题改变一个条件，让用户说明如何验证。"""
    if (turn.get("decision") or {}).get("need") == "discussion":
        return turn["question"]
    guidance = review_view(turn).get("next_step")
    if not guidance:
        guidance = "改变一个原题条件或故障时机。说明你预期的结果、理由，以及能验证该判断的最小实验。"
    return f"原题：{turn['question']}\n{guidance}"


def related_lab(turn: dict, lab: dict) -> bool:
    """按已有技能域匹配题目，使用题库原有的练习与复测分组。"""
    return bool(turn.get("skill_domain") and turn["skill_domain"] == lab.get("skill_id"))


def elective_retest(turn: dict, lab: dict) -> bool:
    """无绑定题域的口述只能由用户自选独立编程题，不把选择记成原题技能。"""
    return (
        not turn.get("skill_domain")
        and turn.get("stage_id") in {"resume", "design", "knowledge", "industry"}
        and lab.get("kind") == "python"
        and bool(lab.get("independent_retest"))
    )


def practice_status(attempt: dict, task: dict, seen_retests: set[str]) -> tuple[bool, bool, bool]:
    """统一报告与能力账本对复测、提示和首次提交的识别。"""
    task_id = str(attempt.get("task_id") or "")
    retest = bool(attempt.get("independent_retest") or task.get("independent_retest"))
    helped = bool(attempt.get("hinted") or attempt.get("hint_level") or attempt.get("assisted"))
    repeated = retest and (task_id in seen_retests or bool(attempt.get("seen_elsewhere")))
    if retest:
        seen_retests.add(task_id)
    return retest, helped, repeated


def project_review(records, turns: list[dict], labs: dict) -> dict:
    """从原始记录恢复证据、定向练习及实际实战结果。"""
    scans = {row.id: row.data for row in records if row.kind == "studio_scan"}
    answers = defaultdict(list)
    linked_attempts = defaultdict(list)
    other_attempts = []
    seen_retests = set()

    for row in records:
        if row.kind == "review_practice":
            answers[row.data["review_turn_id"]].append({**row.data, "id": row.id})
        elif row.kind == "attempt":
            attempt = row.data
            task_id = str(attempt.get("task_id") or "")
            task = labs.get(task_id) or TASKS.get(task_id) or {}
            is_retest, helped, repeated = practice_status(attempt, task, seen_retests)
            if is_retest:
                independent = not helped and not repeated and attempt.get("execution") == "completed"
                phase = "independent" if independent else "retest_practice"
            else:
                phase = "guided" if helped else "practice"
            item = {**attempt, "id": row.id, "review_phase": phase}
            if attempt.get("source_channel") == "workbench":
                item["submitted_source"] = attempt.get("source")
            origin = attempt.get("review_turn_id") or attempt.get("challenge_turn_id")
            if attempt.get("entry_source") == "report":
                origin = attempt.get("source_turn_id")
            if origin:
                linked_attempts[origin].append(item)
            else:
                other_attempts.append(item)

    eligible = coach.eligible_turns(records)
    items = []
    for turn in turns:
        turn_id = turn["turn_id"]
        scan = scans.get(turn.get("scan_id"), {})
        probes = scan.get("counterfactual_probes", [])
        index = turn.get("probe_index")
        probe = probes[index] if isinstance(index, int) and 0 <= index < len(probes) else {}
        if probe.get("probe_id") != turn.get("probe_id"):
            probe = {}
        items.append(
            {
                "turn_id": turn_id,
                "source_diff": probe.get("unified_diff"),
                "sources": question_sources(scan, probe),
                "practice_prompt": practice_prompt(turn),
                "answers": answers[turn_id],
                "attempts": linked_attempts[turn_id],
                "elective_retests": [
                    {"id": task_id, "title": lab["title"]}
                    for task_id, lab in labs.items()
                    if turn_id in eligible and answers[turn_id] and elective_retest(turn, lab) and task_id not in seen_retests
                ],
                "lab_choices": [
                    {"id": task_id, "title": lab["title"], "independent": bool(lab.get("independent_retest"))}
                    for task_id, lab in labs.items()
                    if related_lab(turn, lab) and task_id not in seen_retests
                ],
            }
        )
    return {"turns": items, "other_attempts": other_attempts}


def question_sources(scan: dict, probe: dict) -> list[dict]:
    """只展示与原题位置重叠的附档证据，旧行号未核验时保留路径和原摘录。"""
    path = probe.get("path")
    if not path:
        return []
    origin = scan.get("evidence_origin")
    probe_start, probe_end = probe.get("line_start"), probe.get("line_end")
    sources = []
    seen = set()
    for audit in scan.get("audits", []):
        for span in audit.get("evidence") or []:
            if span.get("path") != path or not span.get("excerpt"):
                continue
            start, end = span.get("line_start"), span.get("line_end")
            if all(isinstance(line, int) for line in (start, end, probe_start, probe_end)) and (
                end < probe_start or start > probe_end
            ):
                continue
            key = (audit["claim"], start, end, span["excerpt"])
            if key in seen:
                continue
            seen.add(key)
            source = {"claim": audit["claim"], "path": path, "excerpt": span["excerpt"]}
            if origin in {"file", "repository"}:
                source.update(line_start=start, line_end=end)
            if origin == "repository" and span.get("url"):
                source["url"] = span["url"]
            sources.append(source)
    if not sources and probe.get("before_code"):
        source = {"path": path, "excerpt": probe["before_code"]}
        if origin in {"file", "repository"} and probe_start and probe_end:
            source.update(line_start=probe_start, line_end=probe_end)
            if origin == "repository" and scan.get("repo_url") and scan.get("commit"):
                try:
                    host, owner, name = repository_identity(scan["repo_url"])
                except ValueError:
                    pass
                else:
                    root = f"https://{host}/{owner}/{name}"
                    source["url"] = f"{root}/blob/{scan['commit']}/{quote(path, safe='/')}#L{probe_start}-L{probe_end}"
        sources.append(source)
    return sources
