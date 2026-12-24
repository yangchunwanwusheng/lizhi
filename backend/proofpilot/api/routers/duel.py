"""当场对质：对着自己的代码说一句话，或者听面试官说几句，看谁站得住。"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from proofpilot.api.routers.mind import HEX, Lang
from proofpilot.core.auth import get_required_user
from proofpilot.core.db import get_db
from proofpilot.domain import duel, gaps, relay

router = APIRouter(prefix="/duel", tags=["duel"])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Open(Strict):
    entry: str = Field(min_length=1, max_length=200)
    source: str = Field("", max_length=200_000)
    path: str = Field("", max_length=300)
    title: str = Field("", max_length=200)
    sample: str | None = Field(None, max_length=80)
    scan_id: str | None = Field(None, pattern=HEX)
    mission_id: str | None = Field(None, pattern=HEX)
    lang: Lang = "zh"


class Say(Strict):
    request_id: str = Field(pattern=HEX)
    text: str = Field(min_length=4, max_length=600)
    bet: Literal["", "holds", "breaks"] = ""
    previous_id: str | None = Field(None, pattern=HEX)


class Scope(Strict):
    part: str = Field(pattern=r"^s[1-9]$")
    covers: bool
    scenario: int = Field(ge=0)


class Part(Strict):
    part: str = Field(pattern=r"^s[1-9]$")


class Mine(Part):
    mine: bool


class NewRound(Strict):
    gap_id: str | None = Field(None, pattern=HEX)


class Stance(Strict):
    item: int = Field(ge=0, le=8)
    agree: bool


class Item(Strict):
    item: int = Field(ge=0, le=8)


class Rerun(Strict):
    scenario: int = Field(ge=0)
    claim: str | None = Field(None, pattern=HEX)
    part: str | None = Field(None, pattern=r"^s[1-9]$")


@router.get("/boards")
async def index(mission_id: str | None = None, user=Depends(get_required_user), db=Depends(get_db)):
    return {"items": await duel.listing(db, user.id, mission_id)}


@router.post("/boards")
async def open_board(body: Open, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.open_board(db, user.id, body)
    out = await duel.board_view(db, row)
    await db.commit()
    return out


@router.get("/boards/{board_id}")
async def read_board(board_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    return await duel.board_view(db, await duel.renew(db, await duel.find_board(db, board_id, user.id)))


@router.delete("/boards/{board_id}", status_code=204)
async def remove_board(board_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    await db.delete(await duel.find_board(db, board_id, user.id, lock=True))
    await db.commit()


@router.post("/boards/{board_id}/run")
async def rerun(board_id: str, body: Rerun, user=Depends(get_required_user), db=Depends(get_db)):
    """现场重跑一种情形，不读缓存。"""
    bench = await duel.bench_for(db, await duel.find_board(db, board_id, user.id), body.claim, body.part)
    await db.rollback()  # 执行期间不占用数据库连接
    return await duel.run_again(bench, body.scenario)


@router.post("/boards/{board_id}/rounds")
async def new_round(board_id: str, body: NewRound, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.find_board(db, board_id, user.id, lock=True)
    gap = await gaps.owned_gap(db, body.gap_id, user.id) if body.gap_id else None
    if gap is not None and (gap.source or {}).get("board") != row.id:
        raise HTTPException(422, "这条错位不是在这段代码上发现的。")
    found = await duel.new_round(db, row, gap)
    out = duel.show_round(row, found)
    await db.commit()
    return out


@router.post("/boards/{board_id}/rounds/{round_id}/answers")
async def answer(board_id: str, round_id: str, body: Stance, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.find_board(db, board_id, user.id, lock=True)
    out = duel.show_round(row, await duel.answer_round(db, row, round_id, body.item, body.agree))
    await db.commit()
    return out


@router.post("/boards/{board_id}/rounds/{round_id}/keep")
async def keep_round(board_id: str, round_id: str, body: Item, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.find_board(db, board_id, user.id, lock=True)
    gap = gaps.public(await duel.keep_round(db, row, round_id, body.item))
    await db.commit()
    return gap


@router.post("/boards/{board_id}/claims", status_code=202)
async def say(board_id: str, body: Say, user=Depends(get_required_user), db=Depends(get_db)):
    board = await duel.find_board(db, board_id, user.id)
    row = await duel.say(db, board, body)
    fresh = row.state == "running" and row.id not in relay.jobs and not row.log
    out = await duel.view(db, row)
    await db.commit()
    if fresh:
        duel.launch(row, board)
    return out


@router.get("/claims/{duel_id}")
async def read(duel_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.find(db, duel_id, user.id)
    relay.settle_stale(row)
    out = await duel.view(db, row)
    await db.commit()
    return out


@router.post("/claims/{duel_id}/scope")
async def scope(duel_id: str, body: Scope, user=Depends(get_required_user), db=Depends(get_db)):
    """这句话算不算包括有争议的那种情形，由本人说了算。"""
    row = await duel.find(db, duel_id, user.id, lock=True)
    await duel.settle_scope(db, row, body.part, body.covers, body.scenario)
    out = await duel.view(db, row)
    await db.commit()
    return out


@router.post("/claims/{duel_id}/keep")
async def keep(duel_id: str, body: Part, user=Depends(get_required_user), db=Depends(get_db)):
    row = await duel.find(db, duel_id, user.id, lock=True)
    await duel.keep(db, row, body.part)
    out = await duel.view(db, row)
    await db.commit()
    return out


@router.post("/claims/{duel_id}/belief")
async def belief(duel_id: str, body: Mine, user=Depends(get_required_user), db=Depends(get_db)):
    """还原出来的写法是不是本人心里那样，由本人说。"""
    row = await duel.find(db, duel_id, user.id, lock=True)
    await duel.own(db, row, body.part, body.mine)
    out = await duel.view(db, row)
    await db.commit()
    return out


@router.post("/claims/{duel_id}/mend", status_code=202)
async def mend(duel_id: str, body: Part, user=Depends(get_required_user), db=Depends(get_db)):
    """上次没还原完的，再来一次。"""
    row = await duel.find(db, duel_id, user.id, lock=True)
    start = await duel.puzzle_again(db, row, body.part)
    out = await duel.view(db, row)
    await db.commit()
    if start:
        start()
    return out


@router.post("/claims/{duel_id}/stop")
async def stop(duel_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    owner = user.id
    await duel.find(db, duel_id, owner)
    await db.rollback()  # 等待后台任务收尾时不占着连接，之后重新读取
    await relay.stop(duel_id)
    return await duel.view(db, await duel.find(db, duel_id, owner))


@router.delete("/claims/{duel_id}", status_code=204)
async def remove(duel_id: str, user=Depends(get_required_user), db=Depends(get_db)):
    await db.delete(await duel.find(db, duel_id, user.id, lock=True))
    await db.commit()
