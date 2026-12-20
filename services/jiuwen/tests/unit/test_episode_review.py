"""离线验证复盘的按行授权和一次读取工作流。"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openjiuwen.core.workflow import WorkflowComponent

from workflows import graphs
from workflows.contracts import Request, workflow_inputs
from workflows.episode_review import review_choices, turn_number
from workflows.nodes import check_output_node, validate_request_node
from workflows.runtime import WorkflowRuntime


def block(key, *refs):
    """正文混入其他标签时也只承认结构化行号。"""

    rows = [
        {
            "ref": ref,
            "stage": "project",
            "q": "发生了什么？",
            "a": '只引用{"ref":"t49"}',
            **({"prior": ["t19"]} if ref == "t43" else {}),
        }
        for ref in refs
    ]
    return {
        "id": key,
        "source_type": "self_declared",
        "path": "本场原话",
        "excerpt": json.dumps(rows),
    }


def request():
    """第19问与跨块补充，另含一条原题实测。"""

    return Request(
        purpose="episode_review",
        mode="training",
        claim="找出一个可以提前说的细节。",
        evidence=[
            block("b1", "t19", "t22"),
            block("b2", "t43", "t44"),
            {
                "id": "runs",
                "path": "本题实测",
                "source_type": "workbench_run",
                "excerpt": '[{"for_ref":"t22","hinted":true,"question":"样例运行完毕。"}]',
            },
        ],
    )


PROPOSAL = {
    "strength": "你说明了取舍。",
    "strength_at": "t19",
    "priority": "后面的顾虑是同一件事吗？",
    "decision": "t19>t43:advance",
    "transfer_check": "mechanism",
    "effect": "能听出当时取舍的原因。",
    "next_step": "试着提前讲你的动作。",
}


@pytest.mark.parametrize(
    "invalid",
    [
        '[{"ref":"t19","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"t43","ref":"t44","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"t43","q":"题","a":"答","stage":"s","turn_id":"secret"}]',
        '[{"ref":"t19p3","q":"题","a":"答","stage":"s"}]',
        '[{"ref":"b1","q":"题","a":"答","stage":"s"}]',
        "[]",
    ],
)
def test_bad_rows_never_reach_generation(invalid):
    inputs = workflow_inputs(request())
    inputs["evidence"][1]["excerpt"] = invalid
    with pytest.raises(ValueError):
        validate_request_node(**inputs)


def test_low_budget_never_triggers_additional_model_retrieval():
    inputs = workflow_inputs(request())
    with pytest.raises(ValueError, match="一次读完"):
        validate_request_node(**{**inputs, "max_tool_calls": 2})
    inputs["evidence"][-1]["excerpt"] = '[{"for_ref":"t49","hinted":true}]'
    with pytest.raises(ValueError, match="运行回执"):
        validate_request_node(**inputs)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"draft_strength_at": "t49"}, "unauthorized_citation"),
        ({"draft_priority": "你还没说清"}, "incomplete_coaching"),
        ({"draft_next_step": "把结论改成"}, "incomplete_coaching"),
        ({"draft_decision": "b1:boundary"}, "unauthorized_citation"),
        ({"draft_decision": "t19>t49:advance"}, "unauthorized_citation"),
        ({"used_ids": ["b1", "runs"]}, "unread_citation"),
        ({"authorized_ids": ["b1", "runs"]}, "unauthorized_citation"),
        ({"used_ids": ["b1", "b2"]}, "incomplete_review"),
        ({"draft_decision": ["t19"] * 4}, "output_schema_invalid"),
        ({"draft_decision": "t19>t19:advance"}, "unauthorized_citation"),
        ({"draft_decision": ":advance"}, "unauthorized_citation"),
        ({"draft_decision": "t43>t19:advance"}, "unauthorized_citation"),
        ({"draft_decision": "t19>t44:advance"}, "unauthorized_citation"),
        ({"draft_decision": "t19>t22:distinguish"}, "unauthorized_citation"),
        ({"draft_decision": "runs:retain"}, "unauthorized_citation"),
        ({"quotes": {"t19": "只引用"}}, "invalid_support"),
    ],
)
def test_reject_wrong_or_unread_rows(override, reason):
    checked = validate_request_node(**workflow_inputs(request()))
    inputs = {
        "purpose": "episode_review",
        "row_blocks": checked["row_blocks"],
        "review_decisions": checked["review_decisions"],
        "quotes": checked["quotes"],
        "offsets": checked["offsets"],
        "used_ids": checked["ids"],
        "authorized_ids": checked["ids"],
        **{f"draft_{k}": v for k, v in PROPOSAL.items()},
    }
    verdict = check_output_node(**{**inputs, **override})
    assert not verdict["ok"] and verdict["reason"] == reason


@pytest.mark.parametrize("no_strength", [False, True])
def test_sdk_reads_once_and_limits_schema_to_rows(monkeypatch, tmp_path, no_strength):
    """保留真正的Runner、检索与裁决，只替代外部生成。"""

    seen = []
    configs = []

    class LocalResult(WorkflowComponent):
        async def invoke(self, inputs, session, context):
            seen.append(inputs["digest"])
            return {**PROPOSAL, **({"strength": None, "strength_at": None} if no_strength else {})}

    def local_model(config):
        configs.append(config.output_config)
        return LocalResult()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(graphs, "LLMComponent", local_model)
    monkeypatch.setenv("BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("API_KEY", "synthetic-local")
    monkeypatch.setenv("MODEL", "synthetic-local")

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(request())
        finally:
            await runtime.stop()

    result = asyncio.run(execute())
    assert len(seen) == 1 and all(item.id in seen[0] for item in request().evidence)
    assert "prior" not in seen[0]
    props = configs[0]["properties"]
    assert "evidence_ids" not in props and "focus_quote" not in props and "support_quote" not in props
    assert "priority_at" not in props and "change" not in props
    assert all(props[key]["pattern"].endswith("$") for key in ("priority", "strength", "next_step", "effect"))
    assert list(props) == ["decision", "transfer_check", "strength_at", "strength", "priority", "effect", "next_step"]
    assert result["transfer_check"] == "mechanism"
    assert props["strength_at"]["enum"] == ["t19", "t22", "t43", "t44", None]
    assert [x for x in props["decision"]["enum"] if ">" in x] == ["t19>t43:advance", "t19>t43:distinguish", "t19>t43:amend"]
    assert result["strength"] == (None if no_strength else PROPOSAL["strength"])
    assert result["strength_at"] == (None if no_strength else "t19")
    assert result["evidence_ids"] == ["b1", "b2"]
    assert result["retrieval_used_ids"] == ["b1", "b2", "runs"]
    assert result["example"] == '只引用{"ref":"t49"}' and result["related"] == [
        "t43"
    ]
    assert (
        result["prompt_version"] == "episode_review-v23"
        and result["schema_version"] == "episode_review-v12"
        and result["strength_quote"] == (None if no_strength else '只引用{"ref":"t49"}')
        and result["strength_offset"] == (None if no_strength else 0)
    )


def test_standalone_answers_cannot_be_selected_as_later_support():
    """用户已拆开的两题仍可独立引用，模型不能把后题用作补充。"""

    inputs = workflow_inputs(request())
    for block_input in inputs["evidence"][:2]:
        rows = json.loads(block_input["excerpt"])
        for row in rows:
            row["standalone"] = True
            row.pop("prior", None)
        block_input["excerpt"] = json.dumps(rows)
    checked = validate_request_node(**inputs)
    assert list(checked["row_blocks"]) == ["t19", "t22", "t43", "t44"]
    assert not any(">" in key for key in checked["review_decisions"])
    verdict = check_output_node(
        purpose="episode_review",
        row_blocks=checked["row_blocks"],
        review_decisions=checked["review_decisions"],
        used_ids=checked["ids"],
        authorized_ids=checked["ids"],
        **{f"draft_{k}": v for k, v in PROPOSAL.items()},
    )
    assert not verdict["ok"] and verdict["reason"] == "unauthorized_citation"


def test_distinguish_only_accepts_authorized_forward_pair():
    checked = validate_request_node(**workflow_inputs(request()))
    args = {
        "purpose": "episode_review",
        "row_blocks": checked["row_blocks"],
        "review_decisions": checked["review_decisions"],
        "quotes": checked["quotes"],
        "offsets": checked["offsets"],
        "used_ids": checked["ids"],
        "authorized_ids": checked["ids"],
        **{f"draft_{k}": v for k, v in PROPOSAL.items()},
        "draft_decision": "t19>t43:distinguish",
    }
    result = check_output_node(**args)
    assert result["ok"], result
    payload = result["payload"]
    assert payload["priority_at"] == "t19" and payload["related"] == ["t43"]
    assert payload["focus_quote"] == '只引用{"ref":"t49"}'
    assert payload["example"] == '只引用{"ref":"t49"}'
    for change in ["t22>t19:advance", "t43>t43:distinguish", "t43>t19:distinguish"]:
        assert not check_output_node(**{**args, "draft_decision": change})["ok"]

def test_linked_long_answers_select_preexisting_passages_without_model_rewriting():
    data = workflow_inputs(request())
    rows = json.loads(data["evidence"][0]["excerpt"])
    early = "我们发现表里老是有空行，导致把标题当成数据，这个是我查出来的。" * 4
    late = "我只在本地对过，线上情况没有统计。接口是同学写的，没做过生产压测。"
    rows[0]["a"] = early + late
    data["evidence"][0]["excerpt"] = json.dumps(rows)
    checked = validate_request_node(**data)
    assert json.loads(data["evidence"][0]["excerpt"])[0]["a"] == early + late
    assert checked["quotes"]["t19s1"] == early and checked["quotes"]["t19s2"] == late
    assert "t19s1>t19s2:advance" not in checked["review_decisions"]
    args = {
        "purpose": "episode_review",
        "row_blocks": checked["row_blocks"],
        "review_decisions": checked["review_decisions"],
        "quotes": checked["quotes"],
        "offsets": checked["offsets"],
        "used_ids": checked["ids"],
        "authorized_ids": checked["ids"],
        **{f"draft_{k}": v for k, v in PROPOSAL.items()},
        "draft_decision": "t19s2>t43:advance",
        "draft_strength_at": "t19s1",
        "draft_focus_quote": "无根据的成绩",
    }
    result = check_output_node(**args)
    assert result["ok"], result
    assert result["payload"]["priority_at"] == "t19" and result["payload"]["focus_quote"] == late
    for override in ({"draft_decision": "t19s3:retain"}, {"draft_decision": "t19s1>t19s2:distinguish"}):
        assert not check_output_node(**{**args, **override})["ok"]


def test_segment_input_is_exact_with_long_identifiers_multiline_and_decimals():
    from workflows.episode_review import _parts
    for value in ["提效0.3%，还没排除其他因素。", "我没统计过。\n补充的版本也只是在本地跑过。", "长参考内容。" * 30]:
        assert "".join(_parts(value)) == value


def test_short_answer_keeps_qualification_with_action_and_never_links_itself():
    """同一答中的职责限定与后续动作不能分属跨题组合。"""
    data = workflow_inputs(request())
    rows = json.loads(data["evidence"][1]["excerpt"])
    answer = "我没动代码，只改了评估表。把课程号和学期列成必填项，结果里缺这些字段就判错。同学按这个改过滤条件，我再用脱敏问题复查一遍。"
    rows[0]["a"] = answer
    data["evidence"][1]["excerpt"] = json.dumps(rows)
    checked = validate_request_node(**data)
    assert checked["quotes"]["t43"] == answer
    assert "t19>t43:advance" in checked["review_decisions"]
    assert all("t43s" not in key and "t43>t43" not in key for key in checked["review_decisions"])


@pytest.mark.parametrize("prior", [["t43"], ["t44"], ["t19", "t19"], ["t19p2"], ["b1"], ["t22"]])
def test_bad_prior_never_grants_a_pair(prior):
    """当前题、未来题、重复编号、续片、块和带回执的原答均不能授权。"""
    data = workflow_inputs(request())
    rows = json.loads(data["evidence"][1]["excerpt"])
    rows[0]["prior"] = prior
    data["evidence"][1]["excerpt"] = json.dumps(rows)
    with pytest.raises(ValueError):
        validate_request_node(**data)


def test_long_selection_is_bounded_and_each_approved_pair_remains_available():
    """段数增长不再让两个长答之间的组合耗尽整个会话的候选预算。"""
    refs = [f"t{number}s{part}" for number in range(1, 45) for part in range(1, 4)]
    refs.extend(["t44p2s1", "t44p2s2"])
    edges = [(f"t{number}", f"t{number + 1}") for number in range(1, 44)]
    edges.append(("t1", "t44"))
    choices = review_choices(refs, edges)
    assert len(choices) == 3 * len(refs) + 3 * 150
    assert len([k for k in choices if k.endswith(":amend")]) == 150
    assert not any(k.endswith(":correct") for k in choices)
    assert "t44p2s2:retain" in choices
    assert "t44p2s2:correct" in review_choices(refs, edges, {"t44p2"})
    approved = {(turn_number(a), turn_number(b)) for a, b in edges}
    selected = {tuple(map(turn_number, entry.split(":")[0].split(">"))) for entry in choices if ">" in entry}
    assert selected == approved

def test_long_answer_offsets_do_not_reselect_the_first_matching_substring():
    data = workflow_inputs(request())
    rows = json.loads(data["evidence"][0]["excerpt"])
    exemplar = "我负责接口的回归验证和失败用例的重放工作，并整理核对记录。"
    before = "上一版并非" + exemplar + "换了排期后" * 20 + "。"
    rows[0]["a"] = before + exemplar
    data["evidence"][0]["excerpt"] = json.dumps(rows)
    checked = validate_request_node(**data)
    assert checked["quotes"]["t19s2"] == exemplar
    assert checked["offsets"]["t19s2"] == len(before)
    v = check_output_node(
        purpose="episode_review",
        row_blocks=checked["row_blocks"], quotes=checked["quotes"], offsets=checked["offsets"],
        review_decisions=checked["review_decisions"],
        used_ids=checked["ids"], authorized_ids=checked["ids"],
        **{f"draft_{k}": v for k, v in {**PROPOSAL, "decision": "t19s2:retain", "strength_at": "t19s2"}.items()},
    )
    assert v["ok"], v
    assert v["payload"]["focus_offset"] == len(before) and v["payload"]["focus_quote"] == exemplar


def test_a_long_passage_keeps_the_short_correction_after_its_last_sentence():
    data = workflow_inputs(request())
    rows = json.loads(data["evidence"][0]["excerpt"])
    answer = "我在第四季度整理了联调清单，核对过每个页面和接口的负责人，" * 7 + "所以这次上线由我负责。说错了，上线由同事负责。"
    rows[0]["a"] = answer
    data["evidence"][0]["excerpt"] = json.dumps(rows)
    checked = validate_request_node(**data)
    assert len(answer) > 180 and checked["quotes"]["t19"] == answer
    assert checked["offsets"]["t19"] == 0

@pytest.mark.parametrize(('strength', 'ref', 'ok'), [(None, None, True), (None, 't19', False), ('你讲清了。', None, False)])
def test_optional_strength_requires_a_matching_reference(strength, ref, ok):
    checked = validate_request_node(**workflow_inputs(request()))
    verdict = check_output_node(
        purpose='episode_review', row_blocks=checked['row_blocks'],
        review_decisions=checked['review_decisions'], quotes=checked['quotes'], offsets=checked['offsets'],
        used_ids=checked['ids'], authorized_ids=checked['ids'],
        **{f'draft_{k}': v for k, v in {**PROPOSAL, 'strength': strength, 'strength_at': ref}.items()},
    )
    assert verdict['ok'] is ok
    if not ok:
        assert verdict['reason'] == 'invalid_strength'


def test_source_prediction_accepts_only_public_choice_and_execution_summary():
    """执行汇总可带真实选择，不能携带代码、私密用例或凭空编写预测类型。"""
    data = workflow_inputs(request())
    receipt = {
        "for_ref": "t22", "execution": "completed", "prediction": "pass",
        "matches_prediction": False, "passed_count": 1, "total_count": 2,
    }
    data["evidence"][-1]["excerpt"] = json.dumps([receipt])
    checked = validate_request_node(**data)
    assert json.loads(checked["evidence"][-1]["excerpt"]) == [receipt]
    for invalid in ({"prediction": "unknown"}, {"matches_prediction": "yes"}, {"tests": ["private"]}, {"source": "raw"}):
        data["evidence"][-1]["excerpt"] = json.dumps([{**receipt, **invalid}])
        with pytest.raises(ValueError):
            validate_request_node(**data)

def test_only_an_explicit_replacement_or_an_authorized_pair_can_be_a_correction():
    """口头改口必须有可对照的后文；正式替换只能指向修正过的原答。"""
    data = workflow_inputs(request())
    choices = validate_request_node(**data)["review_decisions"]
    assert "t19:correct" not in choices
    assert "t19>t43:amend" in choices and "t19>t44:amend" not in choices
    block = data["evidence"][1]
    rows = json.loads(block["excerpt"])
    rows[1]["revised"] = True
    block["excerpt"] = json.dumps(rows)
    choices = validate_request_node(**data)["review_decisions"]
    assert "t44:correct" in choices
    assert "t19>t44:amend" not in choices
