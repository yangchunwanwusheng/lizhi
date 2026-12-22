"""ProofPilot 用例公开入口；保留成员与 HTTP 适配层的稳定导入。"""

import logging
from pathlib import Path

from sqlalchemy import select

from proofpilot.core.errors import ResourceNotFoundError, StateConflictError
from proofpilot.core.jobs import BackgroundJobRecord, BackgroundJobRepository
from proofpilot.domain import learning_cards, revocations
from proofpilot.domain.commands import command, invalidate_derived, remove_dependents
from proofpilot.domain.contracts import CODE_ROLE_IMMUTABLE, resolve_role
from proofpilot.domain.errors import (
    CODE_ANSWER_CONFLICT,
    CODE_CHALLENGE_ALREADY_SEEN,
    CODE_COMMAND_CONFLICT,
    CODE_INVALID_TRANSITION,
    CODE_JOB_CANCELLED,
    CODE_JOB_NOT_FOUND,
    CODE_MISSION_BUSY,
    CODE_MISSION_NOT_ACTIVE,
    CODE_MISSION_NOT_FOUND,
    STATUS_ACTIONS,
)
from proofpilot.domain.material_adapters import MaterialParseError
from proofpilot.domain.models import Mission, Record
from proofpilot.domain.projections import (
    detail,
    detail_projection,
    record_dict,
    session_state,
    snapshot,
    validate_record_links,
    visible_records,
)
from proofpilot.domain.reporting import build
from proofpilot.domain.repository import owned, records_for, require_idle

_logger = logging.getLogger(__name__)

__all__ = [
    "learning_card",
    "command",
    "invalidate_derived",
    "remove_dependents",
    "CODE_MISSION_NOT_FOUND",
    "CODE_JOB_NOT_FOUND",
    "CODE_JOB_CANCELLED",
    "CODE_COMMAND_CONFLICT",
    "CODE_MISSION_NOT_ACTIVE",
    "CODE_MISSION_BUSY",
    "CODE_INVALID_TRANSITION",
    "CODE_ANSWER_CONFLICT",
    "CODE_CHALLENGE_ALREADY_SEEN",
    "STATUS_ACTIONS",
    "detail",
    "record_dict",
    "session_state",
    "validate_record_links",
    "owned",
    "records_for",
    "require_idle",
    "create",
    "list_missions",
    "update",
    "remove",
    "save_material",
    "save_material_failure",
    "cancel",
]


async def learning_card(db, mission_id: str, user_id: int, question_id: str) -> dict:
    """按任务内已作答且反馈可见的基础题读取当前审阅范围。"""
    mission = await owned(db, mission_id, user_id)
    records = visible_records([record_dict(row) for row in await records_for(db, mission.id)], mission.status)
    question = next((row for row in records if row["id"] == question_id and row["kind"] == "question"), None)
    answered = any(
        row["kind"] == "answer"
        and row["data"].get("question_id") == question_id
        and not row["data"].get("feedback_hidden")
        and row["data"].get("mode") != "practice"
        for row in records
    )
    if (
        question
        and question["data"].get("track") == "foundational"
        and answered
        and question["data"].get("mode") != "practice"
        and mission.mode != "practice"
    ):
        card = learning_cards.get_learning_card(question["data"].get("skill_id"))
        if card is not None:
            return card
    raise ResourceNotFoundError("学习卡不存在或尚不可用")


async def report(db, mission_id: str, user_id: int) -> dict:
    """授权后从同一批记录生成兼容详情和版本化报告。"""
    mission = await owned(db, mission_id, user_id)
    jobs, records, budget, exposed_sql_tasks = await snapshot(db, mission)
    value = detail_projection(mission, jobs, records, budget, exposed_sql_tasks=exposed_sql_tasks)
    value["limitations"] = [
        "代码存在不等于由本人独立完成",
        "模型提问不等于能力评价",
        "结构化题通过不等于工程实操通过",
        "少量复测不证明稳定的学习迁移收益",
    ]
    value["report"] = build(mission, records, budget, exposed_sql_tasks=exposed_sql_tasks)
    return value


async def create(db, user_id: int, values: dict) -> dict:
    """创建任务并保存用户主动提供的经历。"""
    experience = values.pop("experience", "")
    # 岗位在服务端解析：role_id 走新契约并钉住目录版本，旧文本按原样保留。
    values.update(resolve_role(values.pop("role_id", None), values.get("role")))
    mission = Mission(user_id=user_id, **values)
    db.add(mission)
    await db.flush()
    if experience:
        db.add(Record(mission_id=mission.id, kind="material", data={"name": "项目经历", "text": experience, "confirmed": False}))
    await db.flush()
    await db.commit()
    return await detail(db, mission)


async def list_missions(db, user_id: int) -> list[dict]:
    """只返回当前账户最近的一百个任务摘要。"""
    rows = (await db.scalars(select(Mission).where(Mission.user_id == user_id).order_by(Mission.updated_at.desc()).limit(100))).all()
    return [
        {
            "id": row.id,
            "title": row.title,
            "role": row.role,
            "status": row.status,
            "interview_date": row.interview_date,
            "daily_minutes": row.daily_minutes,
        }
        for row in rows
    ]


async def update(db, mission_id: str, user_id: int, values: dict) -> dict:
    """持锁更新任务设置，不重写已产生的模式事实。"""
    mission = await owned(db, mission_id, user_id, lock=True)
    if mission.status == "archived":
        raise StateConflictError("任务已归档，无法再调整目标", code=CODE_MISSION_NOT_ACTIVE)
    await require_idle(db, mission_id)
    role_id = values.pop("role_id", None)
    if (role_id and role_id != mission.role_id) or (mission.role_id and values.get("role") not in (None, mission.role)):
        # 已产生的题目与报告都建立在建任务时的岗位上，中途换岗位会让事实失去依据。
        raise StateConflictError("岗位不能在任务中途更换", code=CODE_ROLE_IMMUTABLE)
    for key, value in values.items():
        if value is None:
            # 未提供的字段保持原值；显式清空用空字符串表达。
            continue
        setattr(mission, key, value)
    mission.version += 1
    await db.flush()
    await db.commit()
    return await detail(db, mission)


async def remove(db, mission_id: str, user_id: int):
    """删除领域事实，运行中模型在下一检查点发现撤销并停止。"""
    from proofpilot.domain.memory_mirror import mark_mission_cleanup

    mission = await owned(db, mission_id, user_id, lock=True)
    from proofpilot.domain.repository_queue import revoke_jobs
    await revoke_jobs(db, mission.id)
    pending = await mark_mission_cleanup(db, user_id, mission_id)
    await db.delete(mission)
    await db.flush()
    await revocations.remember("mission", user_id, mission_id, mission_id)
    await db.commit()
    return pending


async def save_material(db, mission_id: str, user_id: int, parsed: dict) -> dict:
    """解析不持有行锁，保存前重新核对归属与生命周期。"""
    mission = await owned(db, mission_id, user_id, lock=True)
    if mission.status != "active":
        raise StateConflictError("请先继续准备，再上传材料")
    db.add(Record(mission_id=mission.id, kind="material", data=parsed))
    await db.flush()
    await db.commit()
    return await detail(db, mission)


async def save_material_failure(db, mission_id: str, user_id: int, name: str, error: MaterialParseError) -> None:
    """只保存任务内失败原因，不保存文件正文或解析器诊断细节。"""
    mission = await owned(db, mission_id, user_id, lock=True)
    if mission.status == "archived":
        # 解析完成时任务可能已归档；不向只读记录写入失败审计。
        _logger.warning("归档任务材料解析失败 code=%s", error.code)
        return
    db.add(
        Record(
            mission_id=mission_id,
            kind="material_parse_failure",
            data={"name": Path(name).name[:255], "code": error.code, "message": error.message, "retryable": error.retryable},
        )
    )
    await db.commit()


async def cancel(db, mission_id: str, user_id: int, job_id: str) -> dict:
    """确认作业属于当前用户任务后，交由持久作业系统取消。"""
    mission = await owned(db, mission_id, user_id)
    job = await db.get(BackgroundJobRecord, job_id)
    if not job or job.type != "proofpilot_action" or job.payload.get("mission_id") != mission_id:
        raise ResourceNotFoundError("操作不存在", code=CODE_JOB_NOT_FOUND)
    await BackgroundJobRepository().request_cancel(job_id)
    return await detail(db, mission)
