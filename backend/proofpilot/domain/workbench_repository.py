"""挑战、回执与面试场次的任务内查询。"""

from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import aliased

from proofpilot.domain.models import Mission, Receipt, Record
from proofpilot.domain.repository import owned


async def lock_mission_write(db, mission_id: str, user_id: int):
    """先拿写锁再读状态，面试结束和工作台终结沿相同顺序执行。"""
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(text("BEGIN IMMEDIATE"))
    return await owned(db, mission_id, user_id, lock=True)


async def by_request(db, mission_id: str, key: str):
    """按任务及唯一请求键读取事件或结果。"""
    return await db.scalar(select(Record).filter_by(mission_id=mission_id, request_id=key))


async def receipt(db, mission_id: str, key: str):
    """读取已消费的任务内请求键。"""
    return await db.scalar(select(Receipt).filter_by(mission_id=mission_id, request_id=key))


async def by_id(db, mission_id: str, record_id: str):
    """按任务读取来源记录。"""
    return await db.scalar(select(Record).filter_by(mission_id=mission_id, id=record_id))


async def interview_clock(db, mission_id: str, session_id: str):
    """按目标场次读取最新面试快照。"""
    query = (
        select(Record.data)
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "studio_interview",
            Record.data["session_id"].as_string() == session_id,
        )
    )
    return await db.scalar(query.order_by(Record.data["revision"].as_integer().desc()).limit(1))


async def online_prompt_count(db, mission_id: str, challenge_id: str) -> int:
    """进行中先占位，结束后只计真正交付的在线文字建议或可用提案。"""
    data = Record.data
    return int(
        await db.scalar(
            select(func.count()).select_from(Record).where(
                Record.mission_id == mission_id,
                Record.kind == "event",
                data["action"].as_string() == "workbench_proposal_request",
                data["challenge_id"].as_string() == challenge_id,
                (data["status"].as_string() == "in_progress")
                | and_(
                    data["result"]["provider_status"].as_string() == "llm_live",
                    data["status"].as_string().in_(("advised", "proposed")),
                ),
            )
        )
        or 0
    )


async def proposal_count(db, mission_id: str, challenge_id: str) -> int:
    """仅统计在本次提交前已产生的可用代码。失败、超时和其他挑战不计入。"""
    query = (
        select(func.count(Record.id))
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "workbench_proposal",
            Record.data["challenge_id"].as_string() == challenge_id,
        )
    )
    return int(await db.scalar(query) or 0)


async def advice_count(db, mission_id: str, challenge_id: str) -> int:
    """统计已提供给候选人的纯文字帮助，不计入代码提案或已应用数。"""
    query = (
        select(func.count(Record.id))
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "workbench_advice",
            Record.data["challenge_id"].as_string() == challenge_id,
        )
    )
    return int(await db.scalar(query) or 0)


async def unsettled_proposals(db, mission_id: str, now: str, *, refresh=False):
    """按任务查找已过租约的模型提案。"""
    query = (
        select(Record)
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "workbench_proposal_request",
            Record.data["status"].as_string() == "in_progress",
            Record.data["lease_expires_at"].as_string() <= now,
        )
    )
    if refresh:
        query = query.execution_options(populate_existing=True)
    return list(await db.scalars(query))


async def personal_practice(db, user_id: int):
    """跨投递读取本人的自主练习。只投影列表所需的题目与状态，不传代码或内部样例。"""
    done = aliased(Record)
    context = Record.data["context"]
    stamp = func.coalesce(done.created_at, Record.created_at)
    query = (
        select(
            Record.mission_id,
            context["challenge_id"].as_string().label("challenge_id"),
            context["task_id"].as_string().label("task_id"),
            func.coalesce(done.data["workbench_mode"].as_string(), context["mode"].as_string()).label("mode"),
            done.data["status"].as_string().label("status"),
            done.data["passed"].as_boolean().label("passed"),
            done.data["ai_assisted"].as_boolean().label("assisted"),
            stamp.label("updated"),
        )
        .join(Mission, Mission.id == Record.mission_id)
        .outerjoin(
            done,
            and_(
                done.id == Record.data["result_record_id"].as_string(),
                done.mission_id == Record.mission_id,
                done.kind.in_(("attempt", "skip")),
            ),
        )
        .where(
            Mission.user_id == user_id,
            Mission.status != "archived",
            Record.kind == "event",
            Record.data["action"].as_string() == "workbench_challenge",
            context["entry_source"].as_string() == "home",
        )
        .order_by(stamp.desc(), Record.id.desc())
    )
    return (await db.execute(query)).mappings().all()


async def open_home_challenges(db, mission_id: str):
    """恢复未提交或可重交的自主练习，跳过的挑战不再开放。"""
    submitted = select(Record.id).filter_by(mission_id=mission_id, kind="attempt")
    query = (
        select(Record)
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "workbench_challenge",
            Record.data["context"]["entry_source"].as_string() == "home",
            Record.data["result_record_id"].as_string().is_(None)
            | Record.data["result_record_id"].as_string().in_(submitted),
        )
    )
    return list(await db.scalars(query.order_by(Record.created_at.desc(), Record.id.desc())))


async def interview_challenges(db, mission_id: str, session_id: str):
    """只读回目标场面试官已经登记的挑战。"""
    query = (
        select(Record)
        .filter_by(mission_id=mission_id, kind="event")
        .where(
            Record.data["action"].as_string() == "workbench_challenge",
            Record.data["context"]["interview_session_id"].as_string() == session_id,
        )
    )
    return list(await db.scalars(query.order_by(Record.created_at, Record.id)))


async def submissions(db, mission_id: str, **filters):
    """读取工作台终态，支持原场、挑战定位及复练来源索引。"""
    query = (
        select(Record)
        .filter_by(mission_id=mission_id)
        .where(
            Record.kind.in_(("attempt", "skip")),
            Record.data["source_channel"].as_string() == "workbench",
        )
    )
    for field, value in filters.items():
        if value is not None:
            query = query.where(Record.data[field].as_string() == value)
    return list(await db.scalars(query.order_by(Record.created_at.desc(), Record.id.desc())))
