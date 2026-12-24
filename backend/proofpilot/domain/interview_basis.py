"""只读题卡。严格区分本题的引用、相关材料和程序执行结果。"""
from __future__ import annotations

from proofpilot.domain import (
    approach,
    interview_agenda,
    interview_catalog,
    interview_control,
    interview_policy,
    interview_runs,
    interview_topics,
    live_dialogue,
)


def explain(plan, stage, turns):
    sid = plan["session_id"]
    question, qid, last = interview_control.current_question(turns, sid, stage)
    catalog = interview_catalog.catalog_for(plan, turns, sid)
    target = interview_catalog.target_for(catalog, stage)
    rows = live_dialogue.active_records(turns, sid)
    decision = (last or {}).get("decision") or {}
    same_scope = (
        last and last.get("stage_id") == stage["id"]
        and decision.get("project_id") == (target.project_id if target else None)
    )
    if not same_scope:
        decision = {}
    goal = interview_control.GOALS.get(stage["id"], stage.get("reason", ""))
    reason = decision.get("reason") or stage.get("reason") or goal
    card = {
        "question_id": qid,
        "project": None,
        "sources": [],
        "goal": decision.get("target_label") or goal,
        "reason": reason,
        "policy": plan.get("agenda_policy", "legacy"),
        "scope": "本场岗位情境，不能由岗位要求推断本人经历。",
        "remaining": [],
        "discussed": [],
        "goals": interview_policy.goal_states(plan, turns),
        "trace": {k: decision["context_summary"][k] for k in
                  ("mode", "available", "read", "direct_ids", "not_read", "cited", "tool_calls", "excluded_project_turns", "stop_reason")
                  if k in (decision.get("context_summary") or {})},
    }
    receipt = (last or {}).get("challenge_receipt")
    check = (last or {}).get("source_check")
    if (last or {}).get("boundary_of"):
        verified = last.get("new_input_check")
        card.update(goal="解释样例与边界的差异", reason=last["summary"],
                    scope="仅核对 " + last["boundary_call"] if verified else "尚无新运行结果")
        if verified:
            card["sources"].append({"kind": "run", "label": "边界核对 · " + verified["run_id"][:10],
                                    "text": last["summary"]})
        return card
    if receipt or check:
        # 回场不扩大到整个仓库，不展示隐藏输入、源代码指纹或私有回执正文。
        if receipt and receipt.get("verification") == "unverified":
            card.update(scope="实战记录不完整或版本不一致，不能据此评价作答。",
                        goal="继续口述验证思路", reason="本次回执暂不能验证。")
            return card
        if receipt and receipt.get("verification") == "verified":
            card["sources"].append({
                "kind": "scope", "label": "核对执行范围与协助情况",
                "text": (f"题目版本 {receipt['task_version'][:10]} · 测试范围 {receipt['case_scope_id'][:10]} · "
                         f"运行 {receipt['run_id'][:10]}。{interview_runs.HELP[receipt['help_kind']]}。"),
            })
        card.update(scope="只核对本次运行，结论不适用于其他版本或全部场景。",
                    goal="解释这次执行能验证什么", reason="根据刚才的实际运行继续核对。")
        card["sources"].append({"kind": "run", "label": "本次执行",
                                "text": receipt["question"] if receipt else last.get("summary", "")})
        return card

    example = catalog.scan_origin == "example"
    if target:
        personal = target.ownership == "confirmed" and not example
        card["project"] = {
            "id": target.project_id,
            "name": target.name,
            "ownership": target.ownership,
            "contribution": target.contribution if personal else "",
            "version": target.version,
        }
        if example:
            card["scope"] = "本场包含示例，仅可用于假设和推演，不能当作本人贡献。"
        elif not personal:
            card["scope"] = interview_catalog.OWNERSHIP_LABEL[target.ownership] + "。不再引用原分工与实现。"
        elif target.contribution:
            card["scope"] = "来自你在本场确认的项目分工，代码片段本身不能证明作者身份。"
        else:
            card["scope"] = "项目分工尚未确认，仅作背景参考。"

    sources = card["sources"]
    if stage.get("probe"):
        probe = stage["probe"]
        if not target or target.ownership == "confirmed":
            sources.append({
                "kind": "example" if example else "source",
                "label": ("示例 · " if example else "题面 · ") + probe["path"],
                "text": "原函数和版本差异见题目下方的源码卡。",
            })
        if example:
            card["scope"] = "当前使用内置示例，不代表你的项目实现。"
    elif target and not example and target.ownership == "confirmed":
        cited = decision.get("cited_code") or []
        if cited:
            # 先按原题引用回读。不能用追问中的新词重新检索后冒充原有依据。
            allowed = {ref.locator: ref for ref in target.code if ref.version == target.version}
            for locator in cited:
                if ref := allowed.get(locator):
                    sources.append({
                        "kind": "cited_code",
                        "label": f"本题引用 · {ref.path}:{ref.line or '?'} · {ref.version[:12]}",
                        "text": ref.excerpt,
                    })
                else:
                    card["scope"] = "原引用与本场版本不符，暂不能展示。"
        elif stage["id"] in {"resume", "design", "knowledge"}:
            ref = interview_catalog.pick_code(catalog, target, [question])
            if ref:
                sources.append({
                    "kind": "related_code",
                    "label": f"相关实现 · {ref.path}:{ref.line or '?'} · {ref.version[:12]}",
                    "text": ref.excerpt,
                })
    bound = (plan["material"].get("project_sources") or {}).get(target.project_id) if target else None
    if bound and card["project"] and target.code and not target.corrected:
        card["project"].update(repository=bound.get("repository"), scan_id=bound["scan_id"])
    scope = bound.get("scope") if bound else plan["material"].get("read_scope")
    if target and target.code and target.ownership == "confirmed" and not example and scope:
        sources.append({"kind": "read_scope", "label": "仓库读取范围", "text": scope})
    if goal_ref := stage.get("objective_ref"):
        title = {"jd": "岗位材料原句", "priority": "本人选定重点", "role": "投递岗位"}[goal_ref["source"]]
        sources.append({"kind": "objective", "label": title + " · " + goal_ref["label"], "text": goal_ref["quote"]})
    if catalog.priority:
        sources.append({"kind": "priority", "label": "本场指定重点", "text": catalog.priority})
    if stage["id"] not in {"intro", "resume", "project"} and plan["profile"].get("jd"):
        sources.append({"kind": "role", "label": "本场岗位材料 · 仅供选题", "text": plan["profile"]["jd"]})
    if stage["id"] in interview_agenda.TECHNICAL and card["policy"] == interview_agenda.POLICY_VERSION:
        view = interview_agenda.restore(stage, rows, plan["profile"], target.project_id if target else None,
                                        known=approach.bound(plan))
        labels = {key: label for key, label, _ in interview_topics.TOPICS[stage["id"]]}
        card["remaining"] = [labels[key] for key, _ in view.options[:3]]
        card["discussed"] = [labels.get(key, "开场问题") for key in view.coverage]
    return card
