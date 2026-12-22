"""题卡只转引实际用于该追问的代码，核对版本与分工。"""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from proofpilot.domain import interview_basis, interview_catalog, live_dialogue


def fixture_plan():
    duty = "我负责订单台的提交事务和状态查询。"
    stage = dict(id="design", title="系统设计", minutes=8, host="技术负责人", opening="提交事务怎样处理？")
    plan = dict(session_id="s", live={"kind": "full"}, stages=[stage], profile=dict(role="开发", company="", jd="", goal=""),
                material=dict(origin="repository", commit="a" * 40, claim=duty,
                              dossier={"projects": [
                                  dict(id="order", name="订单台", contribution=duty),
                                  dict(id="stock", name="库存台", contribution="我负责库存扣减与回滚。"),
                              ]},
                              code_audits=[dict(claim=duty, evidence=[
                                  dict(path="src/order.py", line=10, excerpt="def submit_transaction():\n    return 'commit'"),
                                  dict(path="src/order.py", line=30, excerpt="def query_status():\n    return 'pending'"),
                              ])]))
    stage["project_id"] = interview_catalog.catalog_for(plan).projects[0].project_id
    return plan, stage


async def response(monkeypatch, cited, line="提交失败后怎样判断事务状态？", delegated=True):
    monkeypatch.setenv("STUDIO_EVIDENCE_SELECTION", "1" if delegated else "0")
    monkeypatch.setattr(live_dialogue, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    plan, stage = fixture_plan()
    seen = {}
    async def generate(purpose, mid, instruction, evidence, **kw):
        seen.update({e["id"]: e["excerpt"] for e in evidence})
        used = [key for key in seen if not key.startswith("code") or key == (cited or "code")]
        return dict(action="observe", line=line, evidence_ids=["reply", cited] if cited else ["reply"],
                    retrieval_used_ids=used, retrieval_tool_calls=len(used))
    body = SimpleNamespace(answer="我负责提交事务。", correction_of=None, interaction_mode="text", oral_only=False)
    result = await live_dialogue.respond("m", plan, stage, [], stage["opening"], body,
                                         dict(index=0, elapsed=98, budget_seconds=480, spent_seconds=98),
                                         None, generate)
    return plan, stage, [dict(result, session_id="s", turn_id="turn1")], seen


@pytest.mark.parametrize("cited", ["code", "code_alt1"])
async def test_card_uses_cited_implementation(monkeypatch, cited):
    plan, stage, turns, seen = await response(monkeypatch, cited)
    assert "code" in seen and "code_alt1" in seen
    card = interview_basis.explain(plan, stage, turns)

    sources = [s for s in card["sources"] if s["kind"] == "cited_code"]
    assert len(sources) == 1
    symbol = "submit_transaction" if "submit_transaction" in seen[cited] else "query_status"
    other = "query_status" if symbol == "submit_transaction" else "submit_transaction"
    assert symbol in sources[0]["text"] and other not in sources[0]["text"]
    catalog = interview_catalog.catalog_for(plan)
    target = interview_catalog.target_for(catalog, stage)
    assert other in interview_catalog.pick_code(catalog, target, [other]).excerpt
    turns[0]["followup_question"] = other
    again = interview_basis.explain(plan, stage, turns)
    assert [s for s in again["sources"] if s["kind"] == "cited_code"] == sources


@pytest.mark.parametrize("change", ["version", "ownership", "project"])
async def test_card_refuses_stale_or_wrong_scope(monkeypatch, change):
    plan, stage, turns, _ = await response(monkeypatch, "code")
    plan, stage = deepcopy(plan), deepcopy(stage)
    if change == "version":
        plan["material"]["commit"] = "b" * 40
    elif change == "ownership":
        plan["material"]["dossier"]["projects"][0]["ownership"] = "teammate"
    else:
        stage["project_id"] = interview_catalog.catalog_for(plan).projects[1].project_id
    card = interview_basis.explain(plan, stage, turns)
    assert not any(s["kind"] == "cited_code" for s in card["sources"])


async def test_uncited_and_guard_replaced_questions_do_not_claim_code(monkeypatch):
    plan, stage, turns, _ = await response(monkeypatch, None)
    card = interview_basis.explain(plan, stage, turns)
    assert not any(s["kind"] == "cited_code" for s in card["sources"])
    assert any(s["kind"] == "related_code" for s in card["sources"])
    plan, stage, turns, _ = await response(monkeypatch, "code_alt1", "题意里写了同任务去重，如何实现？")
    assert turns[0]["decision"]["wording_reason"] == "unverified_reference"
    card = interview_basis.explain(plan, stage, turns)
    assert not any(s["kind"] == "cited_code" for s in card["sources"])


async def test_context_summary_separates_direct_and_delegated_without_content(monkeypatch):
    import json
    for delegated in (False, True):
        _, _, turns, seen = await response(monkeypatch, "code", delegated=delegated)
        summary = turns[0]["decision"]["context_summary"]
        assert summary["mode"] == ("delegated" if delegated else "direct")
        assert summary["read_count"] == len(summary["read"])
        assert ("code_alt1" in seen) is delegated
        assert (summary["read_count"] > 0) is delegated
        assert "code" in summary["cited"]
        serialized = json.dumps(summary, ensure_ascii=False)
        for private in ("submit_transaction", "src/order.py", "我负责提交事务", "commit"):
            assert private not in serialized
    _, _, turns, _ = await response(monkeypatch, "code_alt1", "题意里写了同任务去重，如何实现？")
    assert turns[0]["decision"]["context_summary"]["cited"] == []
