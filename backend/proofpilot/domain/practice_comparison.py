"""显式选择的两次专项表现。只在持有该版本目标时读取，历史提示与教练私注不参与。"""

import hashlib
import json
import re
from itertools import pairwise

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select

from proofpilot.domain import casefile, coach, interview_context
from proofpilot.domain.repository import records_for


class Selection(coach.Strict):
    before: coach.Id
    after: coach.Id
    version: int = Field(ge=1, strict=True)


async def resolve(db, mid, goal_id, selection):
    """重查来源场次、时间边界与目标版本，不信任客户端递交的旧计划。"""
    records = await casefile.kept(db, mid, await records_for(db, mid))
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
    evidence = [answer_evidence("before", prior), answer_evidence("after", current)]
    digest = hashlib.sha256(
        json.dumps(
            ["compare-v8", selection.model_dump(), goal.payload["lens"], evidence], sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()
    return goal, evidence, digest


def answer_evidence(name: str, turn: dict) -> dict:
    """对两次原答分别编号。模型只选原句位置，不负责默写原话。"""
    prefix = {"before": "上次", "after": "这次"}[name]
    answer = turn["answer"].strip()
    # 只记原文位置，再按句界均匀合并；问答无论如何分组都保留原始字符。
    stops = [0, *(m.end() for m in re.finditer(r"[。！？!?\r\n][\s。！？!?]*", answer) if m.end() < len(answer)), len(answer)]
    # 现场绑定了源码的推演有独立题设，不能和讲经历视为同等的提问机会。
    prompt = {"question": turn["question"]}
    if turn.get("stage_id") == "project" and turn.get("probe_id"):
        prompt["task"] = "源码推演"
    count = min(12, len(stops) - 1)
    while True:
        cuts = [stops[i * (len(stops) - 1) // count] for i in range(count + 1)]
        spans = {f"{prefix}第{i}段": answer[a:b] for i, (a, b) in enumerate(pairwise(cuts), 1)}
        raw = json.dumps({**prompt, "answer": spans}, ensure_ascii=False, separators=(",", ":"))
        if len(raw) <= 3000:
            break
        if count == 1:
            raise HTTPException(422, "单次问答超过对照长度，请选择较短的回答。")
        count = max(1, count // 2)
    return dict(id=name, path="此前问答" if name == "before" else "本场问答", source_type="self_declared", excerpt=raw)


def opportunities(lens, evidence):
    """只按实际题面限定比较角度，不从作答好坏反推提问机会。"""
    pair = {row["id"]: json.loads(row["excerpt"]) for row in evidence}
    if pair["before"].get("task") != pair["after"].get("task"):
        return ("different",)
    old, new = (pair[key]["question"].strip() for key in ("before", "after"))
    if old == new:
        return ("parallel",)
    # 通用的方案选择题没有要求解释个人分工、故障、验证或迁移。
    # 即使旧答主动谈过，也应让用户知道新题直接提示了该角度。
    guided = {prompts[lens] for prompts in coach.PRACTICE_QUESTIONS.values()}
    if old == coach.PROJECT_CHOICE and new in guided and lens != "tradeoff":
        return ("guided", "different")
    return ("parallel", "guided", "different")


def anchor_quotes(evidence, value):
    """核对引文所属的场次，拒绝错配或不存在的位置。"""
    quotes = {}
    for item in evidence:
        name = item["id"]
        ref = value.get(name + "_ref")
        segments = json.loads(item["excerpt"])["answer"]
        if not isinstance(ref, str) or ref not in segments:
            raise HTTPException(502, "对照未能定位到这两次回答中的原句，未保存。")
        prefix_chars = 0
        for key, piece in segments.items():
            if key == ref:
                break
            prefix_chars += len(piece)
        quotes[name + "_offset"] = prefix_chars + len(segments[ref]) - len(segments[ref].lstrip())
        quotes[name + "_quote"] = segments[ref].strip()
    return quotes
