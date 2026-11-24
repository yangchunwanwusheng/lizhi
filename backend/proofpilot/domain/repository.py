"""任务归属与持久记录查询；调用方拥有事务提交。"""

from sqlalchemy import and_, or_, select, text

from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain.contracts import superseded_assessment_job_ids
from proofpilot.domain.errors import CODE_MISSION_BUSY, CODE_MISSION_NOT_FOUND, CODE_SOURCE_NOT_FOUND
from proofpilot.domain.models import Mission, Record
from proofpilot.core.errors import ResourceNotFoundError, StateConflictError


async def owned(db, mission_id: str, user_id: int, *, lock=False) -> Mission:
    """先校验拥有者，再读取或修改任何任务事实。"""
    query = select(Mission).where(Mission.id == mission_id, Mission.user_id == user_id)
    if lock:
        query = query.with_for_update()
    mission = await db.scalar(query)
    if mission is None:
        raise ResourceNotFoundError("任务不存在或你没有访问权限", code=CODE_MISSION_NOT_FOUND)
    return mission


async def records_for(db, mission_id: str) -> list:
    """按发生顺序读取本任务的记录。"""
    return list((await db.scalars(select(Record).where(Record.mission_id == mission_id).order_by(Record.created_at, Record.id))).all())


async def previously_issued_tasks(db, mission: Mission) -> set[str]:
    """读取同账户其他保留任务中有领取、作答或提示证据的题号。"""
    task_id = Record.data["task_id"].as_string()
    query = (
        select(task_id)
        .join(Mission, Record.mission_id == Mission.id)
        .where(
            Mission.user_id == mission.user_id,
            Mission.id != mission.id,
            task_id.is_not(None),
            or_(
                Record.kind.in_(("attempt", "hint")),
                and_(Record.kind == "event", Record.data["action"].as_string() == "issue_challenge"),
            ),
        )
        .distinct()
    )
    return set((await db.scalars(query)).all())


async def lock_challenge_issue(db, user_id: int, task_id: str) -> None:
    """串行同一账户跨任务的同题发放；PostgreSQL 使用事务级咨询锁，SQLite 跳过。"""
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"proofpilot:issue:{user_id}:{task_id}"},
        )


async def owned_source(db, mission: Mission, record_id: str) -> Record:
    """读取本任务内的来源/材料/主张/证据，跨任务与跨用户一律同一个 404。

    归属判定落在查询条件上，而不是先查出来再比对：别人的记录连读都不读，
    响应里也不会出现「存在但不属于你」这种可被探测的差异。
    """
    row = await db.scalar(select(Record).where(Record.id == record_id, Record.mission_id == mission.id))
    if row is None or row.kind not in {"material", "source", "claim", "evidence"}:
        raise ResourceNotFoundError("来源不存在或不可单独删除", code=CODE_SOURCE_NOT_FOUND)
    return row


async def require_idle(db, mission_id: str):
    """从持久作业本身检查并发，材料撤销不能绕过运行约束。"""
    active = (await db.scalars(
        select(BackgroundJobRecord.id).where(
            BackgroundJobRecord.type == "proofpilot_action",
            BackgroundJobRecord.payload["mission_id"].as_string() == mission_id,
            BackgroundJobRecord.status.in_(["pending", "running"]),
        )
    )).all()
    if active:
        rows = await records_for(db, mission_id)
        superseded = superseded_assessment_job_ids([{"id": row.id, "kind": row.kind, "data": row.data} for row in rows])
        if any(job_id not in superseded for job_id in active):
            raise StateConflictError("当前任务仍在处理中，请等待完成或先取消", code=CODE_MISSION_BUSY)
