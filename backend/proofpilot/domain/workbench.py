"""登记实战挑战、调试代码并保存练习记录或面试结果。"""

import hashlib
import json
from difflib import unified_diff
from uuid import uuid4

from proofpilot.core.config import get_settings
from proofpilot.core.datetime import format_utc_datetime, utc_now
from proofpilot.core.errors import (
    InvalidOperationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    StateConflictError,
)
from proofpilot.domain import sandbox_runner, studio_interview
from proofpilot.domain import workbench_repository as store
from proofpilot.domain.models import Receipt, Record
from proofpilot.domain.repository import owned
from proofpilot.domain.workbench_tasks import CATALOG, LEGACY_TICKET_TASK, TICKET_TASK, public_case_indices, public_task


def tasks() -> list[dict]:
    """返回可用于工作台的普通 Python 实战题。"""
    return [
        public_task(task_id, task)
        for task_id, task in CATALOG.items()
        if task["kind"] == "python" and not task["independent_retest"]
    ]


async def library(db,user_id:int)->dict:
    return {"items":[{
      "mission_id":r["mission_id"],"challenge_id":r["challenge_id"],"task_id":r["task_id"],
      "title":CATALOG.get(r["task_id"],{}).get("title","旧版实战题"),
      "mode":r["mode"],"status":r["status"] or "open","passed":r["passed"],
      "assisted":bool(r["assisted"]),"updated":format_utc_datetime(r["updated"]),
    } for r in await store.personal_practice(db,user_id)]}


async def register(db, user_id: int, mission_id: str, context: dict) -> dict:
    """登记自主练习或引用真实记录的反馈复练。"""
    if context["entry_source"] not in {"home", "report"}:
        raise PermissionDeniedError("面试实战由面试官发起")
    if context["entry_source"] == "home":
        context = {field: context[field] for field in ("challenge_id", "entry_source", "task_id", "mode")}
    return await _register(db, user_id, mission_id, {**context, "mode_locked": context.get("mode_locked", False)})


async def register_interview_challenge(
    db,
    *,
    user_id: int,
    mission_id: str,
    challenge_id: str,
    task_id: str,
    interview_session_id: str,
    stage_id: str,
    mode: str,
    challenge_brief: str | None = None,
) -> dict:
    """保存面试服务的发题决定并提交事务，调用方随后发布挑战卡。"""
    return await _register(
        db,
        user_id,
        mission_id,
        {
            "challenge_id": challenge_id,
            "entry_source": "interview",
            "task_id": task_id,
            "mode": mode,
            "mode_locked": True,
            "interview_session_id": interview_session_id,
            "stage_id": stage_id,
            "challenge_brief": challenge_brief,
        },
    )


async def challenge(db, user_id: int, mission_id: str, challenge_id: str) -> dict:
    """从服务端恢复登记上下文和正式结果。"""
    await owned(db, mission_id, user_id)
    row = await load_challenge(db, mission_id, challenge_id)
    return await _challenge_view(db, row)


async def list_challenges(db, user_id: int, mission_id: str, session_id: str | None) -> list[dict]:
    """显示当前场次的挑战卡，或列出还可继续的自主练习。"""
    mission = await owned(db, mission_id, user_id)
    if session_id is None:
        if mission.status == "archived":
            return []
        return [await _challenge_view(db, row) for row in await store.open_home_challenges(db, mission_id)]
    if await store.interview_clock(db, mission_id, session_id) is None:
        raise ResourceNotFoundError("面试场次不存在")
    return [await _challenge_view(db, row) for row in await store.interview_challenges(db, mission_id, session_id)]


async def run(
    db,
    user_id: int,
    *,
    mission_id: str,
    challenge_id: str,
    mode: str | None,
    source: str,
    custom_cases: list[dict] | None = None,
) -> dict:
    """试跑当前源码，只返回候选人可见的沙盒摘要。"""
    mission = await owned(db, mission_id, user_id)
    row = await load_challenge(db, mission_id, challenge_id)
    effective_mode(row, mode)
    await require_open(db, mission, row)
    if custom_cases is not None:
        task = challenge_task(row)
        await db.rollback()
        return await _execute_custom(task, source, custom_cases)
    task = await _official_task(db, row, user_id)
    return await _execute_visible(task, source)


async def finish(
    db,
    user_id: int,
    *,
    mission_id: str,
    challenge_id: str,
    request_id: str,
    mode: str | None,
    source: str | None = None,
    accepted_proposal_ids: tuple[str, ...] = (),
    reason: str | None = None,
) -> dict:
    """提交最终源码或跳过，回放已保存的同键结果。"""
    status = "skipped" if source is None else "submitted"
    key = f"wb:req:{request_id}"

    # 提交先读取授权与回执，沙盒期间释放数据库连接和写锁。
    if source is not None:
        mission = await owned(db, mission_id, user_id)
        row = await load_challenge(db, mission_id, challenge_id)
        mode = effective_mode(row, mode)
        fingerprint = _finish_fingerprint(challenge_id, status, mode, source, accepted_proposal_ids, reason)
        replay = await _finish_replay(db, mission_id, key, fingerprint)
        if replay is not None:
            return replay
        await require_open(db, mission, row)
        await _accepted_proposals(db, row, accepted_proposal_ids)
        task = await _official_task(db, row, user_id)
        run_result = await _execute_visible(task, source)

    mission = await store.lock_mission_write(db, mission_id, user_id)
    row = await load_challenge(db, mission_id, challenge_id)
    mode = effective_mode(row, mode)
    fingerprint = _finish_fingerprint(challenge_id, status, mode, source, accepted_proposal_ids, reason)
    replay = await _finish_replay(db, mission_id, key, fingerprint)
    if replay is not None:
        return replay
    await require_open(db, mission, row, skipping=source is None)

    context = row.data["context"]
    proposals = await _accepted_proposals(db, row, accepted_proposal_ids)
    # 服务端确认是否提供过建议（含纯文字帮助），应用动作由编辑器单独记录。不能由客户端把协作改成独立成绩。
    provided = await store.proposal_count(db, mission_id, challenge_id)
    provided_advice = await store.advice_count(db, mission_id, challenge_id)
    assisted = bool(provided or provided_advice)
    data = {
        **{field: value for field, value in context.items() if field != "mode"},
        "source_channel": "workbench",
        "workbench_mode": mode,
        "request_id": request_id,
        "status": status,
        "ai_assisted": assisted,
        "provided_advice": provided_advice,
        "provided_proposals": provided,
        "applied_proposals": len(proposals),
    }
    if source is None:
        data.update(reason=reason, title=challenge_task(row)["title"])
    else:
        data.update(
            {
                **{field: task[field] for field in ("title", "skill", "family_id", "split", "difficulty")},
                **({"skill_id": task["skill_id"]} if "skill_id" in task else {}),
                "independent_retest": False,
                "hinted": assisted,
                "hint_level": int(assisted),
                "minutes": task["expected_minutes"],
                "source": source,
                "starter_diff": code_diff(task["starter"], source),
                "run_result": run_result,
                **run_result,
            }
        )
        if proposals:
            data["human_post_edit_diff"] = code_diff(proposals[-1]["source"], source)
            data["vibe_trace"] = [
                {field: proposal[field] for field in ("proposal_id", "provider_status", "summary", "unified_diff")}
                for proposal in proposals
            ]

    result = Record(mission_id=mission_id, request_id=key, kind="skip" if source is None else "attempt", data=data)
    if context.get("linked_turn"):
        await complete_interview(db, mission_id, context, result)
    db.add_all([result, Receipt(mission_id=mission_id, request_id=key, fingerprint=fingerprint)])
    await db.flush()
    row.data = {**row.data, "result_record_id": result.id}
    await db.commit()
    return await handback(db, result)


async def list_submissions(db, user_id: int, mission_id: str, **filters) -> list[dict]:
    """读回本任务中可用于回场和复盘的已保存结果。"""
    await owned(db, mission_id, user_id)
    return [await handback(db, row) for row in await store.submissions(db, mission_id, **filters)]


async def submission(db, user_id: int, mission_id: str, record_id: str) -> dict:
    """按任务和记录 ID 读取一份正式结果。"""
    await owned(db, mission_id, user_id)
    row = await store.by_id(db, mission_id, record_id)
    if row is None or row.kind not in {"attempt", "skip"} or row.data.get("source_channel") != "workbench":
        raise ResourceNotFoundError("实战结果不存在")
    return await handback(db, row)


async def load_challenge(db, mission_id: str, challenge_id: str):
    """读取任务范围内已登记的挑战。"""
    row = await store.by_request(db, mission_id, f"wb:ch:{challenge_id}")
    if row is None or row.kind != "event" or row.data.get("action") != "workbench_challenge":
        raise ResourceNotFoundError("实战挑战不存在")
    challenge_task(row)
    return row


def challenge_task(row) -> dict:
    """沿登记时保存的题库版本读取题目和判分规则。"""
    task_id = row.data["context"]["task_id"]
    if task_id == TICKET_TASK and "task_revision" not in row.data:
        return LEGACY_TICKET_TASK
    return row.data.get("frozen_task") or task_for(task_id)


def freeze_task(task: dict) -> dict:
    """将完整判题材料保存在服务端，公开结果只引用不可逆推用例的范围编号。"""
    return {
        **task,
        "task_version": digest(task),
        "generator_version": 1,
        "case_scope_id": uuid4().hex,
        "tests": sandbox_runner.official_cases(task),
    }


async def _official_task(db, row, user_id: int) -> dict:
    """旧题在任务锁下重新读取并补齐一次，执行判题前释放连接。"""
    task = challenge_task(row)
    mission_id = row.mission_id
    challenge_id = row.data["context"]["challenge_id"]
    await db.rollback()
    if "case_scope_id" in task:
        return task

    mission = await store.lock_mission_write(db, mission_id, user_id)
    row = await load_challenge(db, mission_id, challenge_id)
    await require_open(db, mission, row)
    task = challenge_task(row)
    if "case_scope_id" not in task:
        task = freeze_task(task)
        row.data = {**row.data, "task_revision": task.get("revision"), "frozen_task": task}
        await db.commit()
    else:
        await db.rollback()
    return task


def task_for(task_id: str) -> dict:
    """从真实题库拒绝独立认证复测或非 Python 题。"""
    task = CATALOG.get(task_id)
    if task is None:
        raise ResourceNotFoundError("实战题目不存在")
    if task["independent_retest"] or task["kind"] != "python":
        raise InvalidOperationError("工作台只接受普通 Python 实战题")
    return task


def effective_mode(row, mode: str | None) -> str:
    """以已登记模式为默认值，以服务端锁定策略裁决冲突。"""
    context = row.data["context"]
    if mode is not None and context["mode_locked"] and mode != context["mode"]:
        raise PermissionDeniedError("面试官已指定实战模式")
    return mode or context["mode"]


async def require_open(db, mission, row, *, skipping: bool = False) -> None:
    """仅自主练习可在正式提交后继续作答，跳过的挑战保持关闭。"""
    context = row.data["context"]
    result_id = row.data.get("result_record_id")
    if mission.status == "archived":
        raise StateConflictError("挑战已结束，请查看已保存结果", code="workbench_closed")
    if result_id:
        if skipping or context["entry_source"] != "home":
            raise StateConflictError("挑战已结束，请查看已保存结果", code="workbench_closed")
        previous = await store.by_id(db, mission.id, result_id)
        if previous is None or previous.kind != "attempt":
            raise StateConflictError("挑战已结束，请查看已保存结果", code="workbench_closed")
    await _require_active_interview(db, mission.id, context)


def digest(payload: dict) -> str:
    """对已校验请求生成稳定指纹。"""
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def code_diff(before: str, after: str) -> str:
    """生成工作区代码的标准补丁，保留末行换行变化。"""
    changes = unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True), "a/solution.py", "b/solution.py"
    )
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in changes)


async def handback(db, row) -> dict:
    """将持久记录装配为发起方消费的结果，旧提交推导 ACM 统计。"""
    data = {**row.data}
    data["mode"] = data.pop("workbench_mode")
    if row.kind == "attempt":
        saved = data.get("run_result") or {}
        fields = ("verdict", "passed_count", "total_count")
        if not all(field in data and field in saved for field in fields):
            updates = await _legacy_evaluation(db, row.mission_id, {**saved, **data})
            data.update(updates)
            data["run_result"] = {**saved, **updates}
    return {**data, "record_id": row.id, "created_at": format_utc_datetime(row.created_at)}


async def _legacy_evaluation(db, mission_id: str, summary: dict) -> dict:
    """优先还原已保存的统计，旧版提前失败时按登记版本补足未判分用例。"""
    execution = summary.get("execution", "completed")
    tests = summary.get("tests") or []
    hidden = summary.get("hidden_summary") or {}
    passed = sum(bool(case.get("passed")) for case in tests) + hidden.get("passed", 0)
    total = len(tests) + hidden.get("total", 0)
    updates = {}
    if execution != "completed" or not total or "total" not in hidden:
        challenge_row = await store.by_request(db, mission_id, f"wb:ch:{summary['challenge_id']}")
        if challenge_row:
            task = challenge_task(challenge_row)
            total = sandbox_runner.official_case_count(task)
            if execution != "completed":
                public = public_case_indices(task)
                updates["tests"] = _unrun_public_cases(task, public)
                updates["hidden_summary"] = {"total": total - len(public), "passed": 0}
    return {
        **updates,
        "verdict": summary.get("verdict") or _verdict(execution, summary.get("passed", False)),
        "passed_count": summary.get("passed_count", passed) if execution == "completed" else 0,
        "total_count": summary.get("total_count", total),
    }


def attach_interview(db, mission_id, clock):
    """与面试暂停事件在同一事务内登记题目，不要求前端重新发题。"""
    item = clock["challenge"]
    task = task_for(item["lab_id"])
    context = {"entry_source": "interview", "mission_id": mission_id, "challenge_id": item["id"],
               "task_id": item["lab_id"], "mode": item["mode"], "mode_locked": True,
               "interview_session_id": clock["session_id"], "stage_id": item["stage_id"],
               "linked_turn": item["turn_id"], "challenge_brief": item["goal"],
               "return_to": {"tab": "counterfactual", "anchor": item["turn_id"]}}
    if item.get("counts_in_session"):
        context.update(available_seconds=item["available_seconds"], opened_at=item["opened_at"])
    db.add(Record(mission_id=mission_id, request_id=f"wb:ch:{item['id']}", kind="event", data={
        "action": "workbench_challenge", "context": context, "task_revision": task.get("revision"),
        "frozen_task": freeze_task(task), "fingerprint": digest(context)}))


def return_question(data, mode):
    """只用实际提交的公开通过数和判定提问，不臆造隐藏用例细节。"""
    if data.get("execution") != "completed":
        reason = {"CE": "代码没有通过编译检查", "RE": "运行中出现异常",
                  "TLE": "执行超时了", "OLE": "程序的输出超出限制"}.get(data.get("verdict"), "这次执行没有完成")
        return f"{reason}。你会先怎么定位原因？"
    score = f"这次通过了{data['total_count']}项中的{data['passed_count']}项。"
    failed = next((case["name"] for case in data["tests"] if not case["passed"]), None)
    if failed:
        return f"{score}先看「{failed}」，你会从哪一步查起？"
    if not data["passed"]:
        return f"{score}还有未通过的隐藏用例。你会补一个什么输入来定位问题？"
    if data.get("ai_assisted"):
        if data.get("applied_proposals"):
            return f"{score}你会用哪个新输入检查采纳的那处改动？"
        if data.get("applied_proposals") == 0 and data.get("provided_proposals"):
            return f"{score}刚才的提案未采纳。你会怎样验证当前实现的边界？"
        if data.get("applied_proposals") == 0 and data.get("provided_proposals") == 0 and data.get("provided_advice"):
            return f"{score}看过文字建议后，你会另外补哪个例子来核对它？"
    return f"{score}还有哪种真实场景，刚才的测试没有覆盖？"


async def complete_interview(db, mission_id, context, result):
    """判题回执与恢复原场原题原子提交。"""
    clock = await store.interview_clock(db, mission_id, context["interview_session_id"])
    active = clock.get("challenge") or {}
    if active.get("id") != context["challenge_id"] or active.get("turn_id") != context["linked_turn"]:
        raise StateConflictError("面试已经离开此题，请返回查看记录")
    now = utc_now()
    updated = studio_interview.change_clock(clock, "resume", None, now)
    if result.kind == "skip":
        updated["left_turn_id"] = active["turn_id"]
    else:
        result.id = uuid4().hex
        data = result.data
        checks = [{"name": t["name"], "passed": t["passed"]} for t in data.get("tests", []) if not t.get("not_run")]
        question = return_question(data, active["mode"])
        data.update(challenge_turn_id=active["turn_id"], challenge_id=active["id"], challenge_receipt={
            **{key: data[key] for key in ("challenge_id", "task_version", "case_scope_id", "source_sha256", "run_id")},
            "attempt_id": result.id, "session_id": clock["session_id"], "question": question, "mode": active["mode"], "hinted": data["hinted"],
            "practice_seconds": max(0, int(updated["elapsed_seconds"] - clock["elapsed_seconds"])),
            "observations": checks[:6], "source_excerpt": data["source"][:700], "suite_passed": data.get("passed") if data.get("execution")=="completed" else None,
            "passed_count": data.get("passed_count"), "total_count": data.get("total_count"),
            "hidden_summary": data.get("hidden_summary"), "verdict": data.get("verdict")})
    db.add(Record(mission_id=mission_id, request_id=f"studio-interview:{updated['revision']}",
                  kind="event", data=updated))


async def _register(db, user_id: int, mission_id: str, context: dict) -> dict:
    """在任务写锁下核验来源并登记挑战。"""
    task = task_for(context["task_id"])
    source = context["entry_source"]
    context = {key: value for key, value in context.items() if value is not None}
    context["mission_id"] = mission_id
    if source == "report":
        context.setdefault("source_report_id", mission_id)
    anchor = context.get("source_feedback_id")
    if not anchor and context.get("source_turn_id"):
        anchor = f"turn-{context['source_turn_id']}"
    elif not anchor and context.get("parent_attempt_id"):
        anchor = f"attempt-{context['parent_attempt_id']}"
    context["return_to"] = {
        "home": {"tab": "workbench"},
        "report": {"tab": "report", "anchor": anchor},
        "interview": {"tab": "counterfactual", "anchor": context["challenge_id"]},
    }[source]
    fingerprint = digest(context)
    key = f"wb:ch:{context['challenge_id']}"
    mission = await store.lock_mission_write(db, mission_id, user_id)
    existing = await store.by_request(db, mission_id, key)
    if existing is not None:
        if existing.data.get("fingerprint") != fingerprint:
            raise StateConflictError("挑战编号已用于不同的发题内容")
        return await _challenge_view(db, existing)
    if mission.status == "archived":
        raise StateConflictError("已归档任务不可登记挑战")
    if source == "report":
        await _require_report_source(db, mission_id, context)
    await _require_active_interview(db, mission_id, context)
    row = Record(
        mission_id=mission_id,
        kind="event",
        request_id=key,
        data={
            "action": "workbench_challenge",
            "context": context,
            "task_revision": task.get("revision"),
            "frozen_task": freeze_task(task),
            "fingerprint": fingerprint,
        },
    )
    db.add(row)
    await db.commit()
    return await _challenge_view(db, row)


async def vibe_quota(db, mission_id: str, challenge_id: str) -> dict[str, int]:
    """读取当前挑战的在线提示额度，独立于 token 结算和提案采纳数。"""
    limit = get_settings().vibe_prompt_limit
    used = await store.online_prompt_count(db, mission_id, challenge_id)
    return {"limit": limit, "used": used, "remaining": max(0, limit - used)}


async def _challenge_view(db, row) -> dict:
    """组合公开题面和权威终态。"""
    context = row.data["context"]
    result_id = row.data.get("result_record_id")
    result = await store.by_id(db, row.mission_id, result_id) if result_id else None
    task = challenge_task(row)
    return {
        **context,
        **{key: task[key] for key in ("task_version", "case_scope_id") if key in task},
        "created_at": format_utc_datetime(row.created_at),
        **({"server_time": format_utc_datetime(utc_now())} if context.get("opened_at") else {}),
        "task": public_task(context["task_id"], task),
        "vibe_quota": await vibe_quota(db, row.mission_id, context["challenge_id"]),
        "result": await handback(db, result) if result else None,
    }


async def _require_report_source(db, mission_id: str, context: dict) -> None:
    """分别沿任务范围核验原提交和原回答。"""
    parent = context.get("parent_attempt_id")
    turn = context.get("source_turn_id")
    if not parent and not turn:
        raise InvalidOperationError("复练需要关联原作答或面试回答")
    for record_id, kinds in ((parent, {"attempt"}), (turn, {"answer", "counterfactual_turn", "reference_eval"})):
        if record_id:
            row = await store.by_id(db, mission_id, record_id)
            if row is None or row.kind not in kinds:
                raise ResourceNotFoundError("复练来源不存在")


async def _require_active_interview(db, mission_id: str, context: dict) -> None:
    """精确核验挑战所属场次仍允许作答。"""
    if context["entry_source"] != "interview":
        return
    clock = await store.interview_clock(db, mission_id, context["interview_session_id"])
    if clock is None:
        raise ResourceNotFoundError("面试场次不存在")
    if context.get("linked_turn") and (clock.get("challenge") or {}).get("id") != context["challenge_id"]:
        raise StateConflictError("本场已离开这道题")
    if clock["status"] not in {"running", "paused"}:
        raise StateConflictError("本场面试已结束")


async def _accepted_proposals(db, row, ids: tuple[str, ...]) -> list[dict]:
    """按采纳顺序取回服务端提案，拒绝相邻挑战的提案。"""
    proposals = []
    for proposal_id in dict.fromkeys(ids):
        proposal = await store.by_request(db, row.mission_id, f"wb:prop:{proposal_id}")
        if (
            proposal is None
            or proposal.data.get("action") != "workbench_proposal"
            or (proposal.data["challenge_id"] != row.data["context"]["challenge_id"])
        ):
            raise ResourceNotFoundError("当前挑战的编码提案不存在")
        proposals.append(proposal.data["proposal"])
    return proposals


def _finish_fingerprint(challenge_id, status, mode, source, accepted_proposal_ids, reason):
    """将终结操作参数规范化为幂等指纹。"""
    return digest(
        {
            "challenge_id": challenge_id,
            "status": status,
            "mode": mode,
            "source": source,
            "accepted_proposal_ids": accepted_proposal_ids,
            "reason": reason,
        }
    )


async def _finish_replay(db, mission_id: str, key: str, fingerprint: str) -> dict | None:
    """同键同内容时读回原终态。"""
    receipt = await store.receipt(db, mission_id, key)
    if receipt is None:
        return None
    if receipt.fingerprint != fingerprint:
        raise StateConflictError("请求编号已用于不同内容")
    row = await store.by_request(db, mission_id, key)
    if row is None or row.kind not in {"attempt", "skip"}:
        raise StateConflictError("请求编号已用于其他操作")
    return await handback(db, row)


async def _execute_visible(task: dict, source: str) -> dict:
    """返回官方判定、公开用例明细与隐藏用例统计。"""
    public = public_case_indices(task)
    result = await sandbox_runner.execute({**task, "workbench": True, "public_indices": sorted(public)}, source)
    total = sandbox_runner.official_case_count(task)
    tests = result["tests"]
    visible = [
        {key: test[key] for key in ("name", "passed", "actual_preview", "expected_preview") if key in test}
        for i, test in enumerate(tests) if i in public
    ]
    if result["execution"] != "completed":
        visible = _unrun_public_cases(task, public)
    return {
        "run_id": uuid4().hex,
        "task_version": task["task_version"],
        "case_scope_id": task["case_scope_id"],
        "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "passed": result["passed"],
        "execution": result["execution"],
        "feedback": result["feedback"],
        "verdict": _verdict(result["execution"], result["passed"]),
        "passed_count": sum(test["passed"] for test in tests),
        "total_count": total,
        "tests": visible,
        "hidden_summary": {
            "total": total - len(public),
            "passed": sum(test["passed"] for i, test in enumerate(tests) if i not in public),
        },
    }


def custom_output_failure(result: dict) -> dict:
    """在结果无法编码为 HTTP JSON 时返回同一输出失败判定。"""
    return {
        **result,
        "execution": "invalid_output",
        "verdict": "OLE",
        "feedback": "输出超限或无法序列化",
        "passed": False,
        "passed_count": 0,
        "custom_results": [],
    }


def _unrun_public_cases(task: dict, indices: set[int]) -> list[dict]:
    """失败时列出尚未判分的公开样例，保持用例总数口径一致。"""
    return [{"name": task["tests"][i]["name"], "passed": False, "not_run": True} for i in sorted(indices)]


async def _execute_custom(task: dict, source: str, cases: list[dict]) -> dict:
    """只传自定义输入到沙盒，按可选期望值核对结果。"""
    required = sandbox_runner.required_arity(task)
    for index, case in enumerate(cases, 1):
        actual = len(case["input"])
        if actual != required:
            raise InvalidOperationError(f"第 {index} 条样例需要 {required} 个参数，当前提供 {actual} 个。")

    execution = await sandbox_runner.execute({**task, "tests": cases, "workbench": True, "custom": True}, source)
    total = sum("expected" in case for case in cases)
    outcome = {
        "custom": True,
        "execution": execution["execution"],
        "feedback": execution["feedback"],
        "total_count": total,
        "tests": [],
        "hidden_summary": {"total": 0, "passed": 0},
    }
    results = []
    if execution["execution"] == "completed":
        try:
            results = [
                _custom_case_result(case, actual) for case, actual in zip(cases, execution["actual"], strict=True)
            ]
        except (RecursionError, ValueError):
            return custom_output_failure(outcome)

    passed_count = sum(result["passed"] is True for result in results)
    completed = execution["execution"] == "completed"
    passed = completed and total > 0 and passed_count == total
    return {
        **outcome,
        "passed": passed,
        "verdict": "OK" if completed and not total else _verdict(execution["execution"], passed),
        "passed_count": passed_count,
        "custom_results": results,
    }


def _custom_case_result(case: dict, actual) -> dict:
    """按原始值比对自定义样例，再裁剪候选人可见的预览。"""
    has_expected = "expected" in case
    result = {
        "name": case["name"],
        "input": case["input"],
        "actual": actual,
        "has_expected": has_expected,
        "passed": None,
    }
    if has_expected:
        result.update(expected=case["expected"], passed=sandbox_runner.output_matches(actual, case["expected"]))
    preview = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False, separators=(",", ":"))
    if len(preview) > 2000:
        result.update(actual=preview[:2000], actual_truncated=True)
    return result


def _verdict(execution: str, passed: bool) -> str:
    """把执行器结论映射为工作台判定。"""
    if execution == "completed":
        return "AC" if passed else "WA"
    return {"invalid_source": "CE", "timeout": "TLE", "error": "RE", "invalid_output": "OLE"}[execution]
