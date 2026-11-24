"""按评估目标构造证据快照；跨项目资料不得因排序靠前而成为判断依据。"""

import json

from proofpilot.domain import sources
from proofpilot.domain.comparison import comparison_evidence
from proofpilot.domain.agent_content import CONTENT_PACK_VERSION, foundational_reference


def source_admissibility(source) -> tuple[bool, str]:
    """这条证据背后的来源能否支撑主张，以及它的审核状态。

    只有 ``reviewed`` + ``claim_evidence`` 能支撑 supported/contradicted；``draft``
    （刚抓的快照）、``rejected``、``background``、``question_prompt`` 都不能。

    契约前写入的历史来源（``legacy``）保留可用：它们已经作为证据被使用过，
    追溯否定会让旧报告凭空失效。状态仍会带出去，便于区分新旧。
    """
    if source is None or getattr(source, "kind", None) != "source":
        return False, "missing"
    state = sources.review_state(source.data)
    if state == sources.LEGACY_STATE:
        return True, state
    return sources.supports_evidence(source.data), state


def citations_verdict(cited_items: list[dict]) -> str:
    """一次裁决的引用集合能否发布：``ok`` / ``no_repository`` / ``inadmissible``。

    两条规则分开判断，错误文案才能准确：

    - 一条仓库证据都没有 → 只有自述，不构成独立佐证；
    - 有仓库证据，但**每一条**都要准入——一条已审核引用不能为同一条裁决里混入的
      draft / rejected / background 背书。

    判定是纯函数，不碰数据库，便于单测覆盖；调用方负责抛错与事务。
    """
    if not any(item["source_type"] == "repository" for item in cited_items):
        return "no_repository"
    if not all(item["source_type"] == "repository" and item.get("admissible") for item in cited_items):
        return "inadmissible"
    return "ok"


def _evidence_item(candidate, by_id) -> dict:
    """证据片段的对外形状：正文、来源类型，以及是否可支撑主张。"""
    source = by_id.get(candidate.data.get("source_id"))
    admissible, review_status = source_admissibility(source)
    source_data = source.data if source and source.kind == "source" else {}
    role = sources.source_kind(source_data)
    if role == "reference_project" and not sources.is_comparison_reference(source_data):
        role = None  # 旧版未区分本人仓库与参考仓库。
    return {
        "id": candidate.id,
        "path": candidate.data["path"],
        "excerpt": candidate.data["excerpt"][:3000],
        "source_type": "repository",
        **({"repository_role": role} if role in {"user_project", "reference_project"} else {}),
        "admissible": admissible,
        "review_status": review_status,
    }


def build_context(records, *, action: str, target_id: str | None = None, mode: str = "practice") -> dict:
    """从本任务记录提取目标问题、声明与有界证据，返回实际输入的依赖。"""
    by_id = {row.id: row for row in records}
    target = by_id.get(target_id)
    question = by_id.get(target.data.get("question_id")) if target and target.kind == "answer" else None
    claims = [row for row in records if row.kind == "claim"]
    reference_sources = {row.id for row in records if row.kind == "source" and sources.is_comparison_reference(row.data)}
    history, history_rows = [], []
    cited_evidence = {}
    claims_with_citations = set()
    if action == "interview" and claims:
        # 先确定本轮目标，再把模型可见范围收窄；同频时沿用持久化顺序。
        previous = _questions_by_claim(records, claims, by_id)
        selected = min(claims, key=lambda claim: len(previous[claim.id]))
        claims = [selected]
        history, history_rows = _interview_history(records, mode, previous[selected.id][-6:])
    if action == "assess":
        if target is None or target.kind not in {"claim", "answer"}:
            raise ValueError("评估目标已失效")
        if target.kind == "claim":
            claims = [target]
        else:
            if question is None or question.kind != "question":
                raise ValueError("回答对应的问题已失效")
            if rubric := foundational_reference(question.data):
                return {
                    "claim": "",
                    "answer": target.data["text"],
                    "question": question.data["question"],
                    "evidence": [
                        {
                            "id": question.id,
                            "path": "基础问答题库参考要点",
                            "excerpt": "\n".join(
                                [
                                    "核对要点：" + "；".join(rubric["rubric"]),
                                    "可接受解释：" + "；".join(rubric["acceptable_alternatives"]),
                                    "常见错误：" + "；".join(rubric["error_anchors"]),
                                ]
                            ),
                            "source_type": "question_rubric",
                            "admissible": False,
                            "question_bank_id": rubric["id"],
                            "content_pack_version": CONTENT_PACK_VERSION,
                        },
                    ],
                    "history": [],
                    "context_ids": [question.id, target.id],
                }
            cited_ids = question.data.get("evidence_ids", [])
            if question.data.get("track") == "reference_compare":
                pair = [by_id.get(identity) for identity in cited_ids]
                if len(pair) != 2 or any(item is None or item.kind != "evidence" for item in pair):
                    raise ValueError("原题的两份对照材料已不可用")
                left, right = pair
                shared = set(left.data.get("claim_ids", [])) & set(right.data.get("claim_ids", []))
                if question.data.get("claim_ids"):
                    shared.intersection_update(question.data["claim_ids"])
                claims = [row for row in claims if row.id in shared]
                evidence = [_evidence_item(row, by_id) for row in pair]
                # 旧题仍可按原文复盘。只有今日仍满足出题条件的原始两侧能发布对照裁决。
                eligible_pair = comparison_evidence(
                    [
                        {"id": row.id, "kind": row.kind, "data": row.data}
                        for row in records
                        if row.kind in {"claim", "source"} or row.id in cited_ids
                    ],
                    cited_ids,
                )
                return {
                    "claim": "\n".join(row.data["text"] for row in claims)[:5000],
                    "question": question.data["question"],
                    "answer": target.data["text"],
                    "history": [],
                    "evidence": evidence,
                    "comparison_ids": list(cited_ids),
                    "comparison_reviewed": bool(claims and eligible_pair),
                    "context_ids": [question.id, target.id, *(row.id for row in claims), *cited_ids],
                }
            referenced = set(question.data.get("claim_ids", []))
            explicit_claims = bool(referenced)
            # 生成时读取的上下文是依赖记录。只有旧版未保存题目依据时才据此回溯。
            if "evidence_ids" not in question.data and "claim_ids" not in question.data:
                referenced.update(question.data.get("context_ids", []))
            for evidence_id in cited_ids:
                source = by_id.get(evidence_id)
                if source is not None and source.kind == "claim":
                    if not explicit_claims:
                        referenced.add(source.id)
                elif source is not None and source.kind == "evidence":
                    linked = set(source.data.get("claim_ids", []))
                    if not explicit_claims or linked & referenced:
                        linked_claims = linked & referenced if explicit_claims else linked
                        referenced.update(linked_claims)
                        if source.data.get("source_id") not in reference_sources:
                            cited_evidence[source.id] = source
                            claims_with_citations.update(linked_claims)
            claims = [row for row in claims if row.id in referenced]
    claim_ids = {row.id for row in claims}
    candidates = [
        row
        for row in records
        if row.kind == "evidence"
        and row.data.get("source_id") not in reference_sources
        and claim_ids.intersection(row.data.get("claim_ids", []))
    ]
    # 先保留原题片段，再为尚无证据片段的声明轮流取一个候选。
    evidence = [_evidence_item(row, by_id) for row in list(cited_evidence.values())[:8]]
    used = {item["id"] for item in evidence}
    for claim in claims:
        if len(evidence) >= 8:
            break
        if claim.id in claims_with_citations:
            continue
        candidate = next(
            (row for row in reversed(candidates) if claim.id in row.data.get("claim_ids", []) and row.id not in used),
            None,
        )
        if candidate:
            evidence.append(_evidence_item(candidate, by_id))
            used.add(candidate.id)
        else:
            evidence.append(
                {
                    "id": claim.id,
                    "path": "用户确认的项目经历（尚无独立佐证）",
                    "excerpt": claim.data["text"][:3000],
                    "source_type": "self_declared",
                    "admissible": False,
                    "review_status": "self_declared",
                }
            )
    for candidate in reversed(candidates):
        if len(evidence) >= 8:
            break
        if candidate.id not in used:
            evidence.append(_evidence_item(candidate, by_id))
            used.add(candidate.id)
    if question:
        history_rows = [question, target]
    return {
        "claim": "\n".join(row.data["text"] for row in claims)[:5000],
        "answer": target.data["text"] if target and target.kind == "answer" else "",
        "question": question.data.get("question", "") if question else "",
        "evidence": evidence,
        "claim_ids": list(claim_ids),
        "history": history,
        "context_ids": list(dict.fromkeys([row.id for row in claims + history_rows] + [item["id"] for item in evidence])),
    }


def _questions_by_claim(records, claims, by_id: dict) -> dict[str, list]:
    """只有归属明确的问题才计入该主张的覆盖次数和追问历史。"""
    questions = {claim.id: [] for claim in claims}
    for row in records:
        if row.kind != "question" or row.data.get("track") in {"foundational", "reference_compare"}:
            continue
        linked = set(row.data.get("claim_ids") or [])
        if not linked:
            citations = row.data.get("evidence_ids") or []
            for identity in citations:
                item = by_id.get(identity)
                if item and item.kind == "claim":
                    linked.add(item.id)
                elif item and item.kind == "evidence":
                    linked.update(item.data.get("claim_ids", []))
            if not citations and len(claims) == 1:
                linked.add(claims[0].id)
        if len(linked) == 1:
            claim_id = linked.pop()
            if claim_id in questions:
                questions[claim_id].append(row)
    return questions


def _interview_history(records, mode: str, questions) -> tuple[list[str], list]:
    """保留选中主张的最近完整轮次，实战只给原题与候选人的行为记录。"""
    outcomes = {row.data["question_id"]: row for row in records if row.kind in {"answer", "skip"}}
    feedback = {
        row.data.get("target_id"): row
        for row in records
        if mode == "training" and row.kind == "assessment" and row.data.get("mode") == "training"
    }

    disputes = {
        row.data.get("question_id"): row
        for row in records
        if (row.kind == "answer" and row.data.get("question_disputed") is True)
        or (row.kind == "event" and row.data.get("action") == "dispute_question")
    }
    history, dependencies = [], []
    for question in questions:
        turn = {"问题": question.data["question"], "状态": "未作答"}
        dependencies.append(question)
        dispute = disputes.get(question.id)
        if dispute is not None:
            turn["用户质疑题目（尚未核实）"] = dispute.data["text"][:3000]
            dependencies.append(dispute)
        outcome = outcomes.get(question.id)
        if outcome is not None:
            dependencies.append(outcome)
            if outcome.kind == "skip":
                turn["状态"] = "已跳过"
            else:
                turn.update({"状态": "已回答", "回答": outcome.data["text"][:3000]})
                assessment = feedback.get(outcome.id)
                if question.data.get("mode") == "training" and assessment is not None and question.id not in disputes:
                    gaps = assessment.data.get("gaps", [])[:3]
                    if gaps:
                        turn["模型指出的待核对点"] = [gap[:240] for gap in gaps]
                        dependencies.append(assessment)
        history.append(json.dumps(turn, ensure_ascii=False))
    return history, dependencies
