"""以独立版的面试与提交记录组装复盘。"""

from collections import defaultdict
from urllib.parse import quote

from proofpilot.domain import coach, identifiability, portfolio
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.counterfactual.feedback import review_view
from proofpilot.domain.evidence import repository_identity
from proofpilot.domain.reporting import questions
from proofpilot.domain.reporting.practice import plain_name


def practice_prompt(turn: dict) -> str:
    """围绕原题改变一个条件，让用户说明如何验证。"""
    # 从提示里派生出来的小问题不单独练，重答的是最初那道原题。题面不带面试官的接话。
    question = turn["review"]["question"] if turn.get("review") else questions.bare_question((turn.get("origin") or {}).get("text") or turn["question"])
    if (turn.get("decision") or {}).get("need") == "discussion":
        return question
    guidance = review_view(turn).get("next_step")
    if not guidance:
        guidance = "改变一个原题条件或故障时机。说明你预期的结果、理由，以及能验证该判断的最小实验。"
    return f"原题：{question}\n{guidance}"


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


def growth_attempts(records) -> dict[str, dict]:
    """按记录时间顺序选取有效观测。旧回执缺少范围时各自独立，不猜测历史用例。"""
    selected = {}
    latest = {}
    assisted = set()
    for row in records:
        if row.kind != "attempt":
            continue
        data = row.data
        if (
            data.get("source_channel") != "workbench"
            or data.get("entry_source") != "home"
            or data.get("independent_retest")
        ):
            selected[row.id] = data
            continue

        challenge = data.get("challenge_id")
        group = (row.mission_id, challenge)
        if challenge and any(data.get(field) for field in (
            "ai_assisted", "hinted", "hint_level", "provided_advice", "provided_proposals", "applied_proposals"
        )):
            assisted.add(group)
        if (
            data.get("execution") != "completed"
            or data.get("custom")
            or data.get("status", "submitted") != "submitted"
        ):
            continue

        version = data.get("task_version")
        scope = data.get("case_scope_id")
        if challenge and version and scope:
            key = (*group, data.get("task_id"), version, scope)
            selected.pop(latest.get(key), None)
            latest[key] = row.id
        selected[row.id] = {**data, "hinted": True} if group in assisted else data
    return selected


def practice_status(attempt: dict, task: dict, seen_retests: set[str]) -> tuple[bool, bool, bool]:
    """统一报告与能力账本对复测、提示和首次提交的识别。"""
    task_id = str(attempt.get("task_id") or "")
    retest = bool(attempt.get("independent_retest") or task.get("independent_retest"))
    helped = bool(attempt.get("hinted") or attempt.get("hint_level") or attempt.get("assisted")
                  or attempt.get("provided_advice") or attempt.get("provided_proposals") or attempt.get("ai_assisted")
                  or attempt.get("family_hint_exposed"))
    repeated = retest and (task_id in seen_retests or bool(attempt.get("seen_elsewhere")))
    if retest:
        seen_retests.add(task_id)
    return retest, helped, repeated


def was_assisted(attempt) -> bool:
    return any(attempt.get(field) for field in (
        "hinted", "hint_level", "assisted", "ai_assisted", "provided_advice", "provided_proposals", "family_hint_exposed"))


def assisted_families(records, labs):
    """同族提示与已提供的协助都会影响下一道题的独立资格。"""
    families = set()
    for row in records:
        value = row.data
        if row.kind != "hint" and not (row.kind == "attempt" and was_assisted(value)):
            continue
        task = labs.get(value.get("task_id")) or TASKS.get(value.get("task_id")) or {}
        if family := value.get("family_id") or task.get("family_id"):
            families.add(family)
    return families


def rehearsal_answers(records, turns: list[dict]) -> dict[str, list[dict]]:
    """“用这题加练”的首答也算对原题的一次重答，原场次里能看到，对比方式和当场重答一样。"""
    found = defaultdict(list)
    plans = [r.data for r in records if r.kind == "interview_plan"]
    for plan in plans:
        anchor = (plan.get("material") or {}).get("rehearsal")
        if not anchor:
            continue
        rows = [t for t in turns if t.get("session_id") == plan.get("session_id")]
        # 首问仍在场上时的插话不换题：要纸笔、请对方换个说法之后，答的还是这一题。
        attempt = next((t for t in rows if t.get("next_action") not in {"wait", "control"}), None)
        if not attempt:
            continue
        for later in rows:
            if later.get("correction_of") == attempt["turn_id"]:
                attempt = later
        if attempt.get("answer_position") and not attempt.get("muted"):
            found[anchor["turn_id"]].append({
                "id": attempt["turn_id"], "review_turn_id": anchor["turn_id"],
                "question": anchor["question"], "answer": attempt["answer"],
            })
    return found


def project_review(records, turns: list[dict], labs: dict, *, exposed_elsewhere=()) -> dict:
    """从原始记录恢复证据、定向练习及实际实战结果。"""
    scans = {row.id: row.data for row in records if row.kind == "studio_scan"}
    answers = defaultdict(list)
    linked_attempts = defaultdict(list)
    other_attempts = []
    seen_retests = set()

    growth = growth_attempts(records)
    for row in records:
        if row.kind == "review_practice":
            answers[row.data["review_turn_id"]].append({**row.data, "id": row.id})
        elif row.kind == "attempt":
            attempt = growth.get(row.id, row.data)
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
                item["counts_for_growth"] = row.id in growth
            origin = attempt.get("review_turn_id") or attempt.get("challenge_turn_id")
            if attempt.get("entry_source") == "report":
                origin = attempt.get("source_turn_id")
            if origin:
                linked_attempts[origin].append(item)
            else:
                other_attempts.append(item)

    # 选题时排除已暴露题。跨投递后来发生的曝光不能反向污染以往首次结果。
    unavailable = seen_retests | set(exposed_elsewhere)
    aided = assisted_families(records, labs)
    unavailable.update(key for key, spec in labs.items() if spec.get("independent_retest") and spec.get("family_id") in aided)
    unavailable.update(r.data.get("task_id") for r in records if r.kind == "hint"
                       or (r.kind == "event" and r.data.get("action") == "issue_challenge"))
    eligible = coach.eligible_turns(records)
    for origin, rows in rehearsal_answers(records, turns).items():
        answers[origin].extend(rows)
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
                    {"id": task_id, "title": plain_name(task_id, lab["title"])}
                    for task_id, lab in labs.items()
                    if turn_id in eligible and not turn.get("muted") and elective_retest(turn, lab) and task_id not in unavailable
                ],
                "lab_choices": [
                    {"id": task_id, "title": plain_name(task_id, lab["title"]), "independent": bool(lab.get("independent_retest"))}
                    for task_id, lab in labs.items()
                    if not turn.get("muted") and related_lab(turn, lab) and (not lab.get("independent_retest") or task_id not in unavailable)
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


def learning_actions(records, turns, review, readings, bora, labs, exposed_elsewhere):
    """从最终可见答和已有资格投影选一项练习。仅返回动作，不产生发题或成绩。"""
    answers = coach.eligible_turns(records)
    linked = {r["turn_id"]: r for r in review["turns"]}
    facts = [{"kind": r.kind, "data": r.data, "id": r.id} for r in records if r.kind in {"hint", "attempt", "event"}]
    observations = portfolio.attempt_observations(facts)
    families = portfolio.group_family_observations(observations)
    by_family = defaultdict(list)
    for item in observations:
        by_family[item["family_id"]].append(item)
    seen = set(exposed_elsewhere)
    hinted = set()
    for row in facts:
        d = row["data"]
        key = d.get("task_id")
        family = d.get("family_id") or (labs.get(key) or TASKS.get(key) or {}).get("family_id")
        if row["kind"] == "event" and d.get("action") != "issue_challenge":
            continue
        seen.add(key)
        if row["kind"] == "hint" or row["kind"] == "attempt" and (
            "hint_level" not in d or practice_status(d, labs.get(key, {}), set())[1]
        ):
            hinted.add(family)
    settled = {entry["family_id"] for entry in families if entry["verdict"]["status"] != "undetermined"}
    choices = {}
    for sid, reading in readings.items():
        if reading["unfinished"]:
            continue
        relevant = [t for t in turns if t.get("session_id") == sid and t["turn_id"] in answers and t.get("answer_position") and not t.get("muted")]
        if not relevant:
            continue
        stopped = {item["project_id"] for item in reading.get("corrections", []) if item.get("ownership") != "confirmed"}
        def allowed(t):
            return (t.get("decision") or {}).get("project_id") not in stopped
        relevant = [t for t in relevant if allowed(t)]
        valid = {t["turn_id"] for t in relevant}
        unresolved = next((g for g in reading.get("goals", []) if g.get("state") == "conflict"
                           and g.get("turn_id") in valid), None)
        if unresolved:
            choices[sid] = {"kind": "inspect", "turn_id": unresolved["turn_id"],
                            "reason": "两条依据还没对上，先回看原话和当时的检查条件。"}
            continue
        amendments = {card["amendment"]["turn_id"] for card in reading.get("cards", ()) if card.get("amendment")}
        priority = {card.get("turn_id") for card in reading.get("cards", ())}
        def corrected(t):
            return bool(t.get("correction_of") or t["turn_id"] in amendments or
                        (t.get("decision") or {}).get("interaction") == "amend_answer")
        relevant.sort(key=lambda t: (not corrected(t), t["turn_id"] not in priority))
        fallback = None
        for t in relevant:
            key = t["turn_id"]
            skill = t.get("skill_domain")
            if (bora.get("skill_tracks", {}).get(skill) or {}).get("status") == "certified":
                continue
            source = linked.get(key)
            if not source:
                continue
            helped = any(a.get("review_phase") == "guided" or a.get("provided_advice") or a.get("provided_proposals")
                         for a in source["attempts"])
            prefix = f"第{t['answer_position']}问" + ("已更正。" if corrected(t) else "的练习建议。")
            if helped:
                prefix += "已有练习使用过帮助。"
            if not fallback:
                fallback = {"kind": "inspect", "turn_id": key,
                            "reason": (prefix if corrected(t) or helped else "") + (f"先回看第{t['answer_position']}问的判断依据，当前没有合适的未见题。"
                                               if skill else f"对照第{t['answer_position']}问，找出支撑你判断的原话。")}
            for candidate in source["lab_choices"]:
                task_id = candidate["id"]
                spec = labs.get(task_id, {})
                family = spec.get("family_id")
                if (not family or not candidate["independent"] or family in settled
                        or not skill or spec.get("skill_id") != skill or spec.get("kind") != "python"):
                    continue
                if any(a.get("family_id") == family for a in source["attempts"]):
                    continue
                probe = identifiability.next_probe([{"task_id": task_id, "seen": task_id in seen,
                                                       "hint_exposed": family in hinted}],
                                                   portfolio.observation_judgments(by_family[family]))
                if probe:
                    choices[sid] = {"kind": "independent", "turn_id": key, "task_id": task_id,
                                    "reason": prefix + "用一道未见过的同方向练习，检查能否独立完成。"}
                    break
            if sid in choices:
                break
        if sid not in choices and relevant:
            choices[sid] = fallback or {"kind": "stop", "reason": "这组目标已有独立记录，今天可以到这里。"}
    return choices
