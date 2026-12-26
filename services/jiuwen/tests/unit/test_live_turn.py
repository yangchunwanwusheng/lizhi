"""Live answers generate only speech and a traceable action. No grade can bypass the review path."""

import re

import pytest

from workflows.contracts import Request
from workflows.nodes import check_output_node


def response(**change):
    values = {
        "purpose": "live_turn",
        "draft_basis": "evidence",
        "draft_open_point": "没说过",
        "draft_action": "ask",
        "draft_line": "订单已经写入，重试时如何判断是同一次请求？",
        "draft_evidence_ids": ["topic"],
        "authorized_ids": ["topic"],
        "used_ids": ["topic"],
        "allowed_actions": ["ask", "wait"],
    }
    return check_output_node(**{**values, **change})


def test_field_names_are_never_read_out():
    leaked = response(draft_reply="图片压缩能省传输时间。但还差一处，line就问那处。", draft_line="压到多小就看不清了？")
    assert leaked["payload"]["reply"] == "图片压缩能省传输时间。但还差一处。"
    whole = response(draft_reply="先改数据库是对的，加一个字段存下标识。line接着他说的插入数据那步，问前端怎么传。", draft_line="line=如果回调丢了，轮询查到的状态怎么保证是最新的？")
    assert whole["payload"]["reply"] == "先改数据库是对的，加一个字段存下标识。"
    assert whole["payload"]["line"] == "如果回调丢了，轮询查到的状态怎么保证是最新的？"
    kept = response(draft_line="你那张line图是怎么画的，reply字段又存了什么？")
    assert kept["payload"]["line"] == "你那张line图是怎么画的，reply字段又存了什么？"


def test_live_turn_is_compact_and_grounded():
    request = Request(
        purpose="live_turn",
        claim="技术交流",
        evidence=[{"id": "topic", "path": "经历", "excerpt": "回答"}],
    )
    assert request.purpose == "live_turn"
    result = response()
    assert result["ok"] and result["payload"]["action"] == "ask"
    assert not set(result["payload"]) & {"verdict", "score", "summary", "grade"}
    assert response(used_ids=[])["reason"] == "unread_citation"
    assert response(authorized_ids=[])["reason"] == "unauthorized_citation"


def test_live_actions_must_be_offered_and_receipts_are_required():
    assert response(draft_action="invite")["reason"] == "action_not_allowed"
    assert response(draft_action="invite", allowed_actions=["invite"])["ok"]
    assert response(draft_action="next")["reason"] == "action_not_allowed"
    assert (
        response(evidence_types={"run": "workbench_run"})["reason"] == "missing_review"
    )
    assert response(draft_line="  ")["reason"] == "output_schema_invalid"


def test_agenda_approves_only_topics_from_the_current_stage():
    assert response(draft_action="topic_a", allowed_actions=["topic_a", "topic_b"])[
        "ok"
    ]
    assert response(draft_action="topic_b")["reason"] == "action_not_allowed"


def test_live_probes_require_explicit_permission_and_read_evidence():
    """与普通提问使用相同的实际开放动作和证据校验。"""
    for name in ("observe", "tradeoff", "counterexample", "repair", "restore", "reconcile", "pivot"):
        assert response(draft_action=name)["reason"] == "action_not_allowed"
        cited = ["h1", "reply"] if name == "reconcile" else ["topic"]
        assert response(draft_action=name, allowed_actions=[name], draft_evidence_ids=cited, used_ids=cited, authorized_ids=cited)["ok"]
        assert response(draft_action=name, allowed_actions=[name], used_ids=[])["reason"] == "unread_citation"


def test_specialist_observations_do_not_become_candidate_evidence():
    allowed = ["pivot", "restore", "observe", "wait"]
    explicit = response(allowed_actions=allowed, draft_action="restore")
    assert explicit["ok"] and "open_point" not in explicit["payload"]
    assert response(allowed_actions=allowed, draft_action="restore", draft_line="那份")["reason"] == "incomplete_question"
    assert response(allowed_actions=allowed, draft_action="observe", draft_line="列表跳回")["reason"] == "incomplete_question"
    assert response(allowed_actions=allowed, draft_action="observe", draft_line="第二次点击过来的时候你是怎么")["reason"] == "incomplete_question"
    whole = response(allowed_actions=allowed, draft_action="observe", draft_line="第二次点击过来，后端先查什么")
    assert whole["ok"] and whole["payload"]["line"] == "第二次点击过来，后端先查什么？"
    assert response(allowed_actions=allowed, draft_basis="thinking", draft_action="wait", draft_line="好。")["ok"]


def test_voice_skips_extra_field_unless_the_condition_needs_follow_up():
    for medium in ("voice", "video"):
        assert response(allowed_actions=["observe", "pivot"], live_medium=medium, draft_action="observe", draft_open_point=None)["ok"]
    assert not response(allowed_actions=["observe", "pivot"], live_medium="text", draft_action="observe", draft_open_point=None)["ok"]
    checked = response(allowed_actions=["restore", "pivot"], live_medium="voice", draft_action="restore", draft_open_point=None)
    assert not checked["ok"] and checked["reason"] == "output_schema_invalid"
    assert response(allowed_actions=["ask"], draft_open_point=None)["ok"]


def test_reconciliation_needs_readable_origin_and_current_reply():
    material = ["h1", "h2", "reply", "job"]
    options = {
        "allowed_actions": ["observe", "pivot", "reconcile"],
        "draft_action": "reconcile",
        "used_ids": material,
        "authorized_ids": material,
    }
    for partial in (["h2", "reply"], ["h1"], ["reply"], ["job"]):
        assert response(**options, draft_evidence_ids=partial)["reason"] == "missing_anchor"
    assert response(**options, draft_evidence_ids=["h1", "reply"])["ok"]


def test_control_actions_are_exclusive_and_closed_gaps_cannot_be_reopened_by_a_probe():
    """读判和动作同时验证，工作流不把分类、观察或疑点当成用户原话。"""
    offered = ["wait", "rephrase", "pivot", "observe", "counterexample", "repair", "restore"]
    for basis, chosen in (("thinking", "wait"), ("clarification", "rephrase")):
        for action in offered:
            outcome = response(allowed_actions=offered, draft_basis=basis, draft_action=action)
            if action == chosen:
                assert outcome["ok"]
            else:
                assert outcome["reason"] == "action_basis_mismatch"
    for basis in ("unknown", "declined", "outside", "settled"):
        for action in offered:
            outcome = response(allowed_actions=offered, draft_basis=basis, draft_action=action)
            if action == "pivot":
                assert outcome["ok"] and not {"basis", "open_point"} & outcome["payload"].keys()
            else:
                assert outcome["reason"] == "action_basis_mismatch"
    for basis in ("proposal", "correction", "evidence", "claim"):
        assert response(allowed_actions=offered, draft_basis=basis, draft_action="observe")["ok"]
        for action in ("wait", "rephrase"):
            assert response(allowed_actions=offered, draft_basis=basis, draft_action=action)["reason"] == "action_basis_mismatch"
    assert response(allowed_actions=offered, draft_basis=None, draft_action="observe")["reason"] == "output_schema_invalid"


def test_joint_menu_cannot_emit_or_accept_a_contradictory_pair():
    """无新增证据却继续盘问曾导致真实跨场回答失败。"""
    from workflows.contracts import InquiryTurn

    allowed = ["pivot", "wait", "observe", "rephrase"]
    choices = InquiryTurn.moves(allowed)
    assert "settled.observe" not in choices and "thinking.observe" not in choices
    assert "evidence.counterexample" not in choices
    for invalid in ("settled.observe", "thinking.observe", "evidence.counterexample", "observe", None, []):
        assert response(allowed_actions=allowed, draft_move=invalid)["reason"] == "action_basis_mismatch"
    for move, (_, action) in choices.items():
        data = response(allowed_actions=allowed, draft_move=move, draft_action=None, draft_basis=None)
        assert data["ok"] and data["payload"]["action"] == action
        assert not {"basis", "move", "open_point"}.intersection(data["payload"])


def test_an_answer_to_a_different_condition_is_not_a_request_to_repeat():
    """没有正面回答时可以拉回原条件，发言仍应作为作答保留。"""
    from workflows.contracts import InquiryTurn

    allowed = ["wait", "rephrase", "pivot", "observe", "restore"]
    menu = InquiryTurn.moves(allowed)
    assert menu["candidate_asks.rephrase"] == ("clarification", "rephrase")
    assert "off_target.rephrase" not in menu and "off_target.wait" not in menu
    assert "off_target.restore" not in InquiryTurn.moves(["pivot", "observe"])
    for action in ("observe", "restore"):
        result = response(allowed_actions=allowed, draft_move="off_target." + action)
        assert result["ok"] and result["payload"]["action"] == action
        assert not {"basis", "move", "open_point"}.intersection(result["payload"])


def test_redirect_only_closes_another_off_target_answer_not_new_evidence():
    """同一待答条件已提示过，再次偏题应收束，新依据和主动澄清仍可继续。"""
    offered = ["pivot", "observe", "wait", "rephrase", "restore"]
    first = response(allowed_actions=offered, draft_move="off_target.observe")
    assert first["ok"] and first["payload"]["refocused"] is True
    for move in ("off_target.observe", "off_target.restore"):
        repeat = response(allowed_actions=offered, prior_refocus=True, draft_move=move)
        assert repeat["reason"] == "action_basis_mismatch"
    for move in ("off_target.pivot", "evidence.observe", "correction.restore", "candidate_asks.rephrase", "thinking.wait"):
        accepted = response(allowed_actions=offered, prior_refocus=True, draft_move=move)
        assert accepted["ok"] and not accepted["payload"].get("refocused")


def test_interrupted_question_offers_replay_and_definition_only_with_permission():
    """开放重播依赖本轮明确许可和已有澄清资格，不能扩大其它场景的权限。"""
    from workflows.contracts import workflow_inputs
    from workflows.nodes import validate_request_node

    request = Request(
        purpose="live_turn",
        live_medium="voice",
        claim="项目经历",
        answer="没听清",
        evidence=[{"id": "reply", "path": "本人", "excerpt": "没听清"}],
        candidates=[{"action": "rephrase", "eligible": True}, {"action": "wait", "eligible": True}],
    )
    assert response(draft_action="repeat", allowed_actions=["rephrase"])["reason"] == "action_not_allowed"
    for permission, eligible in [(False, True), (True, False), (True, True)]:
        request.allow_question_replay = permission
        request.candidates[0].eligible = eligible
        checked = validate_request_node(**workflow_inputs(request))
        actions = checked["allowed_actions"]
        assert ("rephrase" in actions) == (eligible and not permission)
        for name in ("repeat", "explain_term"):
            assert (name in actions) == (permission and eligible)
            if name in actions:
                assert response(allowed_actions=actions, draft_action=name)["ok"]
                assert response(allowed_actions=[*actions, "pivot"], draft_move="candidate_asks." + name)["ok"]
        assert request.candidates[0].action == "rephrase"
    request.purpose = "question"
    assert "repeat" not in {x["action"] for x in workflow_inputs(request)["candidates"]}


def test_text_premise_and_counterexample_have_distinct_contracts():
    """常规文字追问须明示前提，不能把判断的自由文本带入下一轮。"""
    from workflows.contracts import ConditionTurn, InquiryTurn, PremiseTurn, live_contract

    actions = ["observe", "pivot", "wait"]
    assert live_contract(actions) is PremiseTurn
    assert live_contract(actions, "voice") is InquiryTurn
    assert live_contract([*actions, "restore"], "video") is ConditionTurn
    for premise in ("做过", "没说过", "假设", "转场"):
        result = response(allowed_actions=actions, draft_move="evidence.observe", draft_open_point=premise)
        assert result["ok"] and "open_point" not in result["payload"]
    invalid = response(allowed_actions=actions, draft_move="evidence.observe", draft_open_point="假定已经上线")
    assert not invalid["ok"] and invalid["reason"] == "output_schema_invalid"
    assert response(allowed_actions=[*actions, "restore"], draft_move="evidence.restore",
                    draft_open_point="提交失败时消息是否可见")["ok"]


def test_declined_pivot_returns_only_a_control_marker():
    """只有模型判断明确拒谈且实际转向时才返回控制标记。"""
    for move, expected in [('declined.pivot', True), ('unknown.pivot', False), ('settled.pivot', False), ('evidence.pivot', False), ('evidence.observe', False)]:
        value = response(allowed_actions=['pivot', 'observe'], draft_move=move, draft_action=None, draft_basis=None)
        assert value['ok']
        assert (value['payload'].get('refusal_closed') is True) is expected
        assert 'basis' not in value['payload']


def test_refusal_control_survives_real_sdk_graph(monkeypatch, tmp_path):
    """真实SDK图只替换模型，检查控制信号通过工作流封装。"""
    import asyncio
    from openjiuwen.core.workflow import WorkflowComponent
    from workflows import graphs
    from workflows.runtime import WorkflowRuntime

    class SyntheticResult(WorkflowComponent):
        async def invoke(self, inputs, session, context):
            return {'move':'declined.pivot', 'line':'聊聊你做的记录。', 'evidence_ids':['reply']}

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(graphs, 'LLMComponent', lambda config: SyntheticResult())
    monkeypatch.setenv('BASE_URL', 'https://example.invalid/v1')
    monkeypatch.setenv('API_KEY', 'synthetic-local')
    monkeypatch.setenv('MODEL', 'synthetic-local')

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(Request(
                purpose='live_turn', mode='interview', live_medium='voice', claim='请继续交流。',
                evidence=[{'id':'reply', 'path':'本轮回答', 'excerpt':'不方便说客户名字。'}],
                candidates=[{'action':'pivot','eligible':True,'detail':'转到其他话题'},
                            {'action':'observe','eligible':True,'detail':'继续核对'}],
            ))
        finally:
            await runtime.stop()
    result = asyncio.run(execute())
    assert result['action'] == 'pivot' and result['refusal_closed'] is True
    assert not {'basis', 'open_point'}.intersection(result)


@pytest.mark.parametrize(("draft", "kept"), [
    # 二十八个英文词，说出来十秒左右。
    ({"line": "Since you send the full request, what specific log or metric did you check to confirm this approach actually prevented duplicate orders during the two-week canary?"}, True),
    # 依据整段照抄，不会说出口。
    ({"line": "你怎么确认没有重复下单？", "basis_quote": "each retry sends the full original request with the same id " * 4}, True),
    ({"line": "请你" + "再把刚才那一步从头到尾讲一遍，" * 12 + "好吗？"}, False),
    ({"line": "Could you walk me through " + "every single step that you took back then and " * 9 + "why?"}, False),
])
def test_a_question_is_limited_by_how_long_it_takes_to_say(monkeypatch, tmp_path, draft, kept):
    """英文场里追问长一点就让整轮报错。字段先过SDK的结构检查，所以要在真实的图里验，只换掉模型。"""
    import asyncio
    import json
    from types import SimpleNamespace

    from openjiuwen.core.workflow.components.llm import llm_comp

    from workflows.runtime import WorkflowRejectionError, WorkflowRuntime

    class FixedReply:
        def __init__(self, *_):
            pass

        async def invoke(self, messages):
            return SimpleNamespace(content=json.dumps({
                "move": "evidence.pivot", "open_point": "做过",
                "basis_quote": "the full original request", "evidence_ids": ["reply"], **draft}, ensure_ascii=False))

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(llm_comp, "Model", FixedReply)
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-local")
    monkeypatch.setenv("MODEL", "synthetic-local")

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(Request(
                purpose="live_turn", mode="interview", live_medium="text", claim="请继续交流。",
                evidence=[{"id": "reply", "path": "本轮回答", "excerpt": "Each retry sends the full original request with the same id."}],
                candidates=[{"action": "pivot", "eligible": True, "detail": "转到其他话题"},
                            {"action": "observe", "eligible": True, "detail": "继续核对"}],
            ))
        finally:
            await runtime.stop()

    if kept:
        result = asyncio.run(execute())
        assert result["line"] == draft["line"] and len(result["basis_quote"]) <= 160
    else:
        with pytest.raises(WorkflowRejectionError):
            asyncio.run(execute())


@pytest.mark.parametrize(("offered", "medium", "asked"), [
    (("observe", "pivot", "next"), "voice", True),
    (("observe", "pivot", "next"), "text", True),
    (("ask", "next"), "voice", True),
    (("observe", "pivot"), "voice", False),
    (("ask", "wait"), "text", False),
])
def test_pickup_is_requested_only_when_the_stage_can_change(monkeypatch, offered, medium, asked):
    """换环节先接住他刚讲的那段。平时不让模型多写一个用不上的字段，免得每一问都慢一点。"""
    import asyncio

    from openjiuwen.core.foundation.llm import ModelClientConfig, ModelRequestConfig

    from workflows import graphs

    seen = {}

    class Captured(Exception):
        pass

    def capture(**kwargs):
        seen.update(kwargs)
        raise Captured

    monkeypatch.setattr(graphs, "LLMCompConfig", capture)
    monkeypatch.setattr(graphs, "ToolComponent", lambda config: graphs.Start())

    async def build():
        graphs.build_workflow(graphs.GraphConfig(
            purpose="live_turn", live_actions=offered, live_medium=medium, evidence_ids=["reply"], has_history=False,
            model_client_config=ModelClientConfig(client_provider="OpenAI", api_key="x", api_base="http://127.0.0.1:9/v1"),
            # 和运行时一样，按这次请求选定的模型改一份。
            model_request_config=ModelRequestConfig(model="stub").model_copy(update={"model": "stub"}),
        ))

    with pytest.raises(Captured):
        asyncio.run(build())
    schema, prompt = seen["output_config"], str(seen["template_content"])
    assert ("bridge" in schema["properties"]) is asked and ("bridge" in prompt) is asked
    # 例句写成一句现成的问话，模型会原样念出来，和他刚讲的对不上。
    assert not re.findall(r"[‘“「][^’”」]{3,40}[？?][’”」]", prompt)
    # 严格结构里列出的字段必须全在required里，少一个网关就拒收。
    assert list(schema["properties"]) == schema["required"]


def test_pickup_goes_out_only_with_a_move():
    bridge = "好，漏掉的单子靠每晚对账补回来，我清楚了。"
    moved = response(draft_action="next", allowed_actions=["ask", "next"], draft_bridge=bridge)
    assert moved["ok"] and moved["payload"]["bridge"] == bridge
    assert "bridge" not in response(allowed_actions=["ask", "next"], draft_bridge=bridge)["payload"]
    # 没写也不能丢掉整轮回复，业务侧会补一句。
    assert response(draft_action="next", allowed_actions=["next"])["payload"]["bridge"] == ""


def test_new_evidence_is_bound_to_the_current_observation_or_correction():
    """没有本次原话或只有猜测、拒谈时不能继续这条线。"""
    offered = ["new_evidence", "pivot", "reconcile"]
    assert response(allowed_actions=offered, draft_move="evidence.new_evidence")["reason"] == "missing_current_answer"
    for basis in ["thinking", "unknown", "proposal", "declined", "outside", "settled", "claim"]:
        assert response(allowed_actions=offered, draft_move=basis + ".new_evidence")["reason"] == "action_basis_mismatch"
    for basis in ["correction", "evidence"]:
        result = response(allowed_actions=offered, draft_move=basis + ".new_evidence",
                          draft_evidence_ids=["reply"], authorized_ids=["reply"], used_ids=["reply"])
        assert result["ok"] and result["payload"]["action"] == "new_evidence"
