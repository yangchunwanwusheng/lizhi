"""契约与节点纯逻辑单测：不依赖真实模型与网络。"""

import importlib
import sys
from pathlib import Path

import pydantic
import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # services/jiuwen 根，保证 workflows/agents 可导入

contracts = importlib.import_module("workflows.contracts")
nodes = importlib.import_module("workflows.nodes")
retrieval = importlib.import_module("agents.retrieval")


def _request(**overrides) -> contracts.Request:
    fields = {
        "request_id": "req-1",
        "claim": "实现了 JWT 登录",
        "evidence": [{"id": "e1", "path": "auth.py", "excerpt": "HS256 签名"}],
    }
    fields.update(overrides)
    return contracts.Request(**fields)


def test_request_defaults_keep_legacy_payload_valid():
    """旧后端只发 question/assessment 最小字段时必须可解析，新字段取安全默认。"""

    request = _request(purpose="assessment", answer="我实现了登录")
    assert request.mode == "interview"
    assert request.budget.max_tool_calls == 8
    assert request.candidates == []
    inputs = contracts.workflow_inputs(request)
    assert inputs["purpose"] == "assessment" and inputs["max_tool_calls"] == 8


def test_budget_bounds_reject_extremes():
    with pytest.raises(pydantic.ValidationError):
        _request(budget={"max_tool_calls": 0})
    with pytest.raises(pydantic.ValidationError):
        _request(budget={"total_timeout_s": 999})


def test_duplicate_evidence_id_rejected_by_validate_node():
    with pytest.raises(ValueError):
        nodes.validate_request_node(
            claim="c",
            evidence=[
                {"id": "e1", "path": "a", "excerpt": "x"},
                {"id": "e1", "path": "b", "excerpt": "y"},
            ],
        )


def test_validate_node_requires_claim_and_evidence():
    with pytest.raises(ValueError):
        nodes.validate_request_node(claim="   ", evidence=[{"id": "e1", "path": "a", "excerpt": "x"}])
    with pytest.raises(ValueError):
        nodes.validate_request_node(claim="c", evidence=[])


def test_question_rubric_allows_a_training_assessment_without_project_claim():
    evidence = [{"id": "q1", "path": "题库参考", "excerpt": "核对工具调用的结果关联", "source_type": "question_rubric"}]
    request = _request(
        purpose="assessment",
        mode="training",
        question="如何关联工具调用与结果？",
        claim="",
        evidence=evidence,
    )
    result = nodes.validate_request_node(**contracts.workflow_inputs(request))
    assert result["claim"] == ""
    assert result["evidence_types"] == {"q1": "question_rubric"}

    with pytest.raises(ValueError, match="Invalid question rubric context"):
        nodes.validate_request_node(**{**contracts.workflow_inputs(request), "purpose": "question"})
    with pytest.raises(ValueError, match="Invalid question rubric context"):
        nodes.validate_request_node(**{**contracts.workflow_inputs(request), "mode": "interview"})


def test_validate_node_normalizes_mode_and_candidates():
    payload = nodes.validate_request_node(
        claim="c",
        mode="training",
        history=["q1", "a1"],
        evidence=[{"id": "e1", "path": "auth.py", "excerpt": "x"}],
    )
    assert payload["mode_hint"].startswith("训练")
    assert payload["history_text"] == "- q1\n- a1"
    assert payload["ids"] == ["e1"]


def _check(**overrides) -> dict:
    fields = {
        "purpose": "question",
        "authorized_ids": ["e1"],
        "used_ids": ["e1"],
        "evidence_paths": {"e1": "auth.py"},
        "draft_question": "JWT 的签名密钥如何管理？",
        "draft_evidence_ids": ["e1"],
        "draft_uncertainty": "密钥存储方式未见于证据",
    }
    fields.update(overrides)
    return nodes.check_output_node(**fields)


def test_check_node_accepts_valid_citations():
    verdict = _check()
    assert verdict["ok"] is True
    assert verdict["payload"]["retrieval_used_ids"] == ["e1"]


def test_check_node_rejects_unread_citation():
    verdict = _check(draft_evidence_ids=["e2"])
    assert verdict["ok"] is False and "未读取" in verdict["error"]


def test_check_node_rejects_unauthorized_citation():
    verdict = _check(draft_evidence_ids=["e1"], used_ids=["e1"], authorized_ids=["other"])
    assert verdict["ok"] is False and "越权" in verdict["error"]


def test_check_node_rejects_structure_violation():
    verdict = _check(draft_question="短")  # 低于 Question.min_length
    assert verdict["ok"] is False and "结构" in verdict["error"]


def test_check_node_propagates_retrieval_failure():
    verdict = _check(retrieve_error_code=189001, retrieve_error_message="boom")
    assert verdict["ok"] is False and "检索子任务失败" in verdict["error"]


def test_check_node_downgrades_self_declared_assessment():
    """仅用户自述证据时，supported 必须被确定性降级为 insufficient。"""

    verdict = _check(
        purpose="assessment",
        evidence_paths={"e1": "用户确认的项目经历（尚无独立佐证）"},
        draft_summary="候选人自述实现了 JWT 登录流程",
        draft_verdict="supported",
        draft_evidence_ids=["e1"],
        draft_strengths=["自述完整"],
        draft_gaps=["无独立佐证"],
        draft_next_step="补充代码仓库证据",
        draft_uncertainty="仅有自述，需要更多佐证",
    )
    assert verdict["ok"] is True
    assert verdict["payload"]["verdict"] == "insufficient"


def test_check_node_action_allows_empty_citations():
    verdict = _check(
        purpose="action",
        draft_action="stop",
        draft_reason="当前证据不足以支撑进一步追问",
        draft_evidence_ids=[],
        draft_uncertainty="材料不足",
    )
    assert verdict["ok"] is True


def test_evidence_reader_budget_and_unknown_id():
    records = {
        "e1": {"id": "e1", "path": "a", "excerpt": "x"},
        "e2": {"id": "e2", "path": "b", "excerpt": "y"},
    }
    used: list[str] = []
    counters = {"calls": 0, "unknown": 0}
    reader = retrieval.make_evidence_reader(records, used, counters, max_tool_calls=1)
    assert reader("e1")["id"] == "e1"
    with pytest.raises(retrieval.RetrievalBudgetExceeded):
        reader("e2")
    fresh: list[str] = []
    unknown = retrieval.make_evidence_reader(records, fresh, {"calls": 0, "unknown": 0}, max_tool_calls=8)
    with pytest.raises(ValueError):
        unknown("nope")


def test_response_envelope_shapes():
    request = _request(trace_id="t-1")
    envelope = contracts.response_envelope(request, started_at=contracts.time.monotonic())
    assert envelope["engine"] == "openjiuwen"
    assert envelope["trace_id"] == "t-1"
    assert set(envelope["usage"]) == {"elapsed_ms"}
    assert envelope["prompt_version"] == contracts.PROMPT_VERSION


def test_check_node_rejects_tool_budget_exceeded():
    """图内预算双保险：检索工具调用数超过预算时裁决拒绝（对应 P1-1 修复）。"""

    verdict = _check(retrieval_tool_calls=9, max_tool_calls=8)
    assert verdict["ok"] is False and "超预算" in verdict["error"]


def test_check_node_action_empty_citation_requires_stop():
    """action 无引用时唯一合法行动是 stop；其他行动确定性拒绝（对应 P2-2 修复）。"""

    rejected = _check(
        purpose="action",
        allowed_actions=["train", "stop"],
        draft_action="train",
        draft_reason="建议训练一道相关题目",
        draft_evidence_ids=[],
        draft_uncertainty="材料不足，需要更多佐证才能确认",
    )
    assert rejected["ok"] is False and "只能是 stop" in rejected["error"]
    stopped = _check(
        purpose="action",
        draft_action="stop",
        draft_reason="当前证据不足以支撑进一步追问",
        draft_evidence_ids=[],
        draft_uncertainty="材料不足，需要更多佐证才能确认",
    )
    assert stopped["ok"] is True


def test_retrieval_invariants_enforced_after_swallowed_exceptions():
    """SDK 批处理层吞掉工具异常后，返回前复查必须重新强制（对应 P1-1 修复）。"""

    with pytest.raises(retrieval.RetrievalViolationError, match="no evidence read"):
        retrieval.enforce_retrieval_invariants({"calls": 0, "unknown": 0}, {"output": "未经读取的摘要"}, 8)
    clean = {"calls": 2, "unknown": 0}
    retrieval.enforce_retrieval_invariants(clean, {"output": "ok", "result_type": "answer"}, 8)
    with pytest.raises(retrieval.RetrievalBudgetExceeded):
        retrieval.enforce_retrieval_invariants({"calls": 9, "unknown": 0}, {"output": "ok"}, 8)
    with pytest.raises(retrieval.RetrievalViolationError):
        retrieval.enforce_retrieval_invariants({"calls": 2, "unknown": 1}, {"output": "ok"}, 8)
    with pytest.raises(retrieval.RetrievalViolationError):
        retrieval.enforce_retrieval_invariants({"calls": 2, "unknown": 0}, {"output": "x", "result_type": "error"}, 8)


def test_evidence_reader_counts_unknown_attempts():
    """未知 ID 尝试被闭包记录（异常会被 SDK 吞掉，计数是复查的依据）。"""

    records = {"e1": {"id": "e1", "path": "a", "excerpt": "x"}}
    used: list[str] = []
    counters = {"calls": 0, "unknown": 0}
    reader = retrieval.make_evidence_reader(records, used, counters, max_tool_calls=8)
    with pytest.raises(ValueError):
        reader("nope")
    assert counters == {"calls": 1, "unknown": 1} and used == []


def test_check_node_action_must_be_in_candidates():
    """action 必须属于候选集合或 stop；候选外行动即使引用合法证据也拒绝（PR#8 P2）。"""

    outside = _check(
        purpose="action",
        allowed_actions=["train", "stop"],
        draft_action="deploy_to_prod",
        draft_reason="建议部署生产环境验证",
        draft_evidence_ids=["e1"],
        draft_uncertainty="部署风险未在证据中覆盖，需要更多佐证",
    )
    assert outside["ok"] is False and "不在候选集合" in outside["error"]

    inside = _check(
        purpose="action",
        allowed_actions=["train", "stop"],
        draft_action="train",
        draft_reason="证据显示 JWT 实现存在过期处理缺口，建议训练相关题目",
        draft_evidence_ids=["e1"],
        draft_uncertainty="训练收益是启发估计，不是实测增益",
    )
    assert inside["ok"] is True


def test_check_node_action_empty_candidates_rejects_non_stop_with_citations():
    """空候选时 allowed_actions 只有 stop：有引用的非 stop 行动同样拒绝。"""

    rejected = _check(
        purpose="action",
        allowed_actions=["stop"],
        draft_action="train",
        draft_reason="尽管没有候选列表，仍建议训练",
        draft_evidence_ids=["e1"],
        draft_uncertainty="无候选时仅允许停止，这是确定性约束",
    )
    assert rejected["ok"] is False and "不在候选集合" in rejected["error"]


def test_validate_node_builds_allowed_actions():
    """只有显式允许的候选进入白名单，stop 始终保留且不重复。"""

    payload = nodes.validate_request_node(
        claim="c",
        evidence=[{"id": "e1", "path": "a", "excerpt": "x"}],
        candidates=[
            {"action": "blocked_missing"},
            {"action": "review", "eligible": True},
            {"action": "blocked_false", "eligible": False},
            {"action": "blocked_none", "eligible": None},
            {"action": "blocked_zero", "eligible": 0},
            {"action": "blocked_str", "eligible": "false"},
            {"action": "stop", "eligible": True},
        ],
    )
    assert payload["allowed_actions"] == ["review", "stop"]
    for blocked in ("blocked_missing", "blocked_false", "blocked_none", "blocked_zero", "blocked_str"):
        assert blocked not in payload["candidates_json"]
    empty = nodes.validate_request_node(claim="c", evidence=[{"id": "e1", "path": "a", "excerpt": "x"}])
    assert empty["allowed_actions"] == ["stop"]


@pytest.mark.parametrize("eligible", ["true", "false", "1", 1, 0, None])
def test_candidate_request_rejects_non_boolean_eligibility(eligible):
    """请求入口拒绝宽松布尔转换，非布尔标记不会进入工作流。"""
    with pytest.raises(pydantic.ValidationError) as exc:
        _request(purpose="action", candidates=[{"action": "train", "eligible": eligible}])
    assert exc.value.errors()[0]["loc"] == ("candidates", 0, "eligible")


def test_candidate_request_exposes_only_explicitly_allowed_actions():
    """经过请求模型与图输入装配，缺省和明确拒绝的候选都不可提案。"""
    request = _request(
        purpose="action",
        candidates=[
            {"action": "missing"},
            {"action": "ineligible", "eligible": False},
            {"action": "train", "eligible": True},
        ],
    )
    payload = nodes.validate_request_node(**contracts.workflow_inputs(request))
    assert payload["allowed_actions"] == ["train", "stop"]
    assert "missing" not in payload["candidates_json"]
    assert "ineligible" not in payload["candidates_json"]


def test_source_type_cannot_be_upgraded_by_display_path():
    """自述改名成源码路径也不能获得独立证据身份。"""
    fields = {
        "purpose": "assessment",
        "draft_summary": "这是一段用户自己的项目描述",
        "draft_verdict": "supported",
        "draft_strengths": [],
        "draft_gaps": [],
        "draft_next_step": "请补充独立代码证据",
        "draft_uncertainty": "还没有足够的独立支持材料",
    }
    for source_type in ("self_declared", "unknown"):
        result = _check(
            **fields,
            evidence_types={"e1": source_type},
            evidence_paths={"e1": "auth.py"},
        )
        assert result["payload"]["verdict"] == "insufficient"
    result = _check(**fields, evidence_types={"e1": "repository"})
    assert result["payload"]["verdict"] == "supported"


@pytest.mark.parametrize(("prior", "observation", "change"), [
    ("contradicted", "supports_claim", "retract"), ("contradicted", "refutes_claim", "confirm"),
    ("supported", "supports_claim", "confirm"), ("supported", "refutes_claim", "retract"),
    ("supported", "inconclusive", "unresolved"), ("insufficient", "supports_claim", "unresolved"),
])
def test_workbench_review_compares_with_the_actual_prior_verdict(prior, observation, change):
    review = _check(purpose="interview_turn", prior_verdict=prior, evidence_types={"e1": "workbench_run"},
                    draft_retained_quote="", draft_next_action="clarify", draft_prior_claim_test=observation,
                    draft_change_reason="本次测试对应同一输入。", draft_summary="本次已核实提交的输出。",
                    draft_verdict="supported", draft_strengths=[], draft_gaps=[], draft_next_step="")
    assert review["payload"]["previous_change"] == change


@pytest.mark.parametrize(("readiness", "state", "action"), [
    ("practice_permitted", "runnable_gap", "challenge"), ("practice_permitted", "target_unclear", "clarify"),
    ("oral_only", "runnable_gap", "clarify"), ("speaking", "resolved", "wait"),
    ("unspecified", "runnable_gap", "clarify"), ("practice_permitted", "resolved", "advance"),
])
def test_interview_action_needs_consent_and_discriminating_evidence(readiness, state, action):
    assessed = _check(purpose="interview_turn", evidence_types={"e1":"repository"},
                      draft_readiness=readiness, draft_evidence_state=state, draft_feasible_outputs=["0", "1"], draft_retained_quote="",
                      draft_change_reason="", draft_summary="本次判断有待核对。", draft_verdict="insufficient",
                      draft_strengths=[], draft_gaps=[], draft_next_step="")
    assert assessed["payload"]["next_action"] == action


@pytest.mark.parametrize("readiness,basis,action", [
    ("speaking","verify_boundary","wait"), ("oral_only","verify_boundary","clarify"),
    ("unspecified","verify_boundary","challenge"), ("practice_permitted","explain_revision","clarify"),
    ("practice_permitted","clarify_value","clarify"),
])
def test_scoped_prediction_must_respect_speaking_and_oral_only(readiness,basis,action):
    result = _check(purpose="interview_turn", evidence_types={"e1":"repository"}, allowed_actions=[basis],
                    draft_readiness=readiness, draft_evidence_state="resolved", draft_feasible_outputs=[],
                    draft_retained_quote="", draft_change_reason="", draft_summary="核对刚提出的输入。",
                    draft_verdict="insufficient",draft_strengths=[],draft_gaps=[],draft_next_step="")
    assert result["payload"]["next_action"] == action


@pytest.mark.parametrize("condition,belief,retention,expect", [
    ("同任务同请求号但内容不同","当成重放或必须合并","没说明或仅引用他人","ignore_payload"),
    ("同任务同请求号但内容不同","拒绝冲突","保留第一次指纹","none"),
    ("同任务同请求号但内容不同","没说明或仅引用他人","没说明或仅引用他人","none"),
    ("跨任务复用编号","当成重放或必须合并","没说明或仅引用他人","global_id"),
    ("冲突后的存储状态","拒绝冲突","用最后一次指纹覆盖","overwrite"),
    ("冲突后的存储状态","拒绝冲突","保留第一次指纹","none"),
])
def test_the_topic_alone_does_not_imply_an_incorrect_belief(condition,belief,retention,expect):
    result = _check(purpose="interview_turn", evidence_types={"e1":"repository"},
                    draft_retry_condition=condition,draft_retry_belief=belief,
                    draft_retry_retention=retention,
                    draft_readiness="unspecified",draft_evidence_state="target_unclear",draft_feasible_outputs=[],
                    draft_retained_quote="", draft_change_reason="",draft_summary="核对冲突的处理分支。",
                    draft_verdict="insufficient",draft_strengths=[],draft_gaps=[],draft_next_step="")
    assert result["payload"]["retry_focus"] == expect
    assert "retry_belief" not in result["payload"]
    assert "retry_retention" not in result["payload"]


@pytest.mark.parametrize(("outputs", "expected"), [(["3", "3"], "advance"), (["3"], "advance"), ([], "clarify")])
def test_cannot_propose_practice_without_competing_outputs(outputs, expected):
    review = _check(purpose="interview_turn", evidence_types={"e1": "repository"},
                    draft_readiness="practice_permitted", draft_evidence_state="runnable_gap",
                    draft_feasible_outputs=outputs, draft_retained_quote="", draft_change_reason="",
                    draft_summary="已有代码绑定。", draft_verdict="supported",
                    draft_strengths=[], draft_gaps=[], draft_next_step="")
    assert review["payload"]["next_action"] == expected


def test_different_snapshot_cannot_overturn_the_original_verdict():
    cross = _check(purpose="interview_turn", prior_verdict="supported", prior_snapshot="repo:3", run_snapshot="lab:8",
                   evidence_types={"e1": "workbench_run"}, draft_retained_quote="", draft_next_action="clarify",
                   draft_prior_claim_test="refutes_claim", draft_change_reason="新提交产生了不同结果。",
                   draft_summary="已经核对本次输出。", draft_verdict="supported", draft_strengths=[], draft_gaps=[], draft_next_step="")
    assert cross["payload"]["previous_change"] == "unresolved" and "repo:3" in cross["payload"]["change_reason"]


def test_unresolved_duplicate_outputs_prompt_for_a_distinguishing_observation():
    review = _check(purpose="interview_turn", evidence_types={"e1": "repository"},
                    draft_readiness="practice_permitted", draft_evidence_state="runnable_gap",
                    draft_feasible_outputs=["same", "same"], draft_retained_quote="", draft_change_reason="",
                    draft_summary="部署绑定未知。", draft_verdict="insufficient", draft_strengths=[],
                    draft_gaps=[], draft_next_step="需要去实战验证。")
    assert review["payload"]["next_action"] == "clarify"
    assert "区分" in review["payload"]["next_step"]


def test_withdrawal_requires_first_person_speech_and_a_thinking_request():
    assert nodes._withdraws_and_requests_time("输出是零。我收回刚才的结论，让我想一下。")
    assert not nodes._withdraws_and_requests_time("他说『我收回刚才的结论，让我想一下』。")
    assert not nodes._withdraws_and_requests_time("我收回刚才的结论，实际输出是一。")


def test_question_and_source_identity_survive_request_projection():
    request = _request(
        question="为什么使用唯一约束？",
        mode="training",
        evidence=[
            {
                "id": "e1",
                "path": "db.py",
                "excerpt": "UNIQUE",
                "source_type": "repository",
            }
        ],
    )
    prepared = nodes.validate_request_node(**contracts.workflow_inputs(request))
    assert prepared["question"] == "为什么使用唯一约束？"
    assert prepared["evidence_types"] == {"e1": "repository"}


def test_assessment_uncertainty_accepts_short_text_and_rejects_blank():
    """短中文可以表达真实局限，缺失或空白仍不能通过。"""
    from workflows.contracts import Assessment

    draft = {
        "summary": "回答包含明确的实现步骤。",
        "verdict": "insufficient",
        "evidence_ids": ["e1"],
        "strengths": [],
        "gaps": ["缺少并发实测"],
        "next_step": "补充并发测试记录",
    }
    assert Assessment.model_validate({**draft, "uncertainty": "缺实测"}).uncertainty == "缺实测"
    with pytest.raises(ValidationError):
        Assessment.model_validate({**draft, "uncertainty": "   "})


def test_assessment_next_step_empty_is_explicit_and_nonempty_remains_validated():
    from pydantic import ValidationError

    from workflows.contracts import Assessment

    fields = {
        "summary": "回答准确说明了数据处理。",
        "verdict": "supported",
        "evidence_ids": ["e1"],
        "strengths": ["解释了处理方式。"],
        "gaps": [],
        "next_step": "",
        "uncertainty": "仅核对静态代码。",
    }
    assert Assessment.model_validate(fields).next_step == ""
    for invalid in (None, "   ", "太短"):
        with pytest.raises(ValidationError):
            Assessment.model_validate({**fields, "next_step": invalid})
    del fields["next_step"]
    with pytest.raises(ValidationError):
        Assessment.model_validate(fields)


def test_generation_model_routes_are_deployment_choices_only(monkeypatch):
    monkeypatch.setenv("MODEL", "fast")
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", "coach")
    monkeypatch.setenv("STUDIO_PROBE_MODEL", "specialist")
    plans = [{"action": "pivot", "eligible": True}]
    for purpose in ("episode_review", "practice_compare", "session_notes"):
        request = _request(purpose=purpose, claim="换用其它模型")
        assert contracts.generation_model(request) == "coach"
        assert contracts.response_envelope(request, contracts.time.monotonic())["model"] == "coach"
    assert contracts.generation_model(_request(purpose="live_turn", candidates=plans)) == "specialist"
    assert contracts.generation_model(_request(purpose="live_turn")) == "fast"
    assert contracts.generation_model(_request(purpose="live_turn", candidates=[{"action": "pivot"}])) == "fast"
    assert contracts.generation_model(_request(purpose="question", candidates=plans)) == "fast"
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", " ")
    monkeypatch.setenv("BASE_URL", "https://api.deepseek.com")
    assert contracts.generation_model(_request(purpose="episode_review")) == "fast"
    assert contracts.os.environ["MODEL"] == "fast"


@pytest.mark.parametrize(("base", "gateway", "bailian"), [
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", "", True),
    ("http://127.0.0.1:9000/compatible-mode/v1", "http://127.0.0.1:9000/", True),
    ("https://api.siliconflow.cn/v1", "", False),
    ("https://dashscope.aliyuncs.com.example.net/v1", "", False),
    ("http://127.0.0.1:9000/v1", "", False),
    ("", "", False),
])
def test_only_bailian_gets_a_stronger_model_without_being_asked(monkeypatch, base, gateway, bailian):
    """换别家服务只用改地址、密钥和型号。那边没有百炼的型号，请求过去只会失败。"""
    for name, value in {"MODEL": "mine", "BASE_URL": base, "DASHSCOPE_URL": gateway, "STUDIO_PROBE_MODEL": "", "STUDIO_REVIEW_MODEL": ""}.items():
        monkeypatch.setenv(name, value)
    want = "qwen3.7-plus-2026-05-26" if bailian else "mine"
    assert contracts.generation_model(_request(purpose="episode_review")) == want
    assert contracts.generation_model(_request(purpose="live_turn", candidates=[{"action": "pivot", "eligible": True}])) == want
    assert contracts.generation_model(_request(purpose="live_turn")) == "mine"
    monkeypatch.setenv("STUDIO_REVIEW_MODEL", "chosen")
    assert contracts.generation_model(_request(purpose="episode_review")) == "chosen"


@pytest.mark.parametrize(("base", "gateway", "known"), [
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", "", True),
    ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "", True),
    ("http://127.0.0.1:9000/compatible-mode/v1", "", True),
    ("https://gateway.example.net/bailian/compatible-mode/v1", "", True),
    ("http://127.0.0.1:9000/v1", "http://127.0.0.1:9000/", True),
    ("https://api.siliconflow.cn/v1", "", True),
    ("http://127.0.0.1:9000/v1", "", False),
    ("https://dashscope.aliyuncs.com.example.net/v1", "", False),
    ("", "", False),
])
def test_thinking_is_switched_off_wherever_bailian_is_reached(monkeypatch, base, gateway, known):
    """转给百炼的网关忘了填DASHSCOPE_URL时，模型会先想几千字再答，核一句话的时间全耗在等上。"""
    monkeypatch.setenv("DASHSCOPE_URL", gateway)
    assert contracts.takes_switches(base) is known
