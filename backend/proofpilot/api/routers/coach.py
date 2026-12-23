"""仅本投递所有者可使用的面后教练设置。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from proofpilot.core.auth import get_required_user
from proofpilot.core.db import User, get_db
from proofpilot.domain import coach, interview_dialogue, practice_comparison, revocations
from proofpilot.domain.interview_slot import interview_slot
from proofpilot.domain.repository import owned, records_for
from proofpilot.domain.workbench_repository import lock_mission_write

router = APIRouter(prefix="/studio/coach", tags=["Interview coach"])
UserDep = Annotated[User, Depends(get_required_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


async def writable(db, mid, user):
    """所有条目更新与面试写入共享投递锁。"""
    mission = await lock_mission_write(db, mid, user.id)
    if mission.status == "archived":
        raise HTTPException(409, "已归档任务不可修改。")


@router.get("/{mid}/items")
async def list_items(mid: str, user: UserDep, db: Db):
    """不把教练私有信息拼进面试状态。"""
    await owned(db, mid, user.id)
    found = await coach.items(db, mid, await records_for(db, mid))
    return {"items": [item.view() for item in found]}


@router.post("/{mid}/items", status_code=201)
async def create_item(mid: str, body: coach.CreateItem, user: UserDep, db: Db):
    """仅在本人选择后保留。"""
    await writable(db, mid, user)
    result = await coach.create(db, mid, body, await records_for(db, mid))
    await db.commit()
    return result


@router.patch("/{mid}/items/{item_id}")
async def patch_item(mid: str, item_id: coach.Id, body: coach.UpdateItem, user: UserDep, db: Db):
    """修改正文或暂停和完成目标。"""
    await writable(db, mid, user)
    result = await coach.modify(db, mid, item_id, body.expected_version, body)
    await db.commit()
    return result


@router.delete("/{mid}/items/{item_id}")
async def remove_item(mid: str, item_id: coach.Id, user: UserDep, db: Db, if_match: Annotated[int, Header(ge=1)]):
    """只移除用户保存的教练条目，不删除原始面试。"""
    await writable(db, mid, user)
    result = await coach.modify(db, mid, item_id, if_match, None)
    await revocations.remember("coach", user.id, mid, item_id)
    await db.commit()
    return result


@router.post("/{mid}/items/{item_id}/compare")
async def compare(mid: str, item_id: coach.Id, body: practice_comparison.Selection, user: UserDep, db: Db):
    """同一目标下由本人主动选两份回答进行对照。只在当前目标有效时回写。"""
    owner_id = user.id
    mission = await owned(db, mid, owner_id)
    if mission.status == "archived":
        raise HTTPException(409, "已归档任务不可生成反馈。")
    item, evidence, key = await practice_comparison.resolve(db, mid, item_id, body)
    known = item.payload.get("comparisons", {}).get(key)
    if known:
        return known
    lens = item.payload["lens"]
    await db.rollback()
    with interview_slot(mid, "compare:" + key):
        result = await interview_dialogue.compare_practice(mid, lens, evidence)
    mission = await lock_mission_write(db, mid, owner_id)
    current, _, new_key = await practice_comparison.resolve(db, mid, item_id, body)
    if new_key != key or mission.status == "archived":
        raise HTTPException(409, "专项或原答已变化，未保存旧对照。")
    cache = dict(current.payload.get("comparisons", {}))
    if key in cache:
        return cache[key]
    # 对照里摘了两边的原话。记下是哪两问，删场次或撤回材料时才能一起清掉。
    result = {**result, "turns": [body.before, body.after]}
    current.payload = {**current.payload, "comparisons": {**cache, key: result}}
    await db.commit()
    return result
