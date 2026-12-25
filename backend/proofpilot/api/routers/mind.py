"""脑内代码与错位清单的HTTP入口。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import get_db
from proofpilot.domain import casefile, gaps, mind

router = APIRouter()
HEX = r"^[0-9a-f]{32}$"
Lang = Literal["zh", "en"]


class Listing(BaseModel):
    source: str = Field(min_length=1, max_length=200_000)
    lang: Lang = "zh"


class Start(BaseModel):
    request_id: str = Field(pattern=HEX)
    entry: str = Field(min_length=1, max_length=200)
    source: str = Field("", max_length=200_000)
    path: str = Field("", max_length=300)
    title: str = Field("", max_length=200)
    sample: str | None = Field(None, max_length=80)
    scan_id: str | None = Field(None, pattern=HEX)
    mission_id: str | None = Field(None, pattern=HEX)
    mode: Literal["closed", "open"] = "closed"
    plain: bool = True
    lang: Lang = "zh"


class Answer(BaseModel):
    number: int = Field(ge=1, le=12)
    scenario: int = Field(ge=0)
    choice: int | Literal["unsure", "none"]
    sure: bool = True
    peeked: bool = False
    plain: bool = False
    ms: int | None = Field(None, ge=0, le=3_600_000)


class Resolve(BaseModel):
    choice: Literal["memory", "code", "other"]
    note: str = Field("", max_length=600)


class Again(BaseModel):
    request_id: str = Field(pattern=HEX)
    mode: Literal["closed", "open"] = "open"


class Rerun(BaseModel):
    scenario: int = Field(ge=0)
    version: Literal["real", "mine"] = "real"


class Retest(BaseModel):
    request_id: str = Field(pattern=HEX)
    lang: Lang = "zh"


@router.get("/mind/samples")
async def samples(lang: Lang = "zh"):
    """内置示例。没有代码在手边时，也能马上试一次。"""
    return {"items": mind.samples(lang)}


@router.post("/mind/functions")
async def functions(body: Listing, _user=Depends(get_required_user)):
    """只解析结构，不执行，也不保存。"""
    return {"items": mind.describe_functions(body.source, body.lang)}


@router.get("/mind/project/{mission_id}")
async def project(mission_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return {"items": await mind.project_functions(db, mission_id, user.id)}


@router.get("/mind/sessions")
async def index(mission_id: str | None = None, user=Depends(get_required_user), db=Depends(get_db)):
    return {"items": await mind.listing(db, user.id, mission_id)}


@router.post("/mind/sessions")
async def start(body: Start, user=Depends(get_required_user), db=Depends(get_db)):
    return mind.view(await mind.start(db, user.id, body))


@router.get("/mind/sessions/{session_id}")
async def read(session_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return mind.view(await mind.find(db, session_id, user.id))


@router.get("/mind/sessions/{session_id}/words")
async def words(session_id: str, number: int = Query(ge=1, le=12), user=Depends(get_required_user), db=Depends(get_db)):
    """当前这道题的口语版，最多等几秒。say为空就显示执行记录。"""
    row = await mind.find(db, session_id, user.id)
    db.expunge(row)
    await db.rollback()  # 等措辞期间不占用数据库连接
    return {"number": number, "say": await mind.words(row, number)}


@router.post("/mind/sessions/{session_id}/answers")
async def answer(session_id: str, body: Answer, user=Depends(get_required_user), db=Depends(get_db)):
    row = await mind.answer(db, await mind.find(db, session_id, user.id, lock=True), body)
    await db.commit()
    return mind.view(row)


@router.post("/mind/sessions/{session_id}/finish")
async def finish(session_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    row = await mind.finish(db, await mind.find(db, session_id, user.id, lock=True))
    await db.commit()
    return mind.view(row)


@router.post("/mind/sessions/{session_id}/again")
async def again(session_id: str, body: Again, user=Depends(get_required_user), db=Depends(get_db)):
    row = await mind.again(db, await mind.find(db, session_id, user.id), body.request_id, body.mode)
    await db.commit()
    return mind.view(row)


@router.post("/mind/sessions/{session_id}/run")
async def rerun(session_id: str, body: Rerun, user=Depends(get_required_user), db=Depends(get_db)):
    """现场重跑，不读缓存。"""
    row = await mind.find(db, session_id, user.id)
    db.expunge(row)
    await db.rollback()  # 执行期间不占用数据库连接
    return await mind.run_again(row, body.scenario, body.version)


@router.post("/mind/sessions/{session_id}/resolve")
async def resolve(session_id: str, body: Resolve, user=Depends(get_required_user), db=Depends(get_db)):
    row = await mind.resolve(db, await mind.find(db, session_id, user.id, lock=True), body.choice, body.note)
    await db.commit()
    return mind.view(row)


@router.delete("/mind/sessions/{session_id}", status_code=204)
async def remove(session_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    await db.delete(await mind.find(db, session_id, user.id, lock=True))
    await db.commit()


@router.get("/gaps")
async def list_gaps(mission_id: str | None = None, archived: bool = False, user=Depends(get_required_user), db=Depends(get_db)):
    """来历里那一答撤回了，这条错位就不再列；停用或改过口的还列着，写明原因，也不催着去练。"""
    found, rows = await gaps.listing(db, user.id, mission_id=mission_id, archived=archived), []
    states = {}
    for mission in {row.mission_id for row in found}:
        states |= await casefile.sourced(db, mission, [row for row in found if row.mission_id == mission])
    for row in found:
        if (state := states[row.id]) != "withdrawn":
            rows.append({**gaps.public(row), "basis": state, **({"basis_note": casefile.FOLLOWS[state], "due": False} if state != "on" else {})})
    return {"items": rows, "due": sum(row["due"] for row in rows)}


@router.post("/gaps/{gap_id}/retest")
async def retest(gap_id: str, body: Retest, user=Depends(get_required_user), db=Depends(get_db)):
    """换一个函数考同一类误解。只有代码类错位能自动出题。"""
    gap = await gaps.owned_gap(db, gap_id, user.id)
    name = await mind.retest_sample(db, gap) if gap.kind == "code" else None
    if name is None:
        raise HTTPException(422, "这一类暂时没有现成的题，可以回到原来的位置再试一次。")
    request = Start(request_id=body.request_id, entry=mind.sample_entry(name), sample=name, lang=body.lang, mode="open")
    return mind.view(await mind.start(db, user.id, request, gap=gap))


@router.post("/gaps/{gap_id}/archive")
async def archive(gap_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    row = await gaps.owned_gap(db, gap_id, user.id, lock=True)
    row.state, row.due_at = "archived", None
    await db.commit()
    return gaps.public(row)


@router.delete("/gaps/{gap_id}", status_code=204)
async def delete_gap(gap_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    await db.delete(await gaps.owned_gap(db, gap_id, user.id, lock=True))
    await db.commit()
