"""只保留能按项目和上传回执单独追溯的部分。旧版本ID一律作废，禁止旧页面写回。"""
from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from proofpilot.domain.interview_catalog import project_id_for
from proofpilot.domain.interview_timeline import answer_positions
from proofpilot.domain.models import Record


def _narrow(doc, removed, files, surviving_parent):
    if doc.get("example"):
        return None
    projects = []
    copied = doc.get("copied_from")
    for project in doc.get("projects", ()):
        refs = set(project.get("material_ids") or ())
        if not project.get("id"):
            continue
        if copied:
            if not surviving_parent or project.get("source_project") not in surviving_parent[1]:
                continue
        elif not refs or refs & removed or not refs.issubset(files):
            continue
        safe = deepcopy(project)
        # 试扫可包含多个项目当时的合并主张。旧扫描不能自动当成剩余项目的依据。
        safe["repository_scan"] = None
        safe.pop("repository_url", None)
        projects.append(safe)
    if not projects:
        return None
    kept = {ref for project in projects for ref in project.get("material_ids", ())}
    result = dict(doc)
    for key in ("education", "skills", "exclusions", "company_context", "priority", "company", "jd"):
        result[key] = ""
    # 只恢复有独立来源记录的字段。缺少字段级归属的旧记录不自动恢复混合正文。
    result["role"] = "项目面试"
    bindings = {}
    if not copied:
        for field in ("role", "company", "jd", "priority", "company_context", "education", "skills"):
            refs = (doc.get("field_sources") or {}).get(field)
            if refs is not None and set(refs).issubset(files) and not set(refs) & removed:
                result[field] = doc.get(field) or ""
                bindings[field] = refs
                kept.update(refs)
    result.update(projects=projects, material_ids=sorted(kept), scan_id=None, links=[], search_references=[],
                  web_sources={}, field_sources=bindings, sources=list(dict.fromkeys(files[k]["name"] for k in sorted(kept))))
    if copied:
        result["copied_from"] = surviving_parent[0]
        result["sources"] = ["从个人档案复用的项目经历"]
    return result


def _project_key(row):
    decision = row.data.get("decision") or {}
    return (decision.get("project_switch") or {}).get("project_id") or decision.get("project_id")


def _lost_reference(ref, fields, projects, kept):
    """问的是乙项目，也可能引了甲文件里的学历或分工。"""
    kind, _, key = ref["id"].partition(":")
    if kind in {"job", "resume"}:
        return {"context": "company_context"}.get(key, key) not in fields
    if kind in {"project", "limit"}:
        return key not in projects
    if kind in {"live", "past"}:
        return key not in kept
    return kind == "code"


def _retain_session(plan_row, records, version, narrowed, blocked):
    """保留已结束场次中确有本项目自身依据的回答，重新计算有效数量。"""
    plan = plan_row.data
    sid = plan["session_id"]
    group = [r for r in records if r.data.get("session_id") == sid]
    clocks = [r for r in group if r.kind == "event" and r.data.get("action") == "studio_interview"]
    if not clocks or clocks[-1].data.get("status") != "finished":
        return False
    if (plan.get("context_selection") or {}).get("mode") in {"continuation", "branch"} or plan.get("proposal_id"):
        return False
    allowed = {project_id_for(p): p for p in narrowed["projects"]}
    turns = [r for r in group if r.kind == "counterfactual_turn"]
    kept = {}
    for row in turns:
        value = row.data
        project = _project_key(row)
        decision = value.get("decision") or {}
        if (project not in allowed or value.get("scan_id") or value.get("stage_id") == "project"
                or value.get("correction_of") and value["correction_of"] not in kept
                or any(k not in kept for k in decision.get("source_turn_ids", ()))):
            continue
        if any(kept[k] != project for k in decision.get("source_turn_ids", ())):
            continue
        kept[row.id] = project
    if not kept:
        return False
    # 明确关联的回答仍可作为交接、学习记录。其余回答、跨来源的建议和动机推断全部失效。
    removed_turns = {t.id for t in turns} - kept.keys()
    question_keys = {key: uuid4().hex for key in removed_turns}
    cited = {t.id: (t.data.get("decision") or {}).get("case_refs") or [] for t in turns}
    surviving = {key: [ref for ref in refs if not _lost_reference(ref, narrowed["field_sources"], allowed, kept)]
                 for key, refs in cited.items()}
    lost = {key for key, refs in cited.items() if len(surviving[key]) != len(refs)}
    # 同一问在上一轮是追问，在下一轮和重听记录里是题面。旧记录可能没有题号。
    questions = {t.data.get("next_question_id") or t.id for t in turns if t.id in lost}
    lines = {t.data["followup_question"] for t in turns if t.id in lost and t.data.get("followup_question")}
    notice = "原问题引用的材料已撤回"
    previous_project = None
    for row in turns:
        project = kept.get(row.id)
        if row.id not in kept:
            previous_project = None
            blocked.add(row.id)
            continue
        old = row.data
        decision = dict(old.get("decision") or {})
        for key in ("cited_code", "confirmed_source", "context_summary", "comparison", "previous_gap", "case_refs", "recall", "held_back"):
            decision.pop(key, None)
        independent = [ref for ref in surviving[row.id] if ref["id"].startswith(("job:", "resume:", "project:", "limit:"))]
        if independent:
            # 保留独立引用的来历，以后撤回另一份文件时还能找到它。
            decision["case_refs"] = independent
        update = {**old, "decision": decision}
        if row.id in lost:
            decision.pop("basis_quote", None)
            update.pop("lead_in", None)
        if row.id in lost or old.get("followup_question") in lines:
            update.update(followup_question=notice, next_step=notice)
        if old.get("question_id") in removed_turns:
            # 切换项目沿用逻辑题号，旧题号可能正是甲项目的回答ID。切断旧边，不能误删乙的独立原话。
            update["question_id"] = question_keys[old["question_id"]]
            if not old.get("control") and previous_project == project:
                update["question"] = old["question"]
            else:
                update["question"] = notice
        if old.get("question_id") in questions or old.get("question") in lines:
            update["question"] = notice
        if (old.get("origin") or {}).get("text") in lines:
            update.pop("origin")
        if old.get("next_question_id") in removed_turns:
            update["next_question_id"] = question_keys[old["next_question_id"]]
        previous_project = project
        if old.get("move_to") or len(kept) != len(turns):
            update.update(followup_question="", next_step="")
        row.data = update
    for r in group:
        if r.kind in {"session_notes", "session_feedback", "retry_notes", "interview_proposal", "evidence_selection"}:
            blocked.add(r.id)
    stages = []
    for stage in plan["stages"]:
        project = allowed.get(stage.get("project_id"))
        clean = {k: stage[k] for k in ("id", "title", "host", "round", "minutes", "weight") if k in stage}
        clean.update(project_id=stage.get("project_id") if project else None, project_name=project["name"] if project else "",
                     opening=next((r.data.get("question") for r in turns if r.id in kept and r.data.get("stage_id") == stage["id"]),
                                  "该环节的材料已撤回"), reason="保留的项目记录")
        stages.append(clean)
    profile = {**plan["profile"], "role": narrowed["role"], "jd": "", "goal": "", "company": "", "contribution": ""}
    material = {"dossier_id": version, "dossier": deepcopy(narrowed), "origin": "role", "repository": "",
                "commit": "", "claim": "", "previous": None, "scan_id": None, "code_evidence": [], "code_audits": []}
    plan_row.data = {**{k: plan[k] for k in ("live", "session_id", "interaction_policy", "agenda_policy") if k in plan},
                     "material": material, "profile": profile, "stages": stages, "proposal_id": None, "objectives": [],
                     "source_reduced": True}
    positions = answer_positions([{**r.data, "turn_id": r.id} for r in turns if r.id in kept])
    for clock in clocks:
        data = dict(clock.data)
        for key in ("transfer_forecasts", "exercise_choices", "handoff", "challenge", "return_anchor"):
            data.pop(key, None)
        history = []
        for stage in data.get("stage_history", ()):
            count = sum(1 for r in turns if r.id in positions and r.data.get("stage_id") == stage["id"])
            history.append({"id": stage["id"], "seconds": stage.get("seconds", 0), "turns": count,
                            "status": "completed" if count else "skipped"})
        clock.data = {**data, "stage_history": history}
    return True


def retain(db, mission, rows, versions, source_ids, parent=None):
    """同一撤权事务产生收窄后的新版本。旧请求与旧复制回执绝不重用。"""
    files = {r.id: r.data for r in rows if r.kind == "material" and r.id not in source_ids}
    retained, blocked = {}, set()
    latest = next((r for r in reversed(rows) if r.kind == "dossier"), None)
    for doc in rows:
        if doc.kind != "dossier" or doc.id not in versions:
            continue
        value = _narrow(doc.data, source_ids, files, parent)
        if not value:
            continue
        version = uuid4().hex
        retained[doc.id] = (version, {p["id"] for p in value["projects"]})
        # 保持原有版本顺序，防止历史草稿回到最新位置。
        db.add(Record(id=version, mission_id=mission.id, kind="dossier", data=value, created_at=doc.created_at))
        if doc == latest:
            mission.title = " · ".join(filter(None, (value["company"], value["role"], value["projects"][0]["name"])))[:120]
            if not mission.role_id:
                mission.role, mission.jd = value["role"][:40], value["jd"]
        for plan in rows:
            if plan.kind == "interview_plan" and (plan.data.get("material") or {}).get("dossier_id") == doc.id:
                _retain_session(plan, rows, version, value, blocked)
    return retained, blocked
