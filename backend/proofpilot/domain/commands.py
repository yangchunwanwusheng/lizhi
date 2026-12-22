"""求职任务用例；授权、幂等、预算和事务集中在这里。"""

import copy
import hashlib
import json
from uuid import uuid4

from sqlalchemy import select

from proofpilot.core.errors import InvalidInputError, ResourceNotFoundError, StateConflictError
from proofpilot.core.jobs import BackgroundJobRecord, dispatch_job, register_job_in_session
from proofpilot.domain import budget as budget_ledger
from proofpilot.domain import material_lineage, revocations, roles, sources
from proofpilot.domain.agent_content import FOUNDATIONAL_QUESTIONS, foundational_reference
from proofpilot.domain.challenges import TASKS, grade
from proofpilot.domain.comparison import comparison_evidence
from proofpilot.domain.contracts import (
    RESOLVED_QUESTION_KINDS,
    disputed_question_ids,
    superseded_assessment_job_ids,
    validate_command,
)
from proofpilot.domain.errors import (
    CODE_ANSWER_CONFLICT,
    CODE_CHALLENGE_ALREADY_SEEN,
    CODE_COMMAND_CONFLICT,
    CODE_INVALID_TRANSITION,
    CODE_MISSION_BUSY,
    CODE_MISSION_NOT_ACTIVE,
    CODE_SOURCE_REVIEW_CONFLICT,
    STATUS_ACTIONS,
)
from proofpilot.domain.evidence import repository_identity
from proofpilot.domain.materials import extract_claims
from proofpilot.domain.models import Receipt, Record, can_transition
from proofpilot.domain.policy import recommend
from proofpilot.domain.projections import detail, record_dict
from proofpilot.domain.repository import (
    lock_challenge_issue,
    owned,
    owned_source,
    previously_issued_tasks,
    records_for,
    require_idle,
)


async def remove_dependents(db, rows, removed: set[str], *, drop_actions: bool = True):
    """沿来源和问答引用删除，保留无关材料与不含正文的消费记录。

    ``drop_actions`` 为真时（任务制“删除来源”的既有做法）还会清除整场的历史作业记录；
    只删一条记录及其引用链、要保留作业历史时传 ``False``。
    """
    changed = True
    while changed:
        changed = False
        for row in rows:
            references = set(row.data.get("evidence_ids", []))
            references.update(row.data.get("claim_ids", []))
            references.update(row.data.get("context_ids", []))
            references.update(
                row.data.get(key) for key in ("material_id", "source_id", "question_id", "answer_id", "claim_id", "target_id")
            )
            if row.id not in removed and references.intersection(removed):
                removed.add(row.id)
                changed = True
    for row in rows:
        if row.id in removed or (drop_actions and row.kind == "action"):
            await db.delete(row)


async def withdraw_source(db, mission, rows, key):
    from proofpilot.domain.repository_queue import revoke_jobs

    await revoke_jobs(db, mission.id)
    versions = material_lineage.direct_versions(rows, {key})
    invalidated = await material_lineage.withdraw(db, mission, rows, versions, source_ids={key}) if versions else []
    await remove_dependents(db, rows, {key})
    return invalidated


async def command(db, mission_id: str, user_id: int, action: str, payload: dict, request_id: str) -> dict:
    """串行校验一次用户操作，重复请求返回原结果。"""
    validate_command(action, payload)
    mission = await owned(db, mission_id, user_id, lock=True)
    prior = await db.scalar(select(Receipt).where(Receipt.mission_id == mission_id, Receipt.request_id == request_id))
    fingerprint = hashlib.sha256(
        json.dumps({"action": action, "payload": payload}, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if prior:
        if prior.fingerprint != fingerprint:
            raise StateConflictError("此操作已提交不同内容，请刷新后重试", code=CODE_COMMAND_CONFLICT)
        return await detail(db, mission)
    rows = await records_for(db, mission_id)
    records = [record_dict(row) for row in rows]
    by_id = {row.id: row for row in rows}
    plan = recommend(mission, records, budget=await budget_ledger.view(db, mission))
    data = {}
    kind = "event"
    invalidated = None
    job = None
    # 状态命令由 MISSION_TRANSITIONS 统一裁决，其余写操作仍要求任务处于准备中。
    if action not in STATUS_ACTIONS and mission.status != "active" and action != "delete_record":
        raise StateConflictError("请先继续准备，再提交新的操作", code=CODE_MISSION_NOT_ACTIVE)
    if action in {"pause", "resume", "archive", "finish"}:
        await require_idle(db, mission_id)
        target = {"pause": "paused", "resume": "active", "archive": "archived", "finish": "completed"}[action]
        if not can_transition(mission.status, target):
            raise StateConflictError("当前状态不允许这个操作", code=CODE_INVALID_TRANSITION)
        mission.status = target
    elif action == "add_material":
        text = payload.get("text", "")
        if not isinstance(text, str) or not 10 <= len(text.strip()) <= 60000:
            raise InvalidInputError("请粘贴 10–60000 字的项目经历或补充材料")
        kind = "material"
        data.update({"name": "补充项目经历", "text": text.strip(), "confirmed": False})
    elif action == "confirm_material":
        row = by_id.get(payload.get("record_id"))
        if not row or row.kind != "material":
            raise ResourceNotFoundError("材料不存在")
        text = payload["text"].strip()
        if not 10 <= len(text) <= 60000:
            raise InvalidInputError("请保留 10–60000 字的材料内容")
        material = dict(row.data)
        # parser、hash 和 segments 绑定原始 source_text，不能随确认正文的修订改变含义。
        if "segments" in material and "source_text" not in material:
            material["source_text"] = material["text"]
        row.data = {**material, "text": text, "confirmed": True}
        invalidate_derived(mission)
        # 重复确认前删除仅由这份材料派生的待核验主张。
        await remove_dependents(db, rows, {old.id for old in rows if old.kind == "claim" and old.data.get("material_id") == row.id})
        for claim in extract_claims(text):
            db.add(Record(mission_id=mission_id, kind="claim", data={"text": claim, "material_id": row.id, "status": "declared"}))
    elif action == "delete_record":
        invalidate_derived(mission)
        # 归属判定与类型校验都在查询里完成，跨任务/跨用户拿不到任何差异信息。
        row = await owned_source(db, mission, payload.get("record_id", ""))
        invalidated = await withdraw_source(db, mission, rows, row.id)
        data = {"message": "来源及相关问答已清除"}
    elif action == "confirm_source":
        # 来源审核的最小确认入口：draft → reviewed，之后它的证据才能支撑
        # supported/contradicted。完整审核流程（谁审、审什么、多人复核）仍属后续。
        row = await owned_source(db, mission, payload.get("record_id", ""))
        if row.kind != "source":
            raise InvalidInputError("只能确认来源记录", code=CODE_SOURCE_REVIEW_CONFLICT)
        state = sources.review_state(row.data)
        if state == "rejected":
            raise StateConflictError("已驳回的来源不能确认", code=CODE_SOURCE_REVIEW_CONFLICT)
        if state in {"reviewed", sources.LEGACY_STATE}:
            # 幂等：已确认与契约前来源都无需再改状态。
            data = {"message": "来源已可支撑核对，无需再次确认"}
        else:
            # 确认只改审核状态，不改内容，因此不推进 material_revision：
            # 正在进行的作业不会因为「刚点了确认」而失效。
            row.data = {**row.data, "review_status": "reviewed"}
            kind = "event"
            data.update({"action": "confirm_source", "source_id": row.id})
    elif action == "dispute_question":
        question = by_id.get(payload["question_id"])
        text = payload["text"].strip()
        if not question or question.kind != "question" or not 1 <= len(text) <= 10000:
            raise InvalidInputError("请选择本任务的问题并说明质疑")
        active = (
            await db.scalars(
                select(BackgroundJobRecord).where(
                    BackgroundJobRecord.type == "proofpilot_action",
                    BackgroundJobRecord.payload["mission_id"].as_string() == mission_id,
                    BackgroundJobRecord.status.in_(["pending", "running"]),
                )
            )
        ).all()
        superseded = superseded_assessment_job_ids(records)
        for pending in active:
            if pending.id in superseded:
                continue
            pending_action = next((row for row in rows if row.kind == "action" and row.data.get("job_id") == pending.id), None)
            target = by_id.get((pending_action.data.get("input") or {}).get("target_id")) if pending_action else None
            if not (
                pending_action
                and pending_action.data.get("action") == "assess"
                and target
                and target.kind == "answer"
                and target.data.get("question_id") == question.id
            ):
                raise StateConflictError("当前任务仍在处理中，请等待完成或先取消", code=CODE_MISSION_BUSY)
        data.update({"action": "dispute_question", "question_id": question.id, "text": text, "mode": mission.mode})
    elif action in {"answer", "reanswer"}:
        await require_idle(db, mission_id)
        question = by_id.get(payload.get("question_id"))
        answer = payload["text"].strip()
        if not question or question.kind != "question" or not 1 <= len(answer) <= 10000:
            raise InvalidInputError("请填写当前问题的回答")
        previous = [r for r in rows if r.kind == "answer" and r.data.get("question_id") == question.id]
        if action == "answer" and any(r.kind == "skip" and r.data.get("question_id") == question.id for r in rows):
            # 跳过是未作答事实；允许补写回答会让报告同时出现「未作答」与「已作答」。
            raise StateConflictError("此问题已跳过，不能补写回答", code=CODE_ANSWER_CONFLICT)
        if action == "reanswer" and (mission.mode != "training" or question.data.get("mode") != "training" or not previous):
            raise StateConflictError("仅训练模式中已回答的问题可以重答")
        if previous and action == "answer":
            raise StateConflictError("此问题已有回答，请开始下一问", code=CODE_ANSWER_CONFLICT)
        if plan["remaining_minutes"] < 3:
            raise StateConflictError("今天的计划时间不足，可以先查看报告")
        kind = "answer"
        data.update(
            {
                "question_id": question.id,
                "text": answer,
                "question_disputed": payload.get("question_disputed", False),
                "minutes": 3,
                "mode": question.data.get("mode", mission.mode),
                "assisted": bool(previous) or any(r.kind == "hint" and r.data.get("question_id") == question.id for r in rows),
                "revision": len(previous) + 1,
            }
        )
        # 身份只从已持久化的问题继承，不接受客户端声称覆盖了哪个题族。
        for field in ("track", "question_bank_id", "skill_id"):
            if field in question.data:
                data[field] = question.data[field]
        # 回答是立即发生的消耗：同一临界区内限额检查并入账，没有预留窗口。
        await budget_ledger.charge(
            db,
            mission_id,
            account="minutes",
            amount=3,
            key=budget_ledger.action_key(request_id, "minutes"),
            detail={"reason": action},
        )
    elif action == "skip":
        # 跳过与回答共用 idle 守卫：等待问题、暂停/恢复、取消后重试与结束的语义统一。
        await require_idle(db, mission_id)
        question = by_id.get(payload.get("question_id"))
        if not question or question.kind != "question":
            raise ResourceNotFoundError("问题不存在")
        if any(r.kind == "answer" and r.data.get("question_id") == question.id for r in rows):
            raise StateConflictError("此问题已有回答，无需跳过", code=CODE_ANSWER_CONFLICT)
        if any(r.kind == "skip" and r.data.get("question_id") == question.id for r in rows):
            raise StateConflictError("此问题已记录为跳过，请开始下一问", code=CODE_ANSWER_CONFLICT)
        # 跳过是"未作答"事实，不是零分或空回答：不扣计划分钟、不产生回答与成本记录，
        # 报告按 skipped 呈现且评测分母不计入。
        kind = "skip"
        data.update(
            {
                "question_id": question.id,
                "mode": question.data.get("mode", mission.mode),
                "outcome": "skipped",
            }
        )
    elif action == "hint":
        # 复测题按题库 phase 判定，不按 id 后缀：复测题 id 不一定以 retest 结尾。
        hinted_task = TASKS.get(payload.get("task_id"))
        if payload.get("task_id") and (
            not hinted_task
            or not roles.task_in_scope(hinted_task, mission.role_id, roles.task_families(mission.role_id, mission.profile_revision), mission.profile_revision)
        ):
            raise InvalidInputError("请选择有效任务")
        if mission.mode != "training" or (hinted_task is not None and hinted_task["phase"] == "retest"):
            raise StateConflictError("独立测评不提供提示")
        kind = "hint"
        task = hinted_task
        if task:
            data.update({"task_id": payload["task_id"], "text": task.get("hint", "先列出边界与失败场景，再检查方案是否覆盖它们。")})
        else:
            question = by_id.get(payload.get("question_id"))
            if not question or question.kind != "question":
                raise ResourceNotFoundError("问题不存在")
            if question.data.get("mode") != "training":
                raise StateConflictError("这道题在实战模式生成，不提供提示")
            data.update(
                {
                    "question_id": question.id,
                    "text": "按背景、实现选择、失败场景、验证方法组织回答。区分亲自完成的部分与目前无法核实的内容。",
                }
            )
    elif action == "issue_challenge":
        task_id = payload["task_id"]
        task = TASKS.get(task_id)
        if not task or not task.get("requires_issue"):
            raise InvalidInputError("请选择需要领取的诊断题")
        prior_issue = _task_issue(rows, task_id)
        if prior_issue is None:
            # 跨任务并发领取也只能有一次首次发放；本事务提交后才返回题面。
            await lock_challenge_issue(db, user_id, task_id)
            exposed = await previously_issued_tasks(db, mission)
            data = {
                "action": "issue_challenge",
                "task_id": task_id,
                "grade_version": task["grade_version"],
                "sql_skills": list(task["sql_skills"]),
                "title": task["title"],
                "prompt": task["prompt"],
                "starter": task["starter"],
                "previously_issued": task_id in exposed
                or any(row.kind in {"attempt", "hint"} and row.data.get("task_id") == task_id for row in rows),
            }
        else:
            if prior_issue.data.get("grade_version") != task["grade_version"]:
                raise StateConflictError("这道题已有历史发放版本，请选择其他诊断题")
            data = {"action": "resume_challenge", "task_id": task_id, "issue_id": prior_issue.id}
    elif action == "submit":
        await require_idle(db, mission_id)
        task_id = payload.get("task_id")
        if task_id not in TASKS or not roles.task_in_scope(
            TASKS[task_id], mission.role_id, roles.task_families(mission.role_id, mission.profile_revision), mission.profile_revision
        ):
            raise InvalidInputError("请选择有效任务")
        if plan["remaining_minutes"] < 8:
            raise StateConflictError("今天剩余时间不足 8 分钟，请调整计划或明天继续")
        issue = None
        if TASKS[task_id].get("requires_issue"):
            issue = _task_issue(rows, task_id)
            if issue is None or issue.data.get("grade_version") != TASKS[task_id]["grade_version"]:
                raise StateConflictError("请先领取当前版本的诊断题，再提交作答")
        previous = [r for r in rows if r.kind == "attempt" and r.data.get("task_id") == task_id]
        if issue is not None:
            previous = [r for r in previous if r.data.get("issue_id") != issue.id or r.data.get("retry_without_measurement") is not True]
        if previous and TASKS[task_id]["phase"] == "retest":
            raise StateConflictError("这道复测题已见过，不能再次计为独立测评", code=CODE_CHALLENGE_ALREADY_SEEN)
        assisted = bool(previous) or any(r.kind == "hint" and r.data.get("task_id") == task_id for r in rows)
        if TASKS[task_id]["kind"] == "choice":
            # 选项数以题库为准，不硬编码：选项个数随题目变化，与 grade() 的边界一致。
            if type(payload.get("answer")) is not int or payload["answer"] not in range(len(TASKS[task_id]["options"])):
                raise InvalidInputError("请选择一个答案")
            kind = "attempt"
            data.update(
                {
                    **grade(task_id, payload["answer"]),
                    "task_id": task_id,
                    "answer": payload["answer"],
                    "assisted": assisted,
                    "mode": mission.mode,
                }
            )
            await budget_ledger.charge(
                db,
                mission_id,
                account="minutes",
                amount=8,
                key=budget_ledger.action_key(request_id, "minutes"),
                detail={"reason": "challenge", "task_id": task_id},
            )
        else:
            code = payload.get("source", "")
            if not isinstance(code, str) or not 1 <= len(code.strip()) <= 10000:
                raise InvalidInputError("请提交不超过 10000 字符的代码或 SQL")
            await require_idle(db, mission_id)
            # 隔离执行要占分钟与一次执行额度；结果成功才结算，失败或取消则释放。
            await budget_ledger.reserve(
                db,
                mission_id,
                account="minutes",
                amount=8,
                key=budget_ledger.action_key(request_id, "minutes"),
                detail={"reason": "execute", "task_id": task_id},
            )
            await budget_ledger.reserve(
                db,
                mission_id,
                account="executions",
                amount=1,
                key=budget_ledger.action_key(request_id, "executions"),
                detail={"reason": "execute", "task_id": task_id},
            )
            kind = "action"
            job, _ = await register_job_in_session(
                db,
                name="运行隔离测试",
                job_type="proofpilot_action",
                payload={
                    "mission_id": mission_id,
                    "user_id": user_id,
                    "action": "execute",
                    "request_id": request_id,
                    "material_revision": mission.material_revision,
                    "mode": mission.mode,
                },
                timeout_seconds=60,
            )
            action_input = {"task_id": task_id, "source": code, "assisted": assisted}
            if issue is not None:
                action_input["issue_id"] = issue.id
                action_input["issued_grade_version"] = issue.data["grade_version"]
                action_input["assisted"] = assisted or issue.data.get("previously_issued") is not False
            data.update({"action": "execute", "job_id": job.id, "input": action_input})
    elif action in {"interview", "repository", "assess"}:
        await require_idle(db, mission_id)
        if action == "repository":
            try:
                repository_identity(payload.get("url", ""))
            except (ValueError, TypeError, AttributeError):
                raise InvalidInputError("请提供 GitHub、AtomGit、GitCode 或 Gitee 的 HTTPS 公开仓库根地址") from None
            ids = payload.get("claim_ids", [])
            if (
                not isinstance(ids, list)
                or not ids
                or any(not isinstance(identity, str) or identity not in by_id or by_id[identity].kind not in {"claim", "material"} for identity in ids)
            ):
                raise InvalidInputError("请明确选择这个仓库对应的项目主张或项目材料")
        if action == "interview":
            track = payload.get("track")
            round_minutes = 5 if track == "foundational" else 6
            if plan["remaining_minutes"] < round_minutes:
                raise StateConflictError("今天的计划时间不足以完成一轮问答，可以先查看报告")
            if any(
                r.kind == "question" and not any(a.kind in RESOLVED_QUESTION_KINDS and a.data.get("question_id") == r.id for a in rows)
                for r in rows
            ):
                raise StateConflictError("请先回答当前问题")
            if track != "foundational" and not any(r.kind == "claim" for r in rows):
                raise StateConflictError("请先在材料页确认一段项目经历")
            candidate = None
            if track:
                candidate = next(
                    (
                        item
                        for item in [*plan["actions"], *plan["alternatives"]]
                        if item["action"] == "interview" and item.get("track") == track
                    ),
                    None,
                )
            if track and candidate is None:
                raise StateConflictError("此建议已不可用，请刷新计划后重新选择")
            if track == "reference_compare":
                if "comparison_ids" not in payload:
                    raise StateConflictError("请先查看并选择这次要比较的两段源码")
                pair = comparison_evidence(records, payload["comparison_ids"], claim_id=payload["claim_id"])
                if pair is None:
                    raise StateConflictError("所选片段已不可用，请重新选择同一主张下的两段源码")
                personal, reference = pair
                kind = "question"
                data = {
                    "question": "这两段代码是否处理同一件事？结合你选的片段解释做法和差异。如果前提不同，请指出哪一处使它们无法直接比较。",
                    "uncertainty": "片段不足以证明完整实现或能力，请结合来源核对。",
                    "evidence_ids": [personal["id"], reference["id"]],
                    "claim_ids": [payload["claim_id"]],
                    "mode": mission.mode,
                    "track": "reference_compare",
                }
                await budget_ledger.charge(
                    db,
                    mission_id,
                    account="minutes",
                    amount=3,
                    key=budget_ledger.action_key(request_id, "minutes"),
                    detail={"reason": "interview"},
                )
            if track == "foundational":
                question = next((item for item in FOUNDATIONAL_QUESTIONS if item["id"] == candidate.get("question_bank_id")), None)
                if question is None:
                    raise StateConflictError("基础题已不可用，请刷新计划后重新选择")
                kind = "question"
                data = {
                    "question": question["prompt"],
                    "uncertainty": "基础题用于练习，不代表能力认证。",
                    "evidence_ids": [],
                    "mode": mission.mode,
                    "track": "foundational",
                    "question_bank_id": question["id"],
                    "skill_id": question["skill_id"],
                }
                await budget_ledger.charge(
                    db,
                    mission_id,
                    account="minutes",
                    amount=2,
                    key=budget_ledger.action_key(request_id, "minutes"),
                    detail={"reason": "interview"},
                )
        if action == "assess":
            target = by_id.get(payload.get("target_id"))
            if not target or target.kind not in {"answer", "claim"}:
                raise InvalidInputError("请先选择要核对的主张或回答")
            if mission.mode == "practice" or target.data.get("mode") == "practice":
                raise StateConflictError("实战期间不提供即时评估，请结束后回顾作答")
            if target.kind == "answer":
                if target.data.get("question_id") in disputed_question_ids(records):
                    raise StateConflictError("已记录题目存疑，本回答不进行自动评分；可继续下一题")
                question = by_id.get(target.data.get("question_id"))
                if question and question.data.get("track") == "foundational" and not foundational_reference(question.data):
                    raise StateConflictError("这道基础题的题库参考已变更，请选择新的基础题练习")
        if action == "interview" and kind != "question":
            # 只有计划里承诺过时长的动作才预留分钟；评估没有承诺值，不凭空定价。
            await budget_ledger.reserve(
                db,
                mission_id,
                account="minutes",
                amount=3,
                key=budget_ledger.action_key(request_id, "minutes"),
                detail={"reason": "interview"},
            )
        if action in {"interview", "assess"} and kind != "question":
            # 费用进入准入路径：已用尽时拒绝新的模型调用，而不是只留告警投影。
            await budget_ledger.require_remaining(db, mission_id, account="cost_micros")
            estimated_cost = budget_ledger.cost_estimate()
            if estimated_cost is not None:
                # 价格已知时预留费用估算；结算用真实用量覆盖，价格未知时不编造金额。
                await budget_ledger.reserve(
                    db,
                    mission_id,
                    account="cost_micros",
                    amount=estimated_cost,
                    key=budget_ledger.action_key(request_id, "cost_micros"),
                    detail={"reason": action, "estimate": True},
                )
            # token 先按估算预留，结算时用供应商回报的真实用量覆盖。
            await budget_ledger.reserve(
                db,
                mission_id,
                account="tokens",
                amount=budget_ledger.token_estimate(),
                key=budget_ledger.action_key(request_id, "tokens"),
                detail={"reason": action, "estimate": True},
            )
        if kind != "question":
            kind = "action"
            job, _ = await register_job_in_session(
                db,
                name={"interview": "准备项目追问", "assess": "核对证据与回答", "repository": "读取项目仓库"}[action],
                job_type="proofpilot_action",
                payload={
                    "mission_id": mission_id,
                    "user_id": user_id,
                    "action": action,
                    "request_id": request_id,
                    "material_revision": mission.material_revision,
                    "mode": mission.mode,
                },
                timeout_seconds=180,
            )
            action_input = (
                {**payload, "source_kind": payload.get("source_kind", "reference_project")} if action == "repository" else payload
            )
            data.update({"action": action, "job_id": job.id, "input": action_input})
    else:
        raise InvalidInputError("不支持的操作")
    db.add(Record(id=uuid4().hex, mission_id=mission_id, kind=kind, request_id=request_id, data=copy.deepcopy(data)))
    db.add(Receipt(mission_id=mission_id, request_id=request_id, fingerprint=fingerprint))
    mission.version += 1
    await db.flush()
    if action == "delete_record":
        await revocations.remember("source", user_id, mission_id, payload["record_id"])
    await db.commit()
    if job:
        await dispatch_job(job.id)
    response = await detail(db, mission)
    if invalidated is not None:
        response["invalidated"] = invalidated
    return response


def _task_issue(rows, task_id: str):
    """返回当前任务内该诊断题的首次发放记录，恢复作答沿用原记录。"""
    return next(
        (row for row in rows if row.kind == "event" and row.data.get("action") == "issue_challenge" and row.data.get("task_id") == task_id),
        None,
    )


def invalidate_derived(mission) -> None:
    """材料或来源变化后推进 revision，使基于旧材料派生的结论失效。"""
    mission.material_revision += 1
