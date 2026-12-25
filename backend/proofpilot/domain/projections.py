"""任务只读投影：持久事实统一生成会话、计划与来源关系。"""

import copy

from sqlalchemy import select

from proofpilot.core.jobs import BackgroundJobRecord
from proofpilot.domain import budget as budget_ledger
from proofpilot.domain import roles, sources
from proofpilot.domain.comparison import comparison_options
from proofpilot.domain.challenges import RETEST_SCOPE_NOTE, TASKS, catalog, feedback_exposure
from proofpilot.domain.contracts import assessment_text_items, assessment_text_value, disputed_question_ids, interview_state, jd_skill_links, superseded_assessment_job_ids
from proofpilot.domain.models import RECORD_KINDS
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import observed_task_ids, project_portfolio
from proofpilot.domain.repository import previously_issued_tasks, records_for


def record_dict(row) -> dict:
    """向前端提供事实与时间，不推断能力分数。"""
    data = row.data
    if row.kind == "assessment":
        data = {
            **data,
            "summary": assessment_text_value(data.get("summary")),
            "strengths": assessment_text_items(data.get("strengths")),
            "gaps": assessment_text_items(data.get("gaps")),
            "next_step": assessment_text_value(data.get("next_step")),
            "uncertainty": assessment_text_value(data.get("uncertainty")),
        }
    return {"id": row.id, "kind": row.kind, "data": data, "created_at": row.created_at.isoformat()}


async def detail(db, mission) -> dict:
    """任务详情与行动建议使用同一批持久化事实。"""
    jobs, records, budget, exposed_sql_tasks = await snapshot(db, mission)
    return detail_projection(mission, jobs, records, budget, exposed_sql_tasks=exposed_sql_tasks)


async def snapshot(db, mission):
    """一次读取报告和详情共用的持久事实。"""
    jobs = [
        job.to_observation_dict(include_result=False)
        for job in (
            await db.scalars(
                select(BackgroundJobRecord).where(
                    BackgroundJobRecord.type == "proofpilot_action", BackgroundJobRecord.payload["mission_id"].as_string() == mission.id
                )
            )
        ).all()
    ]
    # 先读作业再读结果，避免一次 READ COMMITTED 响应出现 success 与提交前记录的组合。
    from proofpilot.domain import casefile

    records = [record_dict(row) for row in await casefile.left_standing(db, mission.id, await records_for(db, mission.id))]
    budget = await budget_ledger.view(db, mission)
    return jobs, records, budget, await previously_issued_tasks(db, mission)


def detail_projection(mission, jobs, records, budget, *, exposed_sql_tasks=()) -> dict:
    """从共用事实生成现有详情契约。"""
    available_exposures = set(exposed_sql_tasks) | observed_task_ids(records)
    records = attach_source_contracts(visible_records(records, mission.status))
    superseded_jobs = superseded_assessment_job_ids(records)
    jobs = [{**job, "superseded": job["id"] in superseded_jobs} for job in jobs]
    disputed = disputed_question_ids(records)
    disputed_answers = {row["id"] for row in records if row["kind"] == "answer" and row["data"].get("question_id") in disputed}
    records = [
        {**row, "data": {"target_id": row["data"].get("target_id"), "mode": row["data"].get("mode"), "invalidated_by_dispute": True, "summary": "题目存在用户质疑，原模型核对暂不采信。", "verdict": None, "strengths": [], "gaps": [], "next_step": None, "uncertainty": None, "evidence_ids": []}}
        if row["kind"] == "assessment" and row["data"].get("target_id") in disputed_answers else row
        for row in records
    ]
    history_ids = {row["data"].get("task_id") for row in records if row["kind"] == "attempt"}
    role_id = getattr(mission, "role_id", None)
    families = roles.task_families(role_id, getattr(mission, "profile_revision", None))
    return {
        "id": mission.id,
        "title": mission.title,
        "role": mission.role,
        "role_profile": role_view(mission),
        "comparison_options": comparison_options(records),
        "challenges": [
            task
            for task in catalog(role_id)
            if roles.task_in_scope(TASKS[task["id"]], role_id, families, getattr(mission, "profile_revision", None))
        ],
        "historical_challenges": catalog(task_ids=history_ids),
        "retest_scope_note": RETEST_SCOPE_NOTE,
        "jd": mission.jd,
        "jd_skill_links": jd_skill_links(
            mission.jd,
            mission.role,
            role_id=getattr(mission, "role_id", None),
            profile_revision=getattr(mission, "profile_revision", None),
        ),
        "interview_date": mission.interview_date,
        "daily_minutes": mission.daily_minutes,
        "mode": mission.mode,
        "status": mission.status,
        "version": mission.version,
        "records": records,
        "jobs": jobs,
        "session_state": session_state(records),
        "record_problems": validate_record_links(records),
        "plan": recommend(mission, records, budget=budget, exposed_sql_tasks=exposed_sql_tasks),
        "portfolio": project_portfolio([row for row in records if not row["data"].get("feedback_hidden") and not row["data"].get("invalidated_by_dispute")], exposed_sql_tasks=available_exposures),
    }


def role_view(mission) -> dict | None:
    """岗位投影：按任务钉住的目录版本读取，旧任务返回 None 按旧文本读取。

    三种降级不能混为一谈：

    - ``retired``：岗位已从当前目录移除，且任何历史快照里也没有它；
    - ``unresolved``：岗位还在，但任务钉住的版本已无快照，历史内容无法还原；
    - 正常：给出该版本自己的标题、技能与状态。

    ``unresolved`` 时**不返回当前目录内容**——把新内容贴上旧版本号，比明确说
    「读不到」更糟。
    """
    role_id = getattr(mission, "role_id", None)
    if not role_id:
        return None
    revision = getattr(mission, "profile_revision", None)
    profile = roles.public_profile_at(role_id, revision)
    if profile is not None:
        return profile
    if not roles.known_in_any_version(role_id):
        return {
            "role_id": role_id,
            "profile_revision": revision,
            "title": mission.role,
            "status": "retired",
            "content_ready": False,
            "summary": "岗位目录中已无此条目，保留建任务时的文本，不推断当前能力。",
            "languages": [],
            "families": [],
            "skills": [],
        }
    return {
        "role_id": role_id,
        "profile_revision": revision,
        "title": mission.role,
        "status": "unresolved",
        "content_ready": False,
        "summary": "任务钉住的目录版本已无快照，无法还原当时的技能与语言；不使用当前目录内容代替。",
        "languages": [],
        "families": [],
        "skills": [],
    }


def attach_source_contracts(records: list[dict]) -> list[dict]:
    """给来源记录附上契约视图，不改它自己的 ``data``。

    旧记录没有来源字段，视图里审校状态是 ``legacy`` 且不入目录；已经发生的
    历史证据照原样展示，只是不再声称「已审核」。
    """
    result = []
    for record in records:
        if record["kind"] == "source":
            record = {**record, "source": sources.public_source(record["data"])}
        result.append(record)
    return result


def source_contracts(records: list[dict]) -> list[dict]:
    """汇总本任务各来源的契约视图，按来源记录顺序返回，供报告与下游直读。"""
    return [{"id": record["id"], **sources.public_source(record["data"])} for record in records if record["kind"] == "source"]


def visible_records(records: list[dict], status: str) -> list[dict]:
    """未结束实战及岗位专属复测只返回作答回执，结束后回顾反馈。"""
    if status in {"completed", "archived"}:
        return records
    visible = []
    for record in records:
        data = record["data"]
        task = TASKS.get(data.get("task_id")) if record["kind"] == "attempt" else None
        delayed = task and task.get("role_ids") and feedback_exposure(task) == "after_mission"
        if data.get("mode") != "practice" and not delayed:
            visible.append(record)
            continue
        if record["kind"] == "assessment":
            continue
        if record["kind"] == "attempt":
            record = copy.deepcopy(record)
            record["data"] = {
                key: value
                for key, value in data.items()
                if key
                in {"task_id", "source", "answer", "skill", "phase", "mode", "assisted", "minutes", "scope", "retry_without_measurement"}
            }
            record["data"]["feedback_hidden"] = True
        visible.append(record)
    return visible


def session_state(records) -> str:
    """从记录投影推导面试会话状态；判定由 contracts.interview_state 统一拥有，刷新后同源恢复。"""
    return interview_state(records)


def validate_record_links(records) -> list[str]:
    """检查会话记录之间的引用是否闭合，返回可读的问题清单。

    只读投影、不修改数据：脏数据要显式暴露给报告与页面，而不是被静默修正。
    """
    problems: list[str] = []
    by_id = {row["id"]: row for row in records}
    for row in records:
        kind = row["kind"]
        data = row["data"]
        if kind not in RECORD_KINDS:
            problems.append(f"未知记录类型：{kind}")
        if kind in {"answer", "skip"}:
            target = by_id.get(data.get("question_id"))
            if target is None or target["kind"] != "question":
                label = "回答" if kind == "answer" else "跳过"
                problems.append(f"{label} {row['id']} 未指向本任务的问题")
        elif kind == "assessment":
            target = by_id.get(data.get("target_id"))
            if target is None or target["kind"] not in {"answer", "claim"}:
                problems.append(f"评估 {row['id']} 未指向回答或主张")
        elif kind == "attempt" and data.get("task_id") not in TASKS:
            problems.append(f"作答 {row['id']} 的题目不在题库内")
        elif kind == "evidence":
            if data.get("source_id") not in by_id:
                problems.append(f"证据 {row['id']} 未指向来源快照")
    return problems
