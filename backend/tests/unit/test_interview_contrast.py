"""项目回场追问只使用能区分解释且未在原样例出现的输入。"""

from proofpilot.domain.counterfactual.contrast import choose_contrast, project_outputs
from proofpilot.domain.source_practice import project_probe

RETRY = """def retry(code):
    if code == 429:
        return "limited"
    if 500 <= code <= 599:
        return "server"
    return None
"""


def plan(source, *cases):
    probe = project_probe("example.py", source, list(cases))
    return choose_contrast(probe["before_code"], probe["project_task"])


def test_distinguishes_the_untested_inclusive_edge_without_revealing_the_return_value():
    result = plan(RETRY, "assert retry(500) == 'server'", "assert retry(598) == 'server'")
    assert result["input"] == 599
    assert result["separated"] > 0
    assert "expected" not in result and "server" not in str(result)


def test_covered_edges_and_unchanged_outputs_do_not_generate_redundant_questions():
    assert plan("def f(x):\n    return x >= 0", "assert f(0) == True") is None
    assert plan("def f(x):\n    return 1 if x < 4 else 1", "assert f(7) == 1") is None
    assert plan("def f(x):\n    return x + 1", "assert f(7) == 9") is None


def test_no_inference_from_invalid_or_unobserved_originals():
    assert plan(RETRY, "assert retry(503) == None") is None
    assert plan("def f(x):\n    while x:\n        x -= 1\n    return x", "assert f(3) == 0") is None
    assert plan("def f(x):\n    return 5 // x", "assert f(0) == 1") is None


def test_unicode_variation_changes_just_one_length_unit():
    probe = plan("def size(x):\n    return max(1, (len(x) + 3) // 4)", "assert size('砺知面试官') == 2")
    assert probe["input"] != "砺知面试官"
    assert abs(len(probe["input"]) - 5) <= 3


def test_multiple_ranges_and_length_preserving_rewrites():
    intervals = "def allowed(n):\n    return (1 <= n <= 3) or (8 <= n <= 10)"
    assert plan(intervals, "assert allowed(2) == True")["input"] == 1
    color = "def compact(s):\n    if len(s) > 6:\n        return s[2:]\n    return s"
    assert len(plan(color, "assert compact('00AABBCC') == 'AABBCC'")["input"]) == 6


def test_no_hidden_contrast_when_example_already_distinguishes_the_boundary():
    assert plan("def f(x):\n    if x >= 7:\n        return 'high'", "assert f(7) == 'high'") is None
    assert plan("def f(x):\n    return 0 if len(x) < 3 else 1", "assert f('abc') == 1") is None


def test_static_projection_is_limited_to_the_complete_supported_call():
    assert project_outputs("def padl(length):\n    return 4 * ((length + 3) // 4) - length", [5, 4]) == [3, 0]
    assert project_outputs(RETRY, [429, 500, 600]) == ["limited", "server", None]
    assert project_outputs("def f(x):\n    return 10 // x", [2, 0]) is None
    assert project_outputs("def f(x):\n    return x.strip()", [" hi "]) is None
    assert project_outputs("def f(len):\n    return len(3)", [1]) is None
    assert project_outputs("def f(x):\n    return (x,)", [1]) is None
