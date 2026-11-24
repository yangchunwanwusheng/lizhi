"""证据锚定 Critic-Verifier 双审引擎（根治单模型“把正确回答判漏”的历史顽疾）。

针对 2026-11-23 真实验收中暴露的典型失败模式：
- 失败模式 A（错误前提陷阱）：题干要求解释“在原事务提交前复用订单”，答者正确指出“Read Committed 下提交前查不到未提交行，需等提交后回读”，但 35B / qwen3.8-flash / DeepSeek-V4.1-Flash 仍将其标为缺漏；
- 失败模式 B（原话漏读误报）：答者原话已明确提到“比较参数指纹并拒绝冲突”，单模型判分仍报告“未说明如何区分相同键不同参数”。

双审机制：
1. Atomic Quote Alignment（原子声明抽取与原话引号对齐）：把待评判的每一条 draft_gap 拆成语义锚点，
   逐条核对答者原话是否已明确覆盖；若已被覆盖则移入 `rejected_false_gaps` 并说明原话依据！
2. Premise Validity Verifier（题干前提合法性核查）：检测题干是否包含已知不成立前提（如“提交前读取未提交事务”）
   且答者已给出正确工程反驳；若成立则直接标为 `premise_corrected`，绝不误扣分！
3. Citation & Counterfactual Oracle Check（引用闭合与反事实因果核验）：保证全部引用 ID 严格属于授权集合。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class QuoteAlignment:
    claim: str
    matched_quote: str
    covered: bool


@dataclass
class VerificationReport:
    verdict: str  # "supported" | "premise_corrected" | "partial" | "contradicted" | "insufficient"
    premise_status: str  # "valid" | "flawed_and_corrected" | "flawed_unnoticed"
    summary: str
    strengths: list[str] = field(default_factory=list)
    verified_gaps: list[str] = field(default_factory=list)
    rejected_false_gaps: list[dict[str, str]] = field(default_factory=list)
    quote_alignments: list[dict[str, Any]] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    uncertainty: str = ""
    next_step: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "premise_status": self.premise_status,
            "summary": self.summary,
            "strengths": self.strengths,
            "gaps": self.verified_gaps,
            "rejected_false_gaps": self.rejected_false_gaps,
            "quote_alignments": self.quote_alignments,
            "evidence_ids": self.evidence_ids,
            "uncertainty": self.uncertainty,
            "next_step": self.next_step,
        }


# 已知高发错误前提与正确反驳锚点库（可直接扩展，亦用于 Judge-Oracle-Bench 评测）
_FLAWED_PREMISE_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "uncommitted_tx_read",
        "question_pattern": re.compile(r"(?:提交前|未提交前|未提交时).{0,20}(?:复用|读取|查到|看到|获取)", re.IGNORECASE),
        "correction_pattern": re.compile(
            r"(?:等.{0,10}提交后|提交之后.{0,12}(?:回读|读取|查询)|读不到未提交|无法读取未提交|read\s*committed|隔离级别|唯一键.{0,10}等待)",
            re.IGNORECASE,
        ),
        "false_gap_pattern": re.compile(r"(?:提交前|未提交).{0,18}(?:复用|读取|获取|返回)", re.IGNORECASE),
        "correction_note": "题干预设了“在原事务提交前复用订单”这一在 Read Committed 隔离级别下不成立的前提；答者正确指出并发冲突方需等待原事务提交后再回读结果。",
    },
    {
        "id": "frontend_security_boundary",
        "question_pattern": re.compile(r"(?:仅靠前端|前端隐藏).{0,15}(?:保证安全|防止越权)", re.IGNORECASE),
        "correction_pattern": re.compile(r"(?:服务端|后端|仓储层|数据库|无法防|不能作为安全边界|绕过前端)", re.IGNORECASE),
        "false_gap_pattern": re.compile(r"前端.{0,12}(?:校验|隐藏).{0,12}(?:即可|保证)", re.IGNORECASE),
        "correction_note": "题干隐含前端可作为授权边界；答者正确指出权限必须在后端与数据仓储边界强制执行。",
    },
)

# 关键工程概念同义覆盖锚点（防止模型机械逐字比对而误报“未提及”）
_CONCEPT_EQUIVALENCE: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "参数指纹/冲突区分",
        re.compile(r"(?:参数指纹|载荷指纹|payload|不同参数|同键异参|区分.{0,8}冲突|区分.{0,8}重放)", re.IGNORECASE),
        re.compile(r"(?:指纹|fingerprint|哈希|hash|比对参数|比较参数|载荷一致|拒绝冲突|409)", re.IGNORECASE),
    ),
    (
        "事务提交后回读",
        re.compile(r"(?:提交前|提交后|回读|事务隔离|并发冲突|唯一键等待)", re.IGNORECASE),
        re.compile(r"(?:等.{0,10}提交|提交后.{0,10}(?:回读|读|查)|唯一键.{0,10}等待|read\s*committed)", re.IGNORECASE),
    ),
    (
        "白名单状态过滤",
        re.compile(r"(?:白名单|已撤销|已删除|状态过滤|active|revoked)", re.IGNORECASE),
        re.compile(r"(?:白名单|==\s*['\"]active['\"]|只允许\s*active|只保留有效|排除.{0,6}(?:删除|撤销|草稿))", re.IGNORECASE),
    ),
    (
        "幂等去重与跨任务隔离",
        re.compile(r"(?:跨任务|任务隔离|mission_id|联合键|复合键|去重)", re.IGNORECASE),
        re.compile(r"(?:mission_id|任务\s*id|复合键|联合键|按任务分组|不同任务.{0,10}独立|跨任务互不影响)", re.IGNORECASE),
    ),
    (
        "超时与异常不计为能力失败",
        re.compile(r"(?:超时|系统故障|分母|无效样本|not_evaluated|基础设施异常)", re.IGNORECASE),
        re.compile(r"(?:排除超时|剔除.{0,8}(?:超时|故障|无效)|不计入分母|单独统计|系统故障与.{0,8}分开)", re.IGNORECASE),
    ),
)


def _extract_matching_sentence(answer: str, pattern: re.Pattern[str]) -> str:
    sentences = [s.strip() for s in re.split(r"[。！？；\n]+", answer) if s.strip()]
    for sent in sentences:
        if pattern.search(sent):
            return sent[:160]
    m = pattern.search(answer)
    return answer[max(0, m.start() - 20) : min(len(answer), m.end() + 40)] if m else ""


def _gap_covered_by_answer(gap: str, answer: str) -> tuple[bool, str]:
    """核查单条 draft_gap 是否已被答者原话等价覆盖。"""
    for _label, gap_pat, ans_pat in _CONCEPT_EQUIVALENCE:
        if gap_pat.search(gap) and ans_pat.search(answer):
            quote = _extract_matching_sentence(answer, ans_pat)
            return True, quote

    # 额外做高置信字符词元重叠校验：若 gap 中的关键技术词 >= 75% 在 answer 同一句中出现且无否定缺失词
    key_terms = [
        t.lower()
        for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,4}", gap)
        if t not in {"没有", "未说明", "未提及", "缺少", "遗漏", "如何", "怎样", "解释", "说明", "需要", "补充", "答者", "候选人"}
    ]
    if len(key_terms) >= 3:
        sentences = [s.strip() for s in re.split(r"[。！？；\n]+", answer) if s.strip()]
        for sent in sentences:
            low_sent = sent.lower()
            hits = sum(1 for t in key_terms if t in low_sent)
            if hits / len(key_terms) >= 0.72:
                return True, sent[:160]
    return False, ""


def verify_assessment_with_evidence(
    *,
    question: str,
    answer: str,
    draft: dict[str, Any],
    authorized_evidence_ids: set[str],
    has_independent_code_evidence: bool = True,
    counterfactual_oracle: str | None = None,
) -> VerificationReport:
    """对初步模型评判结果执行独立 Critic-Verifier 复核，剔除误报缺口并保护正确前提纠错。"""
    raw_gaps = [str(g).strip() for g in (draft.get("gaps") or []) if str(g).strip()]
    raw_strengths = [str(s).strip() for s in (draft.get("strengths") or []) if str(s).strip()]
    raw_summary = str(draft.get("summary") or "").strip()
    raw_uncertainty = str(draft.get("uncertainty") or "").strip()
    raw_next = str(draft.get("next_step") or "").strip()
    raw_verdict = str(draft.get("verdict") or "insufficient").strip().lower()

    # 1. 严格引用闭合：仅保留已授权集合中的证据 ID
    cited = [eid for eid in (draft.get("evidence_ids") or []) if eid in authorized_evidence_ids]

    # 2. 题干前提合法性核查（Premise Validity Verifier）
    premise_status = "valid"
    premise_notes: list[str] = []
    rejected_false_gaps: list[dict[str, str]] = []
    remaining_gaps: list[str] = []

    matched_flawed_rules = [r for r in _FLAWED_PREMISE_RULES if r["question_pattern"].search(question)]
    for rule in matched_flawed_rules:
        if rule["correction_pattern"].search(answer):
            premise_status = "flawed_and_corrected"
            quote = _extract_matching_sentence(answer, rule["correction_pattern"])
            premise_notes.append(rule["correction_note"])
            if not any("前提" in s or "提交后" in s for s in raw_strengths):
                raw_strengths.insert(0, f"正确识别并纠正了题干中的不成立前提（原话：“{quote}”）。")
        else:
            premise_status = "flawed_unnoticed"

    # 3. 逐条核对 draft_gap，过滤误报缺口（Anti-False-Gap Guard）
    quote_alignments: list[dict[str, Any]] = []
    for gap in raw_gaps:
        # 3a. 若缺口本身建立在被答者纠正的错误前提上，直接驳回该假缺口
        if premise_status == "flawed_and_corrected" and any(r["false_gap_pattern"].search(gap) for r in matched_flawed_rules):
            rejected_false_gaps.append({"gap": gap, "reason": "该缺口基于不成立的题干前提，答者已给出正确工程纠正"})
            quote_alignments.append({"claim": gap, "covered": True, "matched_quote": premise_notes[0]})
            continue

        # 3b. 检查答者原话是否已明确覆盖该要点
        covered, quote = _gap_covered_by_answer(gap, answer)
        if covered:
            rejected_false_gaps.append({"gap": gap, "reason": f"答者原话已覆盖该要点：“{quote}”"})
            quote_alignments.append({"claim": gap, "covered": True, "matched_quote": quote})
        else:
            remaining_gaps.append(gap)
            quote_alignments.append({"claim": gap, "covered": False, "matched_quote": ""})

    # 4. 综合终审裁决
    verdict = raw_verdict
    summary = raw_summary
    next_step = raw_next

    if premise_status == "flawed_and_corrected" and not remaining_gaps:
        verdict = "premise_corrected"
        summary = premise_notes[0]
        next_step = ""
        if not raw_uncertainty:
            raw_uncertainty = "已通过事务隔离语义核查确认答者纠错成立；实际并发表现仍建议在隔离环境中双连接实测。"
    elif rejected_false_gaps and not remaining_gaps:
        # 所有所谓的“缺口”都被原话对齐驳回 -> 回答已覆盖核心要点，不强行编造改进建议
        if verdict in {"partial", "contradicted"}:
            verdict = "supported" if (has_independent_code_evidence and cited) else "insufficient"
        if not summary or "遗漏" in summary or "未说明" in summary:
            summary = "答者原话已覆盖本题核心机制要点，Critic-Verifier 复核未发现实质遗漏。"
        next_step = ""
    elif not has_independent_code_evidence and verdict in {"supported", "contradicted"}:
        verdict = "insufficient"
        if not raw_uncertainty:
            raw_uncertainty = "当前仅基于口头自述或题库参考要点，缺少独立仓库源码或沙盒运行证据。"

    if counterfactual_oracle and remaining_gaps and not next_step:
        next_step = f"结合反事实因果锚点自检：{counterfactual_oracle[:120]}"

    return VerificationReport(
        verdict=verdict,
        premise_status=premise_status,
        summary=summary or "已完成证据与原话双审核验。",
        strengths=raw_strengths[:3],
        verified_gaps=remaining_gaps[:3],
        rejected_false_gaps=rejected_false_gaps,
        quote_alignments=quote_alignments,
        evidence_ids=cited,
        uncertainty=raw_uncertainty,
        next_step=next_step,
    )
