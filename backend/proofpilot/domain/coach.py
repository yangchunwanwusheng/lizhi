"""投递内由本人确认的教练条目。每次向面试官传递前重新检查授权。"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import JSON, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, select

from proofpilot.core.datetime import utc_now
from proofpilot.core.db import Base
from proofpilot.domain.interview_timeline import retracted_turn_ids

Id = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Lens = Literal["ownership", "verification", "tradeoff", "failure", "transfer"]
Status = Literal["active", "paused", "retired"]


class CoachItem(Base):
    """教练私有。遗忘时只保留防止离线旧请求复活条目的最小信息。"""

    __tablename__ = "proofpilot_coach_items"
    __table_args__ = (UniqueConstraint("mission_id", "create_key", name="uq_coach_create"),)
    id = Column(String(32), primary_key=True, default=lambda: uuid4().hex)
    mission_id = Column(
        String(32), ForeignKey("proofpilot_missions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    create_key = Column(String(32), nullable=False)
    create_digest = Column(String(64), nullable=True)
    kind = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False, default="active")
    version = Column(Integer, nullable=False, default=1)
    payload = Column(JSON, nullable=False)
    source_refs = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    basis = "on"  # 来源那一答现在算不算数，读取时按案卷里的选择算，不入库

    def view(self):
        """仅发送给当前投递的教练设置页。"""
        info = {k: getattr(self, k) for k in ("id", "kind", "status", "version", "source_refs")}
        info["payload"] = {k: v for k, v in self.payload.items() if k != "comparisons"}
        info["basis"] = self.basis
        if self.basis != "on":
            from proofpilot.domain import casefile

            info["basis_note"] = casefile.FOLLOWS[self.basis]
        return info


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Story(Strict):
    title: str = Field(min_length=1, max_length=80)
    note: str = Field(min_length=1, max_length=1400)


class Goal(Strict):
    lens: Lens
    note: str = Field(default="", max_length=400)


class Preference(Strict):
    order: Literal["retry_first", "example_first"]


class Split(Strict):
    """用户要求不再把两个片段解释为同一件事。"""

    pass


class CreateItem(Strict):
    request_id: Id
    kind: Literal["story", "goal", "preference", "split"]
    payload: Story | Goal | Preference | Split
    source_refs: list[Id] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_item(self):
        check_payload(self.kind, self.payload)
        n = len(self.source_refs)
        if n != len(set(self.source_refs)) or (self.kind == "story" and not n) or (self.kind == "split" and n != 2):
            raise ValueError("请核对所选原话。")
        if self.kind == "preference" and n:
            raise ValueError("教练偏好不需要原话。")
        return self


class UpdateItem(Strict):
    expected_version: int = Field(ge=1, strict=True)
    status: Status | None = None
    payload: Story | Goal | Preference | None = None


def check_payload(kind, payload):
    """类型和正文必须匹配，不能混入模型指令、所有者或授权数据。"""
    if not isinstance(payload, {"goal": Goal, "story": Story, "preference": Preference, "split": Split}[kind]):
        raise ValueError("教练条目内容与类型不符。")


class Fresh(Strict):
    mode: Literal["fresh"]


class Practice(Strict):
    mode: Literal["practice"]
    goal_id: Id
    version: int = Field(ge=1, strict=True)


class Handoff(Strict):
    mode: Literal["continuation"]
    source_session: Id
    turns: list[Id] = Field(min_length=1, max_length=3)


class Branch(Strict):
    mode: Literal["branch"]


Selection = Annotated[Fresh | Practice | Handoff | Branch, Field(discriminator="mode")]

PROJECT_CHOICE = "上一个项目里，你参与过哪次方案选择？"
QUESTIONS = {
    "ownership": "挑一件你亲自推动的事，最开始那一步你做了什么？",
    "tradeoff": "讲一次你参与的方案选择。当时最难取舍的是什么？",
    "verification": "你最近交付的工作里，怎么判断它达到了预期？",
    "failure": "讲一个你遇到过的故障。最先让你起疑的是什么？",
    "transfer": "选一个熟悉的方案。如果使用条件变了，你会先检查哪一处？",
}
# 方向由用户确认。练习维度只改变提问机会，不根据回答推断用户水平。
PRACTICE_QUESTIONS = {
    "example": QUESTIONS,
    "contrast": {
        "ownership": "挑一次合作，哪一步由你决定，哪一步需要别人拍板？",
        "tradeoff": "拿一个当时的备选办法做对照，哪个条件最影响你的取舍？",
        "verification": "选一次你做过的检查。你拿什么作对照，才知道结果是对的？",
        "failure": "回想一次排查，哪条线索能帮你区分两种可能的原因？",
        "transfer": "同一个办法放到两种场景里，哪一点差别会让你换做法？",
    },
    "limit": {
        "ownership": "说一项团队成果，你能用自己的工作解释到哪一步？",
        "tradeoff": "回到你参与过的一次选择，什么条件一变你就会放弃原方案？",
        "verification": "举一条你手里的结果，单凭它还不能下什么结论？",
        "failure": "选一个熟悉的故障，哪种情况可能让你平时的排查办法失效？",
        "transfer": "把你做过的方案交给另一支团队，哪条前提需要先重新确认？",
    },
}
ORAL = {"intro", "resume", "design", "knowledge", "match", "industry"}


def eligible_turns(records, *, skipped=False):
    """只使用当前投递已结束的原答，不把重演、听写更正前的回答或反问写回个人经历。

    skipped为真时，把当场被当成换话题略过、复盘照样评的那几段话也算上，案卷里要列得出来。"""
    from proofpilot.domain.reporting.interview_notes import declined_answer

    dropped = {r.id: text for r in records if r.kind == "counterfactual_turn" and (text := declined_answer(r.data))} if skipped else {}
    ended = {
        r.data["session_id"]
        for r in records
        if r.kind == "event" and r.data.get("action") == "studio_interview" and r.data.get("status") == "finished"
    }
    drills = {
        r.data["session_id"]
        for r in records
        if r.kind == "interview_plan" and r.data.get("material", {}).get("rehearsal")
    }
    corrected = {
        r.data["correction_of"] for r in records if r.kind == "counterfactual_turn" and r.data.get("correction_of")
    }
    withdrawn = retracted_turn_ids(records)
    return {
        r.id: {**r.data, "answer": dropped[r.id]} if r.id in dropped else r.data
        for r in records
        if r.kind == "counterfactual_turn"
        and r.data.get("session_id") in ended - drills
        and r.id not in corrected
        and (r.data["session_id"], r.id) not in withdrawn
        and r.data.get("stage_id") != "questions"
        and (not r.data.get("control") or r.id in dropped)
        and r.data.get("next_action") not in {"wait", "control"}
        and (dropped.get(r.id) or r.data.get("answer") or "").strip()
        and (r.data.get("decision") or {}).get("intent")
        not in {"rephrase", "withdraw", "thinking", "no_questions", "ask_employer", "clarify_question"}
    }


def verify_sources(refs, records):
    """来源必须可见且来自本场，按ID回读，不采信客户端提供的原文。"""
    allowed = eligible_turns(records)
    if not set(refs) <= allowed.keys() or len({allowed[k]["session_id"] for k in refs}) > 1:
        raise HTTPException(409, "原话已失效或不属于同一场已完成面试，请重新选择。")


async def create(db, mid, body, records):
    """写入经用户确认的内容，调用方在任务写锁下执行。停用和撤回的那几答不能再拿来写。"""
    from proofpilot.domain import casefile

    records = await casefile.kept(db, mid, records)
    digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    old = await db.scalar(select(CoachItem).filter_by(mission_id=mid, create_key=body.request_id))
    if old:
        if old.create_digest != digest:
            raise HTTPException(409, "创建请求已使用或条目已移除。")
        verify_sources(old.source_refs, records)
        return old.view()
    verify_sources(body.source_refs, records)
    if body.kind == "preference" and await db.scalar(
        select(CoachItem).filter_by(mission_id=mid, kind="preference", status="active")
    ):
        raise HTTPException(409, "本投递已有教练偏好，请刷新后修改。")
    item = CoachItem(
        mission_id=mid,
        kind=body.kind,
        payload=body.payload.model_dump(),
        source_refs=body.source_refs,
        create_key=body.request_id,
        create_digest=digest,
    )
    db.add(item)
    await db.flush()
    return item.view()


async def items(db, mid, records, kind=None):
    """读取条目时复核来源可见性，失去依据的派生内容不再显示。来源那一答撤回了也一样；停用或改过口的还列着，标在basis上。"""
    from proofpilot.domain import casefile

    choices = await casefile.choices_for(db, mid)
    stmt = select(CoachItem).where(CoachItem.mission_id == mid, CoachItem.status != "forgotten")
    if kind:
        stmt = stmt.filter_by(kind=kind, status="active")
    allowed = eligible_turns(records)
    out = []
    for x in await db.scalars(stmt.order_by(CoachItem.updated_at.desc(), CoachItem.id)):
        x.basis = casefile.basis(choices, x.source_refs, x.updated_at)
        if set(x.source_refs) <= allowed.keys() and x.basis != "withdrawn":
            out.append(x)
    return out


async def modify(db, mid, item_id, version, change):
    """版本化修订，遗忘时清空正文与来源。"""
    item = await db.scalar(select(CoachItem).filter_by(mission_id=mid, id=item_id))
    if item is None:
        raise HTTPException(404, "找不到这条记录。")
    if item.status == "forgotten" and change is None:
        return {"forgotten": True}
    if item.status == "forgotten" or item.version != version:
        raise HTTPException(409, "记录已变化，请刷新后重试。")
    if change is None:
        item.status = "forgotten"
        item.source_refs = []
        item.payload = {}
        item.create_digest = None
    else:
        if item.kind == "split" or (change.status is None and change.payload is None):
            raise HTTPException(422, "请提交有效修改。")
        if change.status:
            if item.kind == "preference":
                raise HTTPException(422, "偏好仅支持修改或移除。")
            item.status = change.status
        if change.payload:
            try:
                check_payload(item.kind, change.payload)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            item.payload = change.payload.model_dump()
    item.version += 1
    await db.flush()
    return item.view() if change is not None else {"forgotten": True}
