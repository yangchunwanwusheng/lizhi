"""由已保存事实投影证据关系与技能观察，不把关联或模型意见升级成能力认证。"""

from proofpilot.domain import sources
from proofpilot.domain.challenges import TASKS
from proofpilot.domain.identifiability import Observation, assess, missing_conditions, verdict
from proofpilot.domain.sql_diagnosis import SKILLS, sql_skill_assessment

# 无 status 旧记录的失败推断词表：执行器/沙盒终态与历史错误类型；E01 契约发布后的新记录以 status 为准，不经过这两个表。
SYSTEM_ERROR_EXECUTIONS = frozenset({"timeout", "invalid_output", "runner_error", "system_error", "sandbox_error"})
SYSTEM_ERROR_TYPES = frozenset({"timeout", "invalid_output", "runner_error", "system_error", "sandbox_error", "execution_error"})
# E01 契约在发布边界写入的 status 词表；not_evaluated 不构成能力测量。
CONTRACT_STATUSES = frozenset({"correct", "incorrect", "not_evaluated"})
SCORED_OUTCOMES = frozenset({"correct", "incorrect"})


def observed_task_ids(records: list[dict]) -> set[str]:
    """从完整记录提取已见题号，不透出作答内容。"""
    return {row["data"]["task_id"] for row in records if row["kind"] in {"attempt", "hint"} and row["data"].get("task_id")}


def project_portfolio(records: list[dict], *, exposed_sql_tasks=()) -> dict:
    """返回可追溯的主张关系和技能观察，所有节点均引用领域记录。"""
    by_id = {record["id"]: record for record in records}
    nodes = [
        {"id": r["id"], "kind": r["kind"]}
        for r in records
        if r["kind"] in {"material", "claim", "source", "evidence", "answer", "question", "assessment", "attempt"}
    ]
    edges = []
    for record in records:
        data = record["data"]
        for field in ("material_id", "source_id", "question_id", "answer_id", "claim_id", "target_id"):
            if data.get(field) in by_id:
                edges.append({"from": record["id"], "to": data[field], "relation": field})
        for field in ("claim_ids", "evidence_ids", "context_ids"):
            for reference in data.get(field, []):
                if reference in by_id:
                    edges.append({"from": record["id"], "to": reference, "relation": field})
    claims = []
    reference_ids = {row["id"] for row in records if row["kind"] == "source" and sources.is_comparison_reference(row["data"])}
    for record in records:
        if record["kind"] != "claim":
            continue
        references = [
            r["id"]
            for r in records
            if r["kind"] == "evidence"
            and record["id"] in r["data"].get("claim_ids", [])
            and r["data"].get("source_id") not in reference_ids
        ]
        assessments = [r for r in records if r["kind"] == "assessment" and r["data"].get("claim_id") == record["id"]]
        latest = assessments[-1] if assessments else None
        claims.append(
            {
                "id": record["id"],
                "text": record["data"]["text"],
                "material_id": record["data"].get("material_id"),
                "evidence_ids": references,
                "status": "已有候选代码，待核对" if references else "用户声明，缺少独立佐证",
                "assessment_id": latest["id"] if latest else None,
                "verdict": latest["data"].get("verdict") if latest else None,
            }
        )
    observations = attempt_observations(records)
    skills = []
    for skill in sorted({observation["skill"] for observation in observations}):
        attempts = [observation for observation in observations if observation["skill"] == skill]
        # 执行失败留在观察中，不能覆盖最近一次有效成绩。
        measured = [observation for observation in attempts if observation["outcome"] in SCORED_OUTCOMES]
        retests = [observation for observation in measured if observation["basis"]]
        skills.append(
            {
                "skill": skill,
                "attempt_ids": [observation["record_id"] for observation in attempts],
                "training_passes": sum(
                    observation["outcome"] == "correct" and observation["phase"] == "training" for observation in measured
                ),
                "independent_retests": len(retests),
                "retest_passes": sum(observation["outcome"] == "correct" for observation in retests),
                "last_passed": bool(measured[-1]["passed"]) if measured else None,
            }
        )
    return {
        "nodes": nodes,
        "edges": edges,
        "claims": claims,
        "skills": skills,
        "family_observations": group_family_observations(observations, exposed_sql_tasks=exposed_sql_tasks),
        "scope": "关系表示材料来源、模型上下文或测试观察；未把专项题成绩归因于个人项目主张。",
    }


def attempt_observations(records: list[dict]) -> list[dict]:
    """按发生顺序投影每次作答的题库元数据、结果语义、独立复测依据与证据阻塞事实。"""
    ordered = chronological_records(records)
    seen_families: dict[str, list[str]] = {}
    hint_ids_by_family: dict[str, list[str]] = {}
    hint_ids_by_task: dict[str, list[str]] = {}
    previous_by_task: dict[str, list[str]] = {}
    first_issue_by_task = {}
    observations = []
    for record in ordered:
        kind = record.get("kind")
        data = record.get("data") or {}
        if kind == "event" and data.get("action") == "issue_challenge":
            if isinstance(data.get("task_id"), str):
                first_issue_by_task.setdefault(data["task_id"], record)
            continue
        if kind == "hint":
            task_id = data.get("task_id")
            task = TASKS.get(task_id) if isinstance(task_id, str) else None
            if task:
                hint_ids_by_family.setdefault(task["family_id"], []).append(record["id"])
            if isinstance(task_id, str):
                hint_ids_by_task.setdefault(task_id, []).append(record["id"])
            continue
        if kind != "attempt":
            continue
        metadata = resolve_attempt_metadata(record)
        # 已发放诊断题清单随观测透传：下游"剩余干净候选"需要曝光事实，
        # 而事件记录本身不进入 attempt 观测流。
        issued_task_ids = sorted(first_issue_by_task)
        result = classify_attempt(record)
        family_id = metadata["family_id"]
        prior_family_ids = list(seen_families.get(family_id, [])) if family_id else []
        hint_ids = list(hint_ids_by_family.get(family_id, [])) if family_id else []
        task_hint_ids = list(hint_ids_by_task.get(metadata["task_id"], [])) if metadata["task_id"] else []
        previous_task_ids = list(previous_by_task.get(metadata["task_id"], [])) if metadata["task_id"] else []
        assisted = bool(data.get("assisted"))
        # producer 的显式声明只认"复测题 + 独立标记"两个事实；提示、协助与结果测量交给
        # assess 判定，否则一条"已声明但用过提示"的记录会被同时报成缺声明和有提示。
        declared = data.get("split") == "retest" and data.get("independent_retest") is True
        context_ids = unique_values([record["id"], *task_hint_ids, *hint_ids, *prior_family_ids, *previous_task_ids])
        # 证据资格＝producer 的显式独立声明 ∧ 事实层无阻塞项：声明单独不足以采信，
        # 也不能由后端替 producer 猜出声明（!36 已否决推断路线）。
        # 判定所需事实必须来自记录本身：phase 与 hint_level 缺失时 resolve_attempt_metadata
        # 会用当前题库回填，那等于按今天的题目判断当时的独立性。
        snapshot_complete = (
            _present(data.get("phase"))
            and type(data.get("hint_level")) is int
            and type(data.get("assisted")) is bool
            and not metadata["missing_metadata_fields"]
        )
        task = TASKS.get(metadata["task_id"], {})
        issue = first_issue_by_task.get(metadata["task_id"])
        diagnostic_task = bool(task.get("requires_issue") or issue or data.get("issue_id"))
        issue_data = issue["data"] if issue else {}
        verified = bool(
            issue
            and issue["id"] == data.get("issue_id")
            and issue_data.get("grade_version") == data.get("grade_version")
            and type(issue_data.get("previously_issued")) is bool
            and data.get("sql_skills")
            and issue_data.get("sql_skills") == data["sql_skills"]
        )
        evidence = assess(
            outcome=result["outcome"],
            phase=metadata["phase"],
            independence_declared=declared,
            snapshot_complete=snapshot_complete,
            hint_level=metadata["hint_level"],
            hint_exposed=bool(task_hint_ids or hint_ids),
            assisted=assisted,
            prior_same_task_attempts=len(previous_task_ids),
            issue_verified=not diagnostic_task or verified,
            previously_issued=verified and issue_data["previously_issued"],
        )
        sql_observations = data.get("sql_observations")
        if not isinstance(sql_observations, dict):
            sql_observations = {}
        sql_measurement = result["outcome"]
        if diagnostic_task and sql_measurement == "incorrect" and "mismatched" not in sql_observations.values():
            # 整题失败可能只涉及排序或输出形状；没有可观察偏差时保留结果，暂不作技能反证。
            sql_measurement = "not_evaluated"
        observations.append(
            {
                "record_id": record["id"],
                "record_ids": context_ids,
                "task_id": metadata["task_id"],
                "title": metadata["title"],
                "task_kind": metadata["task_kind"],
                "skill": metadata["skill"],
                "family_id": family_id,
                "split": metadata["split"],
                "phase": metadata["phase"],
                "grade_version": metadata["grade_version"],
                "metadata_source": metadata["metadata_source"],
                "projected_from_current_catalog": metadata["projected_from_current_catalog"],
                "missing_metadata_fields": metadata["missing_metadata_fields"],
                "assisted": assisted,
                "hint_level": metadata["hint_level"],
                "outcome": result["outcome"],
                "passed": result["passed"],
                "error_type": result["error_type"],
                "execution": result["execution"],
                # 分区与报告只看这一处：声明成立且无阻塞项才算独立证据，避免两套口径。
                "basis": "explicit" if evidence.admissible else None,
                "evidence_blockers": list(evidence.reasons),
                # 旧公开题面仅提供本次执行现象；四状态模型只读取按需发放题的技能快照。
                "sql_diagnostic_task": diagnostic_task,
                "sql_skills": data.get("sql_skills", []) if diagnostic_task else [],
                "sql_observations": sql_observations,
                "sql_measurement": sql_measurement,
                "issued_task_ids": issued_task_ids,
                "prior_same_family_ids": prior_family_ids,
                "hint_record_ids": unique_values([*hint_ids, *task_hint_ids]),
            }
        )
        if family_id:
            seen_families.setdefault(family_id, []).append(record["id"])
        retryable = verified and data.get("retry_without_measurement") is True and result["outcome"] == "not_evaluated"
        if metadata["task_id"] and not retryable:
            previous_by_task.setdefault(metadata["task_id"], []).append(record["id"])
    # 曝光是账号级事实：按最终全量回填到每条观测，保证"剩余干净候选"
    # 在任何时点投影下都与 freeze 的排除口径一致。
    final_issued = sorted(set(first_issue_by_task) | observed_task_ids(records))
    for item in observations:
        item["issued_task_ids"] = final_issued
        item["hinted_family_ids"] = list(hint_ids_by_family)
    return observations


def resolve_attempt_metadata(attempt: dict) -> dict:
    """优先读取提交时的题库快照；缺字段时回查当前题库，并标明投影来源。"""
    data = attempt.get("data") or {}
    task_id = data.get("task_id")
    task = TASKS.get(task_id) if isinstance(task_id, str) else None
    snapshot_fields = {key: data.get(key) for key in ("family_id", "split", "grade_version")}
    has_snapshot = {key for key, value in snapshot_fields.items() if _present(value)}
    missing_fields = [key for key in ("family_id", "split", "grade_version") if key not in has_snapshot]
    if len(has_snapshot) == 3:
        metadata_source = "attempt_snapshot"
    elif task is not None and has_snapshot:
        metadata_source = "mixed"
    elif task is not None:
        metadata_source = "current_catalog"
    elif has_snapshot:
        metadata_source = "attempt_partial"
    else:
        metadata_source = "unknown"
    family_id = snapshot_fields["family_id"] if _present(snapshot_fields["family_id"]) else (task["family_id"] if task else None)
    split = snapshot_fields["split"] if _present(snapshot_fields["split"]) else (task["split"] if task else None)
    grade_version = (
        snapshot_fields["grade_version"] if _present(snapshot_fields["grade_version"]) else (task["grade_version"] if task else None)
    )
    return {
        "task_id": task_id if isinstance(task_id, str) else None,
        "title": task["title"] if task else None,
        "task_kind": task["kind"] if task else None,
        "skill": data.get("skill") or (task["skill"] if task else "未分类"),
        "family_id": family_id if isinstance(family_id, str) and family_id else None,
        "split": split if isinstance(split, str) and split else None,
        "phase": data.get("phase") or (task["phase"] if task else None),
        "grade_version": grade_version if isinstance(grade_version, str) and grade_version else None,
        "metadata_source": metadata_source,
        "projected_from_current_catalog": metadata_source in {"current_catalog", "mixed"},
        "missing_metadata_fields": missing_fields,
        "hint_level": data["hint_level"] if "hint_level" in data else (task["hint_level"] if task else None),
    }


def classify_attempt(attempt: dict) -> dict:
    """区分答错、未评价、执行器/系统错误与无效提交；不把系统失败写成能力失败。

    E01 契约在发布边界把执行结果归一为 ``status``；带 status 的记录以它为准，
    即使 passed 为 True，not_evaluated 也不构成有效测量。旧记录没有 status，
    沿 passed/execution/error_type 口径推断，不重写历史。
    """
    data = attempt.get("data") or {}
    passed = data.get("passed")
    execution = data.get("execution")
    error_type = data.get("error_type")
    status = data.get("status")
    if status in CONTRACT_STATUSES:
        if status == "correct":
            return {"outcome": "correct", "passed": True, "error_type": error_type, "execution": execution}
        if status == "not_evaluated":
            return {
                "outcome": "not_evaluated",
                "passed": None,
                "error_type": error_type or execution or "not_evaluated",
                "execution": execution,
            }
        return {"outcome": "incorrect", "passed": False, "error_type": error_type or "answer_incorrect", "execution": execution}
    if passed is True:
        return {"outcome": "correct", "passed": True, "error_type": error_type, "execution": execution}
    if passed is False:
        failure = error_type or status or execution
        if execution in SYSTEM_ERROR_EXECUTIONS or failure in SYSTEM_ERROR_TYPES or status in SYSTEM_ERROR_TYPES:
            return {
                "outcome": "system_error",
                "passed": None,
                "error_type": failure or "system_error",
                "execution": execution,
            }
        if execution in {"invalid_source", "error"}:
            return {
                "outcome": "invalid_submission",
                "passed": None,
                "error_type": error_type or execution,
                "execution": execution,
            }
        return {"outcome": "incorrect", "passed": False, "error_type": error_type or "answer_incorrect", "execution": execution}
    return {"outcome": "unknown", "passed": None, "error_type": error_type or "missing_result", "execution": execution}


def chronological_records(records: list[dict]) -> list[dict]:
    """沿用调用方提供的发生顺序；repository.records_for 已按 created_at 与 id 排序。"""
    return list(records)


def group_family_observations(observations: list[dict], *, exposed_sql_tasks=()) -> list[dict]:
    """按题族分区训练、迁移与独立复测，报告不做跨区总分或百分比。"""
    groups: dict[str, list[dict]] = {}
    for observation in observations:
        family_id = observation.get("family_id")
        if family_id:
            groups.setdefault(family_id, []).append(observation)
    result = []
    for family_id, family_observations in groups.items():
        training = [item for item in family_observations if _partition_of(item) == "training"]
        transfer = [item for item in family_observations if _partition_of(item) == "transfer"]
        unadmitted_retests = [item for item in family_observations if _partition_of(item) == "unadmitted_retest"]
        retests = [item for item in family_observations if item["basis"]]
        skills = sorted({item["skill"] for item in family_observations})
        note = "训练、迁移与独立复测分开记录；未被采信的复测作答保留复测身份并注明原因；训练通过不推断迁移或能力。"
        family_verdict, missing = _family_verdict(family_observations)
        result.append(
            {
                "family_id": family_id,
                "skill": skills[0],
                "skills": skills,
                "author": "rule",
                "record_ids": [item["record_id"] for item in family_observations],
                "training": _partition_summary(training),
                "transfer": _partition_summary(transfer),
                # 复测身份但未被采信的作答独立成区：它既不是迁移题，也不是已采信复测。
                # 每条 outcome 带上阻塞原因，供明细与导出行内展示"复测作答（未采信）"。
                "unadmitted_retest": _partition_summary(unadmitted_retests, with_blockers=True),
                "independent_retest": {
                    **_partition_summary(retests),
                    "basis": sorted({item["basis"] for item in retests}),
                },
                "verdict": family_verdict,
                "missing_conditions": missing,
                "note": note,
            }
        )
        if family_id == "outer-join-count":
            # 剩余干净候选＝族内诊断题中未被发放过的；决定"优先安排核验"还是
            # "当前题组已无法进一步判定"，避免在题池穷尽后仍许诺不存在的计划。
            exposed = set(family_observations[0].get("issued_task_ids") or []) | set(exposed_sql_tasks)
            family_pool = {
                key: task["sql_skills"]
                for key, task in TASKS.items()
                if task.get("requires_issue") and task.get("family_id") == family_id
            }
            clean_by_skill: dict[str, int] = {}
            for key, skill_set in family_pool.items():
                if key in exposed or family_id in family_observations[0]["hinted_family_ids"]:
                    continue
                for skill_id in skill_set:
                    clean_by_skill[skill_id] = clean_by_skill.get(skill_id, 0) + 1
            result[-1]["sql_diagnosis"] = {
                **sql_skill_assessment(family_observations),
                "clean_by_skill": {skill: clean_by_skill.get(skill, 0) for skill in SKILLS},
                "observations": [
                    {
                        "record_id": item["record_id"],
                        "sql_observations": item["sql_observations"],
                        "scope_unmeasured": item["sql_diagnostic_task"]
                        and item["basis"] == "explicit"
                        and item["sql_measurement"] == "not_evaluated",
                    }
                    for item in family_observations
                    if item.get("sql_observations")
                ],
            }
    result.sort(key=lambda item: (item["skill"], item["family_id"]))
    return result


def _family_verdict(family_observations: list[dict]) -> tuple[dict, tuple[str, ...]]:
    """对族内复测阶段观测给出三态判定与阻塞事实；训练作答不进判定。

    只取 phase=="retest" 的观测：训练作答只会贡献 practice_only，把它列进
    missing_conditions 会误导为"补掉练习就能判定"。族内尚无复测作答时条件为空，
    "尚未复测"这一事实由 independent_retest 分区的空 summary 表达。
    remaining_clean_observations 不进投影：它是必要条件不是承诺，题池不可重做复测题，
    展示成"再答 N 次"会误导。
    """
    retest_observations = [item for item in family_observations if item["phase"] == "retest" and not item.get("sql_diagnostic_task")]
    judgments = observation_judgments(retest_observations)
    outcome = verdict(judgments)
    projected = {
        "status": outcome["status"],
        "low": outcome["low"],
        "high": outcome["high"],
        "evidence_count": outcome["evidence_count"],
        "correct_count": outcome["correct_count"],
        "incorrect_count": outcome["incorrect_count"],
    }
    missing = missing_conditions(judgments) if retest_observations else ()
    return projected, missing


def observation_judgments(observations: list[dict]) -> list[Observation]:
    """把投影观测重建为判定层输入；阻塞事实以投影时的 assess 结果为准，不重算。"""
    return [Observation(passed=item["passed"], reasons=tuple(item["evidence_blockers"])) for item in observations]


def _partition_of(observation: dict) -> str:
    """按快照/当前题库的 split 与 phase 决定分区；复测身份不因未被采信而改写。

    采信成立就是独立复测；否则 split=="retest"（复测阶段的作答）单列为未采信复测，
    不得降级成迁移题——是否可作为证据与题目本身的身份是两回事。
    """
    if observation["basis"]:
        return "independent_retest"
    if observation["split"] == "retest":
        return "unadmitted_retest"
    if observation["split"] == "train" or (observation["split"] is None and observation["phase"] == "training"):
        return "training"
    return "transfer"


def _partition_summary(observations: list[dict], *, with_blockers: bool = False) -> dict:
    """只汇总分区内的结果类型；不计算跨区总分或掌握度百分比。

    with_blockers 供未采信复测分区使用：把每条作答的阻塞原因随结果一起输出，
    让明细与可读导出能在行内说明"为什么不算证据"。
    """
    outcomes = [
        {
            "record_id": item["record_id"],
            "outcome": item["outcome"],
            "passed": item["passed"],
            "assisted": item["assisted"],
            "grade_version": item["grade_version"],
            "metadata_source": item["metadata_source"],
        }
        for item in observations
    ]
    if with_blockers:
        for outcome, item in zip(outcomes, observations):
            outcome["evidence_blockers"] = list(item["evidence_blockers"])
    return {
        "attempt_ids": [item["record_id"] for item in observations],
        "outcomes": outcomes,
        "correct_count": sum(item["outcome"] == "correct" for item in observations),
        "incorrect_count": sum(item["outcome"] == "incorrect" for item in observations),
        "not_evaluated_count": sum(item["outcome"] == "not_evaluated" for item in observations),
        "system_error_count": sum(item["outcome"] == "system_error" for item in observations),
        "invalid_submission_count": sum(item["outcome"] == "invalid_submission" for item in observations),
        "unknown_count": sum(item["outcome"] == "unknown" for item in observations),
    }


def unique_values(values: list) -> list:
    """按首次出现顺序去重并过滤空引用；报告与投影共用。"""
    return list(dict.fromkeys(value for value in values if value not in (None, "")))


def _present(value) -> bool:
    """只把非空字符串视为已记录的元数据。"""
    return isinstance(value, str) and bool(value)
