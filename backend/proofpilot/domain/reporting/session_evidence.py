"""复盘只读投影。冻结本场来源，使用最终确认的职责，不将试扫或教学片段写回履历。"""
from __future__ import annotations

import re

from proofpilot.domain import guide
from proofpilot.domain.candidate_materials import personal_scope

_MEASURE = re.compile(
    r"[0-9０-９%％]|(?:一|二|两|三|四|五|六|七|八|九|十|百|千|万|零)(?:倍|成|万|秒|毫秒|次|人|个)"
    r"|提升|降低|翻倍|减少|增[加长]|达到|成功率|百分之|主导|独立完成|显著|大幅|从未|全部|保证|始终|完全|绝对|杜绝|零故障"
)
_SELF = re.compile(r"^(?:我|本人|个人)?(?:只|仅|主要|实际|具体|独立)?(?:负责|维护|实现|检查|核对|设计|编写|参与|排查|开发|完成|优化|修复|验证|测试|接入|搭建)")
_OTHER = re.compile(rf"别人|他人|其他|同伴|同学|同事|队友|团队|我们|据说|听说|他负责|她负责|他们|她们|并非|{guide.DENIES_ROLE}"
                    r"|没做|没参与|未参与|并未|未负责|没有|未做|不负责|计划|将要|准备|可能|设想|假如|如果|假设|打算|希望|预计|我会|我想")


def claim_drafts(catalog):
    if catalog.scan_origin == "example":
        return []
    results = []
    for position, project in enumerate(catalog.projects):
        if project.ownership != "confirmed" or not project.contribution.strip():
            continue
        duty = project.contribution
        clauses = [s.strip() for s in re.split(r"[，。；\n,;]", duty) if s.strip()]
        accepted, gaps = [], []
        for clause in clauses:
            if _OTHER.search(clause) or personal_scope(clause) != clause or not _SELF.match(clause):
                gaps.append("需要核对实际执行人和参与范围")
            elif _MEASURE.search(clause):
                gaps.append("需要原始测量、比较条件或职责依据")
            elif clause:
                accepted.append(clause)
        results.append({"position": position, "name": project.name, "duty": duty,
                        "conservative": "，".join(accepted) + "。" if accepted else "",
                        "corrected": project.corrected, "gaps": list(dict.fromkeys(gaps))})
    return results


def evidence_paths(plan, answers, catalog, positions):
    """每条已提问的来源最多回到原答和同版片段。沿用已有定位符，绝不通过再搜索补出引用。"""
    goals = {s["id"]: s["objective_ref"] for s in plan.get("stages", []) if s.get("objective_ref")}
    evidence = {}
    for row in answers:
        decision = row.get("decision") or {}
        context = decision.get("context_summary") or {}
        target = catalog.entry(decision.get("project_id"))
        item = {"mode": context.get("mode"), "history": [], "code": []}
        if goal := goals.get(row.get("stage_id")):
            item["objective"] = {k: goal[k] for k in ("label", "source", "quote", "start") if k in goal}
        personal = (target and target.ownership == "confirmed" and catalog.scan_origin != "example")
        if target:
            item["project"] = {"name": target.name, "position": catalog.projects.index(target),
                               "ownership": target.ownership, "corrected": target.corrected,
                               "duty": target.contribution if personal else ""}
        if (not target or (personal and not target.corrected)) and decision.get("wording") == "generated":
            item["history"] = [{"turn_id": key, "position": positions[key]}
                               for key in decision.get("source_turn_ids", []) if key in positions and key != row["turn_id"]]
            if target and target.version and decision.get("source_version") == target.version[:40]:
                cited = set(decision.get("cited_code") or ())
                item["code"] = [{"path": p.path, "line": p.line, "excerpt": p.excerpt, "version": p.version}
                                for p in target.code if p.version == target.version and p.locator in cited]
        receipt = row.get("challenge_receipt")
        if receipt and receipt.get("verification") == "verified":
            item["receipt"] = {key: receipt.get(key) for key in (
                "run_id", "task_version", "case_scope_id", "passed_count", "total_count", "help_kind"
            )}
        evidence[row["turn_id"]] = item
    return evidence
