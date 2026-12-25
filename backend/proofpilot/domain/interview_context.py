"""面试可见范围。计划只存选择与来源标识，生成请求前才装入获准内容。"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import select

from proofpilot.domain import casefile, coach, interview_catalog, interview_control
from proofpilot.domain.interview_timeline import merged_turn_ids, retracted_turn_ids


async def prepare(db, mid, request, records, *, starting=False):
    """预览和开场用同一规则解析用户选择，不读取无关的私人条目。"""
    choice = request.context
    if choice is None or isinstance(choice, coach.Fresh):
        return {}
    records = await casefile.kept(db, mid, records)
    if isinstance(choice, coach.Practice):
        item = await db.scalar(
            select(coach.CoachItem).filter_by(
                mission_id=mid, id=choice.goal_id, version=choice.version, kind="goal", status="active"
            )
        )
        if not item:
            raise HTTPException(409, "这个训练目标已变更，请重新选择。")
        coach.verify_sources(item.source_refs, records)
        return {"lens": item.payload["lens"], "angle": _next_angle(choice, records)}
    if isinstance(choice, coach.Handoff):
        choices = await casefile.choices_for(db, mid)
        handoff = handoff_for(choice, records)
        roles, basis = _selected_roles(choice, records)
        roles = {key: duty for key, duty in roles.items() if (row := choices.get(f"project:{key}")) is None or row.state == "on"}
        return {"handoff": handoff, "roles": roles, "basis": basis}
    return {"prefix": branch_history(request, records, starting=starting)}


def _next_angle(choice, records):
    """按用户实际答过的专项顺序选择最久没练的角度，不读取答案或教练意见来判断能力。"""
    spoken = {(row["session_id"], row["stage_id"]) for row in coach.eligible_turns(records).values()}
    angles = list(coach.PRACTICE_QUESTIONS)
    selection = choice.model_dump()
    for record in records:
        if record.kind != "interview_plan" or record.data.get("context_selection") != selection:
            continue
        plan = record.data
        first = next((s["id"] for s in plan["stages"] if s["id"] in coach.ORAL), None)
        if (plan["session_id"], first) not in spoken:
            continue
        # 旧计划只提供第一种开场。
        used = plan.get("practice_angle", "example")
        if used in angles:
            angles.remove(used)
            angles.append(used)
    return angles[0]


def _selected_roles(choice, records):
    """只从选中回答绑定的原项目沿用更正。姓名相同不构成关联。"""
    plan = next((r.data for r in records if r.kind == "interview_plan"
                 and r.data.get("session_id") == choice.source_session), None)
    if not plan:
        return {}, {}
    merged = merged_turn_ids(records)
    turns = [{**r.data, "turn_id": r.id} for r in records if r.kind == "counterfactual_turn"
             and r.data.get("session_id") == choice.source_session and r.id not in merged]
    chosen = {(t.get("decision") or {}).get("project_id") for t in turns if t["turn_id"] in choice.turns}
    catalog = interview_catalog.catalog_for(plan, turns, choice.source_session)
    roles = {p.project_id: p.contribution for p in catalog.projects
             if p.project_id in chosen and p.corrected and p.ownership == "confirmed" and p.contribution}
    # 每个分工出自哪一答。那一答以后停用、撤回了，带过去的分工也不算。
    switches = [(t["turn_id"], (t.get("decision") or {}).get("project_switch") or {}) for t in turns]
    return roles, {s["project_id"]: key for key, s in switches if s.get("responsibility") and s.get("project_id") in roles}


def handoff_for(choice, records):
    """只交接明确选中的原话，不交接模型评语。"""
    if len(choice.turns) != len(set(choice.turns)):
        raise HTTPException(422, "交接内容重复。")
    allowed = coach.eligible_turns(records)
    result = []
    for key in choice.turns:
        t = allowed.get(key)
        if not t or t["session_id"] != choice.source_session:
            raise HTTPException(409, "交接片段已变化，请回到上一场重新选择。")
        result.append({"question": t["question"], "answer": t["answer"]})
    return result


def branch_history(request, records, *, starting):
    """从原始问答恢复父场前文，不读取后补的回执、旧回答或教练意见。"""
    anchor = next((r for r in records if r.id == request.review_from and r.kind == "counterfactual_turn"), None)
    if not anchor:
        raise HTTPException(404, "找不到原问题。")
    sid = anchor.data.get("session_id")
    parent = next((r.data for r in records if r.kind == "interview_plan" and r.data["session_id"] == sid), None)
    if not parent or not parent.get("live") or parent["material"].get("rehearsal"):
        raise HTTPException(409, "只能从原场次继续，请选择原题加练。")
    material = parent["material"]
    if starting and (material.get("dossier_id") != request.dossier_id or material.get("scan_id") != request.scan_id):
        raise HTTPException(409, "项目或档案版本已变化，请改用原题加练。")
    if not material.get("dossier_id") and parent["profile"] != request.profile.model_dump():
        raise HTTPException(409, "面试档案已变化，不能恢复原现场。")
    return prefix_for(records, sid, anchor.id)


def prefix_for(records, sid, anchor_id):
    """按提交版本而非显示轮次切片。分支保留有效原话，不从最终时间线拷贝附属事件。"""
    rows = [r for r in records if r.kind == "counterfactual_turn" and r.data.get("session_id") == sid]
    anchor = next((r.data for r in rows if r.id == anchor_id), {})
    cut = anchor.get("session_revision")
    if not isinstance(cut, int):
        raise HTTPException(409, "原场缺少可靠的时间信息，请使用原题加练。")
    replaced = {r.data["correction_of"] for r in rows if r.data.get("correction_of")}
    withdrawn = retracted_turn_ids(records)
    if anchor_id in replaced or (sid, anchor_id) in withdrawn:
        raise HTTPException(409, "原问题已经失效。")
    result = []
    for row in rows:
        t = row.data
        if (
            row.id in replaced
            or (sid, row.id) in withdrawn
            or t.get("session_revision", cut) >= cut
            or t.get("stage_id") == "questions"
            or t.get("next_action") == "wait"
            or t.get("control")
            or (t.get("decision") or {}).get("intent")
            in {"rephrase", "withdraw", "thinking", "no_questions", "ask_employer", "clarify_question"}
        ):
            continue
        safe = {
            k: t[k]
            for k in ("session_revision", "stage_id", "stage_title", "question", "answer", "voice_playbacks", "heard_chars")
            if k in t
        }
        result.append({**safe, "turn_id": row.id, "session_id": sid})
    return sorted(result, key=lambda r: r["session_revision"])


def bind(plan, request, context):
    """把用户的练习方向落实到第一个开放的口头环节。"""
    if not context:
        return
    selection = request.context.model_dump()
    if isinstance(request.context, coach.Branch):
        plan["material"]["rehearsal"]["branch"] = True
    elif isinstance(request.context, coach.Practice):
        stage = next((s for s in plan["stages"] if s["id"] in coach.ORAL), None)
        if not stage:
            raise HTTPException(422, "专项需要一个口头环节，请调整安排或改用全新面试。")
        plan["practice_angle"] = context["angle"]
        stage["opening"] = coach.PRACTICE_QUESTIONS[context["angle"]][context["lens"]]
    elif isinstance(request.context, coach.Handoff):
        opening = next((s for s in plan["stages"] if s["id"] in coach.ORAL), None)
        if not opening:
            raise HTTPException(422, "交接面试需要口头环节，请调整安排。")
        previous = context["handoff"][0]["question"].strip()
        opening["opening"] = (
            f"上轮有一问是「{previous}」。这次你想补充什么？"
            if 0 < len(previous) <= 64 else "你选了上一面的回答。现在回头看，最想补充哪一点？"
        )
        opening["reason"] = "只参考本人选定的上一轮回答。"
        catalog = interview_catalog.catalog_for(plan)
        roles = {key: duty for key, duty in context.get("roles", {}).items() if catalog.entry(key)}
        if roles:
            plan["handoff_roles"] = roles
            plan["handoff_basis"] = {key: at for key, at in context.get("basis", {}).items() if key in roles}
            entry = catalog.entry(opening.get("project_id"))
            if entry and entry.project_id in roles:
                opening["opening"] = interview_control.revised_question(entry, roles[entry.project_id])
                opening["reason"] = "沿用选定片段中本人更正后的分工。"
    plan["context_selection"] = selection


def require_current_dossier(plan, records):
    """用户在另一窗口换掉了档案时，不向模型发送或回写旧快照。"""
    bound = plan.get("material", {}).get("dossier_id")
    if not bound:
        return
    latest = next((row.id for row in reversed(records) if row.kind == "dossier"), None)
    if latest != bound:
        raise HTTPException(409, "档案已经更新。旧资料不再用于生成，请结束原场次，按新档案重开。")


async def current(db, mid, plan, records):
    """只返回面试官可以看到的最小上下文。目标被移除后立即停止引用。"""
    require_current_dossier(plan, records)
    selection = plan.get("context_selection")
    if not selection:
        return {}
    records = await casefile.kept(db, mid, records)
    if selection["mode"] == "branch":
        source = plan["material"]["rehearsal"]
        return {"prefix": prefix_for(records, source["session_id"], source["turn_id"])}
    if selection["mode"] == "continuation":
        return {"handoff": handoff_for(coach.Handoff.model_validate(selection), records)}
    lens = await active_practice_lens(db, mid, selection, records)
    if lens is None:
        # 进行中的开场题来自原目标，不能仅去掉方向后继续使用题面。
        raise HTTPException(409, "训练目标或来源已变化，请结束本场并重新选择。")
    return {"lens": lens, "angle": plan.get("practice_angle", "example")}


async def active_practice_lens(db, mid, selection, records):
    """只返回原版本仍有效的方向。已结束场次不依赖该方向也能复盘自己的原答。"""
    goal = await db.scalar(
        select(coach.CoachItem).filter_by(
            mission_id=mid, id=selection["goal_id"], version=selection["version"], kind="goal", status="active"
        )
    )
    if goal is None or not set(goal.source_refs) <= coach.eligible_turns(records).keys():
        return None
    return goal.payload["lens"]
