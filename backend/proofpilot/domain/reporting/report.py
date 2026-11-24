"""ProofPilot 报告契约：只读投影声明、解释、实操、复测与下一步。"""

from proofpilot.domain import sources
from proofpilot.domain.challenges import RETEST_SCOPE_NOTE
from proofpilot.domain.contracts import assessment_text_items, assessment_text_value, disputed_question_ids, resolved_question_ids
from proofpilot.domain.coverage import project_jd_skill_coverage, vocabulary_status
from proofpilot.domain.identifiability import REASON_ORDER
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import (
    attempt_observations,
    chronological_records,
    group_family_observations,
    observed_task_ids,
    unique_values,
)
from proofpilot.domain.projections import validate_record_links, visible_records

REPORT_SCHEMA_VERSION = "proofpilot-report-v1"
REVEALED_STATUSES = frozenset({"completed", "archived"})
CLAIM_STATUS_LABELS = {
    "insufficient": "证据不足",
    "candidate": "候选代码，待核对",
    "supported": "有仓库证据与模型核对支持",
    "contradicted": "发现矛盾",
}
EXPLANATION_STATUS_LABELS = {
    "unassessed": "尚未核对",
    "supported": "模型判断：有材料支持",
    "contradicted": "模型判断：发现矛盾",
    "insufficient": "证据不足",
}
# 证据阻塞事实的展示文案，顺序沿用 identifiability.REASON_ORDER；码值与判定层一处拥有。
EVIDENCE_BLOCKER_LABELS = {
    "not_measured": "执行故障或未评价的作答不计入",
    "practice_only": "作答发生在训练或迁移阶段",
    "no_independence_declaration": "作答未声明独立复测",
    "hinted": "作答前已暴露提示",
    "assisted": "作答有外部协助",
    "no_snapshot": "缺少提交时题库快照",
    "unverified_issue": "无法核对作答对应的题面发放记录",
    "previous_exposure": "此账号此前已在其他任务领取这道题",
    "task_repeated": "同题重复作答",
}
STATIC_LIMITATIONS = (
    "代码存在不等于由本人独立完成。",
    "模型提问或评估不等于能力评价。",
    "结构化题通过不等于工程实操通过。",
    "少量复测不证明稳定的学习迁移收益。",
)


def build(mission, records: list[dict], budget: dict | None = None, *, exposed_sql_tasks=()) -> dict:
    """生成与页面同一口径的只读报告；撤销来源后由下一次请求自然重算。"""
    available_exposures = set(exposed_sql_tasks) | observed_task_ids(records)
    status = getattr(mission, "status", "active")
    practice_open = status not in REVEALED_STATUSES
    plan_records = visible_records(records, status)
    visible = [record for record in plan_records if not record["data"].get("feedback_hidden")]
    if practice_open:
        # 实战未结束时连用户自己的回答也留到结束后回顾，避免报告成为即时反馈通道。
        visible = [record for record in visible if record["data"].get("mode") != "practice"]
    ordered = chronological_records(visible)
    observations = attempt_observations(ordered)
    claims = _claims(ordered)
    explanations = _explanations(ordered)
    plan = recommend(mission, plan_records, budget=budget, exposed_sql_tasks=exposed_sql_tasks) if status == "active" else {"actions": [], "alternatives": []}
    practice_by_feedback = {}
    choices_by_feedback = {}
    for action in [*plan["actions"], *plan["alternatives"]]:
        if action["action"] != "challenge":
            continue
        link = {"action": "challenge", "task_id": action["task_id"], "title": action["title"]}
        for record_id in action["explanation"].get("feedback_record_ids", []):
            practice_by_feedback[record_id] = link
        for record_id, rank in action["explanation"].get("feedback_options", {}).items():
            choices_by_feedback.setdefault(record_id, []).append((rank, link))
    for explanation in explanations:
        assessment = explanation["assessment"]
        if assessment:
            key = assessment["record_ids"][0]
            direct = practice_by_feedback.get(key)
            options = [link for _, link in sorted(choices_by_feedback.get(key, []), key=lambda item: item[0]) if link != direct]
            if direct:
                assessment["practice_action"] = direct
            assessment["practice_options"] = options[:1] if direct else options
    skipped = _skipped_questions(ordered)
    families = group_family_observations(observations, exposed_sql_tasks=available_exposures)
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "mission": _mission_summary(mission, status),
        "claims": claims,
        "explanations": explanations,
        "skipped_questions": skipped,
        "practice": [_attempt_item(observation) for observation in observations if not observation["basis"]],
        "retest_scope_note": RETEST_SCOPE_NOTE,
        "independent_retest": [_attempt_item(observation, independent=True) for observation in observations if observation["basis"]],
        "skills": families,
        "jd_skill_coverage": project_jd_skill_coverage(mission, ordered, families),
        # 与详情共用版本化词表的状态：区别没 JD、没命中与岗位版本不可还原三种空结果。
        "jd_skill_coverage_status": vocabulary_status(mission),
        "uncertainties": _uncertainties(ordered, claims, explanations, observations),
        "next_actions": _next_actions(plan["actions"], ordered),
        "limitations": _limitations(records, ordered, claims, observations, families, practice_open),
    }


def _skipped_questions(records: list[dict]) -> list[dict]:
    """把跳过呈现为未作答事实；不产生回答，也不进入任何能力评价分母。

    跳过记录沿用回答的可见性规则（实战记录留到结束后回顾，由 build 统一过滤），
    这里只组合问题文本与固定口径，不推断跳过原因。
    """
    questions = {record["id"]: record for record in records if record["kind"] == "question"}
    result = []
    for record in records:
        if record["kind"] != "skip":
            continue
        question = questions.get(record["data"].get("question_id"))
        result.append(
            {
                "record_ids": unique_values([record["id"], question["id"] if question else None]),
                "question_id": record["data"].get("question_id"),
                "question": (question["data"].get("question") or question["data"].get("text")) if question else None,
                "mode": record["data"].get("mode"),
                "outcome": "skipped",
                "note": "用户选择跳过此问题；未作答不是零分，不计入能力评价。",
            }
        )
    return result


def _mission_summary(mission, status: str) -> dict:
    """报告只复制任务标识与模式，不推断录用或能力结果。"""
    return {
        "id": getattr(mission, "id", None),
        "title": getattr(mission, "title", ""),
        "role": getattr(mission, "role", ""),
        "mode": getattr(mission, "mode", ""),
        "status": status,
        "version": getattr(mission, "version", None),
        "material_revision": getattr(mission, "material_revision", None),
    }


def _claims(records: list[dict]) -> list[dict]:
    """把用户声明、来源证据和直接模型核对组合成可定位的主张结论。"""
    source_by_id = {record["id"]: record for record in records if record["kind"] == "source"}
    reference_ids = {key for key, source in source_by_id.items() if sources.is_comparison_reference(source["data"])}
    evidence_by_id = {record["id"]: record for record in records if record["kind"] == "evidence"}
    claim_by_id = {record["id"]: record for record in records if record["kind"] == "claim"}
    evidence_records = [record for record in records if record["kind"] == "evidence"]
    assessments = [record for record in records if record["kind"] == "assessment"]
    result = []
    for claim_id, claim in claim_by_id.items():
        claim_evidence = [
            evidence
            for evidence in evidence_records
            if claim_id in (evidence["data"].get("claim_ids") or []) and evidence["data"].get("source_id") not in reference_ids
        ]
        repository_evidence = [evidence for evidence in claim_evidence if evidence["data"].get("source_id") in source_by_id]
        claim_assessments = [assessment for assessment in assessments if _targets_claim(assessment, claim_id)]
        latest = claim_assessments[-1] if claim_assessments else None
        status, note = _claim_status(repository_evidence, latest, evidence_by_id, source_by_id)
        source_ids = unique_values(
            [evidence["data"].get("source_id") for evidence in claim_evidence if evidence["data"].get("source_id") in source_by_id]
        )
        assessment_item = _assessment_item(latest) if latest else None
        if assessment_item and latest:
            assessment_item["repository_evidence_ids"] = [
                evidence["id"]
                for evidence in _repository_citations(
                    latest,
                    evidence_by_id,
                    source_by_id,
                    {item["id"] for item in repository_evidence},
                )
            ]
        result.append(
            {
                "record_ids": unique_values(
                    [
                        claim_id,
                        claim["data"].get("material_id"),
                        *[evidence["id"] for evidence in claim_evidence],
                        *source_ids,
                        latest["id"] if latest else None,
                    ]
                ),
                "claim_id": claim_id,
                "text": claim["data"].get("text", ""),
                "material_id": claim["data"].get("material_id"),
                "author": "human",
                "status": status,
                "status_label": CLAIM_STATUS_LABELS[status],
                "evidence": [_evidence_item(evidence) for evidence in claim_evidence],
                "sources": [_source_item(source_by_id[source_id]) for source_id in source_ids],
                "assessment": assessment_item,
                "note": note,
            }
        )
    return result


def _claim_status(
    repository_evidence: list[dict],
    assessment: dict | None,
    evidence_by_id: dict[str, dict],
    source_by_id: dict[str, dict],
) -> tuple[str, str | None]:
    """只有本主张的仓库证据被模型直接引用时才升级为支持或矛盾。"""
    if assessment is None:
        if repository_evidence:
            return "candidate", "存在候选代码，但尚未核对，不能视为支持。"
        return "insufficient", "只有用户声明，缺少仓库证据。"
    verdict = assessment["data"].get("verdict")
    cited = _repository_citations(
        assessment,
        evidence_by_id,
        source_by_id,
        {item["id"] for item in repository_evidence},
    )
    if verdict in {"supported", "contradicted"} and not cited:
        return "insufficient", "模型结论没有引用本主张的仓库证据，报告不升级为已验证。"
    if verdict == "supported":
        return "supported", "模型核对引用了仓库证据；仍不证明个人贡献比例。"
    if verdict == "contradicted":
        return "contradicted", "模型核对引用了仓库证据并发现矛盾，请对照来源原文。"
    if verdict == "insufficient":
        return "insufficient", "模型核对认为证据不足。"
    return "insufficient", "模型结论类型无效，按证据不足处理。"


def _explanations(records: list[dict]) -> list[dict]:
    """把回答、模型核对和引用来源组合成解释质量观察。"""
    questions = {record["id"]: record for record in records if record["kind"] == "question"}
    evidence_by_id = {record["id"]: record for record in records if record["kind"] == "evidence"}
    claim_by_id = {record["id"]: record for record in records if record["kind"] == "claim"}
    source_by_id = {record["id"]: record for record in records if record["kind"] == "source"}
    assessments = [record for record in records if record["kind"] == "assessment"]
    disputed_questions = disputed_question_ids(records)
    result = []
    for index, answer in enumerate(records):
        if answer["kind"] != "answer":
            continue
        data = answer["data"]
        question = questions.get(data.get("question_id"))
        related = [assessment for assessment in assessments if assessment["data"].get("target_id") == answer["id"]]
        latest = related[-1] if related and data.get("question_id") not in disputed_questions else None
        citations = _citation_items(latest, evidence_by_id, claim_by_id, source_by_id, question) if latest else []
        status, note = _explanation_status(latest, citations)
        hint_ids = [
            hint["id"]
            for hint in records[:index]
            if hint["kind"] == "hint" and question and hint["data"].get("question_id") == question["id"]
        ]
        question_text = None
        if question:
            question_text = question["data"].get("question") or question["data"].get("text")
        result.append(
            {
                "record_ids": unique_values(
                    [
                        answer["id"],
                        question["id"] if question else None,
                        *hint_ids,
                        latest["id"] if latest else None,
                        *[citation["record_id"] for citation in citations],
                    ]
                ),
                "question_id": question["id"] if question else data.get("question_id"),
                "answer_id": answer["id"],
                "question": question_text,
                "answer": data.get("text", ""),
                "question_disputed": data.get("question_id") in disputed_questions,
                "author": "human",
                "assisted": bool(data.get("assisted")),
                "revision": data.get("revision"),
                "status": status,
                "status_label": EXPLANATION_STATUS_LABELS[status],
                "assessment": _assessment_item(latest) if latest else None,
                "citations": citations,
                "note": note,
            }
        )
    return result


def _explanation_status(assessment: dict | None, citations: list[dict]) -> tuple[str, str | None]:
    """解释质量只采用模型核对意见；没有仓库引用时不升级为支持或矛盾。"""
    if assessment is None:
        return "unassessed", "回答尚未核对，报告不评价解释质量。"
    if assessment["data"].get("assessment_scope") == "reference_compare":
        verdict = assessment["data"].get("verdict")
        if {item["type"] for item in citations} != {"repository", "reference"} or verdict not in {"supported", "contradicted"}:
            return "insufficient", "当前材料不足以判断对两份实现的解释。"
        return verdict, "本条核对针对你对两份实现的解释，参考项目仅用于对照。"
    if any(citation.get("type") == "question_rubric" for citation in citations):
        return "insufficient", "本条反馈依据基础题参考要点，可用于练习回顾。"
    verdict = assessment["data"].get("verdict")
    if verdict in {"supported", "contradicted"} and not any(citation.get("type") == "repository" for citation in citations):
        return "insufficient", "模型判断没有引用仓库证据，报告不升级为支持或矛盾。"
    if verdict in {"supported", "contradicted", "insufficient"}:
        return verdict, None
    return "insufficient", "模型结论类型无效，按证据不足处理。"


def _attempt_item(observation: dict, independent: bool = False) -> dict:
    """输出实操观察；不复制答案、反馈、测试内容或源码。"""
    item = {
        "record_ids": observation["record_ids"],
        "attempt_id": observation["record_id"],
        "task_id": observation["task_id"],
        "title": observation["title"],
        "task_kind": observation["task_kind"],
        "skill": observation["skill"],
        "family_id": observation["family_id"],
        "split": observation["split"],
        "phase": observation["phase"],
        "author": "rule",
        "assisted": observation["assisted"],
        "hint_level": observation["hint_level"],
        "grade_version": observation["grade_version"],
        "metadata_source": observation["metadata_source"],
        "projected_from_current_catalog": observation["projected_from_current_catalog"],
        "missing_metadata_fields": observation["missing_metadata_fields"],
        "outcome": observation["outcome"],
        "passed": observation["passed"],
        "error_type": observation["error_type"],
        "execution": observation["execution"],
        "evidence_blockers": observation["evidence_blockers"],
        "note": _attempt_note(observation),
    }
    if independent:
        item["basis"] = observation["basis"]
        item["prior_same_family_ids"] = observation["prior_same_family_ids"]
        item["hint_record_ids"] = observation["hint_record_ids"]
    return item


def _attempt_note(observation: dict) -> str | None:
    """说明结果语义，避免把系统失败、无效提交或未评价读成答错。"""
    if observation["outcome"] == "not_evaluated":
        return "本次作答未完成有效评价（如超时、执行错误或输出污染），不计为答错或通过。"
    if observation["outcome"] == "system_error":
        return "执行器或系统错误，不作为答错或能力失败。"
    if observation["outcome"] == "invalid_submission":
        return "提交未完成有效执行或未通过格式检查，不计为答错。"
    if observation["outcome"] == "unknown":
        return "作答缺少可判定的结果，未计入通过或未通过。"
    if observation["basis"] == "explicit":
        return "提交记录显式标记独立复测。"
    if observation["split"] == "retest":
        # 复测身份不因未被采信而改写：说明它仍是复测题，只是没成为证据。
        return "这是一次复测作答，但未满足采信条件；不计入独立复测证据。"
    return None


def _uncertainties(records: list[dict], claims: list[dict], explanations: list[dict], observations: list[dict]) -> list[dict]:
    """集中展示证据缺口、模型不确定性、投影漂移和系统错误。"""
    source_by_id = {record["id"]: record for record in records if record["kind"] == "source"}
    items = [_uncertainty("record_integrity", f"记录完整性：{problem}", [], "rule") for problem in validate_record_links(records)]
    for claim in claims:
        if claim["status"] == "insufficient":
            items.append(
                _uncertainty(
                    "claim_insufficient",
                    "声明只有用户自述或缺少可用仓库证据，不能视为已验证。",
                    claim["record_ids"],
                    "rule",
                )
            )
        elif claim["status"] == "candidate":
            items.append(
                _uncertainty(
                    "claim_candidate",
                    "存在候选代码但尚未核对，候选来源不等于支持结论。",
                    claim["record_ids"],
                    "rule",
                )
            )
        assessment = claim["assessment"]
        if assessment:
            if assessment.get("uncertainty"):
                items.append(
                    _uncertainty(
                        "model_uncertainty",
                        assessment["uncertainty"],
                        [*assessment["record_ids"], assessment.get("target_id")],
                        "model",
                    )
                )
            if (
                claim["status"] == "insufficient"
                and assessment.get("verdict") in {"supported", "contradicted"}
                and not assessment.get("repository_evidence_ids")
            ):
                items.append(
                    _uncertainty(
                        "model_claim_without_repository_evidence",
                        "模型判断没有引用本主张的仓库证据，报告未升级为已验证。",
                        claim["record_ids"],
                        "rule",
                    )
                )
        if claim["status"] == "contradicted":
            items.append(
                _uncertainty(
                    "claim_contradiction",
                    "模型核对发现矛盾，请对照来源原文确认。",
                    claim["record_ids"],
                    "model",
                )
            )
    for explanation in explanations:
        assessment = explanation["assessment"]
        if explanation["status"] == "unassessed":
            items.append(
                _uncertainty(
                    "explanation_unassessed",
                    "回答尚未核对，报告不评价解释质量。",
                    explanation["record_ids"],
                    "rule",
                )
            )
        if assessment:
            if assessment.get("uncertainty"):
                items.append(
                    _uncertainty(
                        "model_uncertainty",
                        assessment["uncertainty"],
                        [*assessment["record_ids"], explanation["answer_id"]],
                        "model",
                    )
                )
            if (
                explanation["status"] == "insufficient"
                and assessment.get("verdict") in {"supported", "contradicted"}
                and not any(citation.get("type") == "repository" for citation in explanation["citations"])
            ):
                items.append(
                    _uncertainty(
                        "model_answer_without_repository_evidence",
                        "模型对回答的判断没有引用仓库证据，报告未升级为支持或矛盾。",
                        explanation["record_ids"],
                        "rule",
                    )
                )
    for observation in observations:
        if observation["outcome"] == "not_evaluated":
            items.append(
                _uncertainty(
                    "not_evaluated",
                    "本次作答未完成有效评价，不构成能力测量；不计入通过、答错或独立复测分母。",
                    observation["record_ids"],
                    "rule",
                )
            )
        elif observation["outcome"] == "system_error":
            items.append(
                _uncertainty(
                    "system_error",
                    "执行器或系统错误，不作为答错或能力失败。",
                    observation["record_ids"],
                    "rule",
                )
            )
        elif observation["outcome"] == "invalid_submission":
            items.append(
                _uncertainty(
                    "invalid_submission",
                    "提交未完成有效执行或未通过格式检查，不计为答错。",
                    observation["record_ids"],
                    "rule",
                )
            )
        elif observation["outcome"] == "unknown":
            items.append(
                _uncertainty(
                    "attempt_unknown",
                    "作答缺少可判定的结果，未计入通过或未通过。",
                    observation["record_ids"],
                    "rule",
                )
            )
    projected = [observation for observation in observations if observation["projected_from_current_catalog"]]
    if projected:
        versions = sorted({observation["grade_version"] or "未知版本" for observation in projected})
        items.append(
            _uncertainty(
                "grade_projection",
                f"成绩缺少完整提交时题库快照，缺失字段按当前题库版本 {'、'.join(versions)} 投影；题库升级可能改变分组。",
                [record_id for observation in projected for record_id in observation["record_ids"]],
                "rule",
            )
        )
    incomplete = [observation for observation in observations if observation["metadata_source"] in {"attempt_partial", "unknown"}]
    if incomplete:
        items.append(
            _uncertainty(
                "attempt_metadata_incomplete",
                "成绩缺少题族、分区或版本，且题库中找不到对应题目；缺失部分不进入技能分区。",
                [record_id for observation in incomplete for record_id in observation["record_ids"]],
                "rule",
            )
        )
    for source in [record for record in records if record["kind"] == "source"]:
        data = source["data"]
        if data.get("truncated"):
            items.append(
                _uncertainty(
                    "source_truncated",
                    "代码目录超过平台返回上限，未列出的文件不能视为不存在。",
                    [source["id"]],
                    "rule",
                )
            )
        scanned = data.get("scanned_files")
        candidates = data.get("candidate_files")
        if isinstance(scanned, int) and isinstance(candidates, int) and scanned < candidates:
            items.append(
                _uncertainty(
                    "source_coverage_gap",
                    f"只读取了 {scanned}/{candidates} 个候选文件，未覆盖范围不能视为不存在。",
                    [source["id"]],
                    "rule",
                )
            )
    for evidence in [record for record in records if record["kind"] == "evidence"]:
        if evidence["data"].get("source_id") not in source_by_id:
            items.append(
                _uncertainty(
                    "orphan_evidence",
                    "证据未指向本任务可用的来源快照，报告不把它当作支持材料。",
                    [evidence["id"], evidence["data"].get("source_id")],
                    "rule",
                )
            )
    return _dedupe_uncertainties(items)


def _next_actions(actions: list[dict], records: list[dict]) -> list[dict]:
    """复用 policy.recommend() 的下一步，并补充可定位的记录。"""
    result = []
    for action in actions:
        item = dict(action)
        item["author"] = "rule"
        explanation = action["explanation"]
        item["record_ids"] = unique_values(
            [*action.get("record_ids", []), *explanation.get("feedback_record_ids", []), *explanation.get("feedback_options", {}), *_action_record_ids(action, records)]
        )
        item["method"] = "policy.recommend"
        result.append(item)
    return result


def _action_record_ids(action: dict, records: list[dict]) -> list[str]:
    """把建议映射到相关记录；没有记录时保持空列表。"""
    name = action.get("action")
    task_id = action.get("task_id")
    if name in {"challenge", "retest"} and task_id:
        return unique_values(
            [record["id"] for record in records if record["kind"] in {"attempt", "hint"} and record["data"].get("task_id") == task_id]
        )[:8]
    if name == "materials":
        return unique_values(
            [record["id"] for record in records if record["kind"] == "material"]
            + [record["id"] for record in records if record["kind"] == "claim"]
        )[:8]
    if name == "evidence":
        covered = {claim_id for record in records if record["kind"] == "evidence" for claim_id in (record["data"].get("claim_ids") or [])}
        return [record["id"] for record in records if record["kind"] == "claim" and record["id"] not in covered][:8]
    if name == "interview":
        resolved = resolved_question_ids(records)
        return [record["id"] for record in records if record["kind"] == "question" and record["id"] not in resolved][:8]
    return []


def _limitations(
    raw_records: list[dict],
    records: list[dict],
    claims: list[dict],
    observations: list[dict],
    families: list[dict],
    practice_open: bool,
) -> list[dict]:
    """列出报告的观察边界、投影漂移和实战隐藏范围。"""
    items = [_limitation(text) for text in STATIC_LIMITATIONS]
    evidence = [record for record in records if record["kind"] == "evidence"]
    if evidence:
        items.append(
            _limitation(
                "证据的主张关联是来源级：同一来源下多条证据共享 claim_ids；报告不宣称逐条证据精确对应。",
                unique_values([record["data"].get("source_id") for record in evidence]),
            )
        )
    projected = [observation for observation in observations if observation["projected_from_current_catalog"]]
    if projected:
        versions = sorted({observation["grade_version"] or "未知版本" for observation in projected})
        items.append(
            _limitation(
                f"以下成绩缺少完整提交时题库快照，缺失字段按当前题库版本 {'、'.join(versions)} 投影；题库升级可能改变分组。",
                [observation["record_id"] for observation in projected],
            )
        )
    if not any(observation["basis"] for observation in observations):
        # 阻塞事实只聚合复测阶段作答：训练作答的 practice_only 是预期状态，列出会误导。
        retest_records = [observation for observation in observations if observation["phase"] == "retest"]
        reasons = [reason for reason in REASON_ORDER if any(reason in observation["evidence_blockers"] for observation in retest_records)]
        detail = "；".join(EVIDENCE_BLOCKER_LABELS[reason] for reason in reasons)
        suffix = f"（缺：{detail}）" if detail else ""
        items.append(_limitation(f"当前没有可采信的独立复测成绩{suffix}；0 条不代表能力不足。"))
    if any("insufficient_clean_observations" in family["missing_conditions"] for family in families):
        items.append(
            _limitation(
                "已有可采信的独立复测观测，但数量仍不足以判定；补足需要继续完成推荐的干净复测（已答过的复测题不可重做），干净复测用尽时需要扩充题池。"
            )
        )
    if practice_open and any(record["data"].get("mode") == "practice" for record in raw_records):
        items.append(_limitation("实战未结束，作答结果、评估与反馈在本报告中隐藏；结束后重新请求会重算。"))
    if not evidence:
        items.append(_limitation("当前没有仓库证据；项目声明最多按用户自述展示。", [claim["claim_id"] for claim in claims]))
    return _dedupe_limitations(items)


def _targets_claim(assessment: dict, claim_id: str) -> bool:
    """只把直接指向主张的模型核对用于该主张的结论。"""
    data = assessment["data"]
    return data.get("target_id") == claim_id or data.get("claim_id") == claim_id


def _repository_citations(
    assessment: dict,
    evidence_by_id: dict[str, dict],
    source_by_id: dict[str, dict],
    allowed: set[str],
) -> list[dict]:
    """返回被模型引用且属于本主张的仓库证据。"""
    return [
        evidence_by_id[evidence_id]
        for evidence_id in assessment["data"].get("evidence_ids") or []
        if evidence_id in allowed and evidence_id in evidence_by_id and evidence_by_id[evidence_id]["data"].get("source_id") in source_by_id
    ]


def _evidence_item(evidence: dict) -> dict:
    """输出来源类结论的定位字段，不把候选片段包装成已验证事实。"""
    data = evidence["data"]
    return {
        "record_id": evidence["id"],
        "source_id": data.get("source_id"),
        "author": "rule",
        "commit": data.get("commit"),
        "path": data.get("path"),
        "line_start": data.get("line_start"),
        "line_end": data.get("line_end"),
        "url": data.get("url"),
        "excerpt": data.get("excerpt"),
        "sha256": data.get("sha256"),
        "status": data.get("status", "candidate"),
        "association_grain": "source",
        "shared_with_claim_ids": list(data.get("claim_ids") or []),
    }


def _source_item(source: dict) -> dict:
    """输出来源快照的版本与覆盖范围。"""
    data = source["data"]
    return {
        "record_id": source["id"],
        "author": "rule",
        "url": data.get("url"),
        "platform": data.get("platform"),
        "repository": data.get("repository"),
        "commit": data.get("commit"),
        "scanned_files": data.get("scanned_files"),
        "candidate_files": data.get("candidate_files"),
        "truncated": data.get("truncated"),
        "claim_ids": list(data.get("claim_ids") or []),
    }


def _assessment_item(assessment: dict) -> dict:
    """模型意见保留原文、引用与不确定性，由调用方标注是否升级为结论。"""
    data = assessment["data"]
    return {
        "record_ids": [assessment["id"]],
        "author": "model",
        "verdict": data.get("verdict"),
        "summary": assessment_text_value(data.get("summary")),
        "strengths": assessment_text_items(data.get("strengths")),
        "gaps": assessment_text_items(data.get("gaps")),
        "next_step": assessment_text_value(data.get("next_step")),
        "uncertainty": assessment_text_value(data.get("uncertainty")),
        "evidence_ids": list(data.get("evidence_ids") or []),
        "target_id": data.get("target_id"),
    }


def _citation_items(
    assessment: dict,
    evidence_by_id: dict[str, dict],
    claim_by_id: dict[str, dict],
    source_by_id: dict[str, dict],
    question: dict | None,
) -> list[dict]:
    """把模型引用展开为可核对的来源、用户自述或已撤销记录。"""
    result = []
    rubric = assessment["data"].get("question_rubric") or {}
    for citation_id in assessment["data"].get("evidence_ids") or []:
        if question and question["data"].get("track") == "foundational" and citation_id == question["id"] == rubric.get("record_id"):
            result.append(
                {
                    **rubric,
                    "record_id": citation_id,
                    "author": "rule",
                    "type": "question_rubric",
                }
            )
        elif citation_id in evidence_by_id:
            evidence = evidence_by_id[citation_id]
            item = _evidence_item(evidence)
            source = source_by_id.get(evidence["data"].get("source_id"))
            if source is None:
                item["type"] = "orphan"
            elif sources.is_comparison_reference(source["data"]):
                item["type"] = "reference"
            else:
                item["type"] = "repository"
            result.append(item)
        elif citation_id in claim_by_id:
            result.append(
                {
                    "record_id": citation_id,
                    "author": "human",
                    "type": "self_declared",
                    "text": claim_by_id[citation_id]["data"].get("text", ""),
                    "association_grain": "self_declared",
                }
            )
        else:
            result.append(
                {
                    "record_id": citation_id,
                    "author": "rule",
                    "type": "missing",
                    "text": "引用记录已撤销或不存在。",
                }
            )
    return result


def _uncertainty(kind: str, text: str, record_ids: list, author: str) -> dict:
    """统一不确定性结构；所有可定位项都保留记录 ID。"""
    return {
        "kind": kind,
        "text": text,
        "record_ids": unique_values(record_ids),
        "author": author,
    }


def _limitation(text: str, record_ids: list | None = None) -> dict:
    """统一限制说明结构；无记录依赖的限制保持空列表。"""
    return {"text": text, "record_ids": unique_values(record_ids or []), "author": "rule"}


def _dedupe_uncertainties(items: list[dict]) -> list[dict]:
    """按语义去重，避免同一模型不确定性重复出现。"""
    seen = set()
    result = []
    for item in items:
        key = (item["kind"], tuple(item["record_ids"]), item["text"])
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _dedupe_limitations(items: list[dict]) -> list[dict]:
    """按文本去重限制说明，保持稳定顺序。"""
    seen = set()
    result = []
    for item in items:
        if item["text"] not in seen:
            seen.add(item["text"])
            result.append(item)
    return result
