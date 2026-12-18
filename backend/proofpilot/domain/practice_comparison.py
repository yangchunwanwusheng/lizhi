"""显式选择的两次专项表现。只在持有该版本目标时读取，历史提示与教练私注不参与。"""

import hashlib
import json

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select

from proofpilot.domain import coach, interview_context
from proofpilot.domain.repository import records_for


class Selection(coach.Strict):
    before: coach.Id
    after: coach.Id
    version: int = Field(ge=1, strict=True)


async def resolve(db, mid, goal_id, selection):
    """重查来源场次、时间边界与目标版本，不信任客户端递交的旧计划。"""
    records = await records_for(db, mid)
    goal = await db.scalar(
        select(coach.CoachItem)
        .filter_by(
            id=goal_id,
            mission_id=mid,
            version=selection.version,
            status="active",
            kind="goal",
        )
        .execution_options(populate_existing=True)
    )
    if goal is None:
        raise HTTPException(409, "请先选择当前仍在练习的目标。")
    allowed = coach.eligible_turns(records)
    prior, current = allowed.get(selection.before), allowed.get(selection.after)
    if not prior or not current or not set(goal.source_refs) <= allowed.keys():
        raise HTTPException(409, "原答已失效或场次尚未结束。")
    plans = {r.data["session_id"]: r.data for r in records if r.kind == "interview_plan"}
    old, new = plans.get(prior["session_id"]), plans.get(current["session_id"])
    if not old or not new or old is new or prior["session_revision"] >= current["session_revision"]:
        raise HTTPException(409, "请选择同一投递中先后完成的两场面试。")
    binding = dict(mode="practice", goal_id=goal.id, version=goal.version)
    if new.get("context_selection") != binding or (
        selection.before not in goal.source_refs and old.get("context_selection") != binding
    ):
        raise HTTPException(409, "所选回答不属于这次专项。")
    for plan in (old, new):
        interview_context.require_current_dossier(plan, records)
    evidence = []
    for name, turn in (("before", prior), ("after", current)):
        raw = json.dumps(dict(question=turn["question"], answer=turn["answer"]), ensure_ascii=False)
        if len(raw) > 3000:
            raise HTTPException(422, "单次问答超过对照长度，请选择较短的回答。")
        evidence.append(
            dict(id=name, path="此前问答" if name == "before" else "本场问答", source_type="self_declared", excerpt=raw)
        )
    digest = hashlib.sha256(
        json.dumps(
            ["compare-v2", selection.model_dump(), goal.payload["lens"], evidence], sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()
    return goal, evidence, digest
