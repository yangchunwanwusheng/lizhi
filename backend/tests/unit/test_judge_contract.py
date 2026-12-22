import pytest

from proofpilot.domain import sandbox_runner
from proofpilot.domain.workbench import _execute_custom, _execute_visible, freeze_task, task_for
from proofpilot.domain.workbench_tasks import public_task


@pytest.mark.parametrize(
    "actual,expected,ok",
    [
        (True, 1, False),
        (1.0, 1, True),
        ([True], [1], False),
        ({"a": [1, False]}, {"a": [1, 0]}, False),
        ([], [], True),
        ({"a": 0, "b": 2}, {"b": 2, "a": 0}, True),
        ([1, 2], [2, 1], False),
    ],
)
def test_json_matches_types_and_order(actual, expected, ok):
    assert sandbox_runner.output_matches(actual, expected) is ok


async def test_workbench_sample_and_full_results_are_independent():
    task_id = "agent-python-idempotent-deliveries"
    task = task_for(task_id)
    exposed = public_task(task_id, task)
    examples = exposed["practice_examples"] + exposed["examples"]
    assert len(examples) >= 3 and "重放" in examples[0]["name"]
    result = await _execute_custom(task, task["starter"], examples)
    assert result["custom"] and result["verdict"] == "WA" and not result["custom_results"][0]["passed"]
    wrong = """def process_deliveries(records):
    seen = {}
    results, effects = [], []
    for task, rid, fp in records:
        k = rid
        if k in seen:
            results = results + ['replay' if seen[k] == fp else 'conflict']
        else:
            seen[k] = fp
            results = results + ['accept']
            effects = effects + [[task, rid, fp]]
    return [results,effects]
"""
    right = wrong.replace("k = rid", "k = (task,rid)")
    frozen = freeze_task(task)
    for source, expected in [(wrong, "WA"), (right, "AC")]:
        trial = await _execute_custom(task, source, examples)
        official = await _execute_visible(frozen, source)
        assert official["case_scope_id"] == frozen["case_scope_id"]
        assert trial["verdict"] == official["verdict"] == expected
        assert official["hidden_summary"]["total"] > 0
        assert all("actual" not in t and "expected" not in t for t in official["tests"])


async def test_boolean_number_equivalence_is_rejected_for_both_routes():
    task = task_for("python-boundary")
    result = await _execute_custom(
        task, "def maximum(xs): return True", [{"name": "one", "input": [[1]], "expected": 1}]
    )
    assert result["verdict"] == "WA"
    official = await _execute_visible(
        freeze_task({**task, "tests": [{"input": [[1]], "expected": 1, "name": "one", "public": True}]}),
        "def maximum(xs): return True",
    )
    assert official["tests"][0]["passed"] is False


async def test_incorrect_signature_is_a_definition_error():
    task = task_for("python-boundary")
    result = await _execute_visible(freeze_task(task), "def maximum(a,b): return 0")
    assert result["verdict"] == "CE"
    assert result["passed_count"] == 0
