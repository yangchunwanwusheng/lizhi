"""真实工程样例只能使用有边界的输入和完整的独立函数。"""

from proofpilot.domain.source_practice import check_first_prediction, project_probe, run_snapshot

SOURCE = '''import json

def retry(status: int) -> str | None:
    if 500 <= status <= 599:
        return "retry"
    return None

def another():
    return 1
'''


def test_extracts_one_function_and_freezes_all_assertions():
    claims = ["assert retry(500) == 'retry'", "assert retry(600) == None"]
    probe = project_probe("worker.py", SOURCE, claims)
    assert probe["line_start"] == 3 and probe["line_end"] == 6
    assert "import" not in probe["before_code"] and "another" not in probe["before_code"]
    assert len(probe["project_task"]["tests"]) == 2
    assert probe["assessment_snapshot"] == run_snapshot(probe["lab_id"], probe["project_task"], probe["before_code"])
    for other in (project_probe("worker.py", SOURCE + "\n", claims),
                  project_probe("worker.py", SOURCE, claims[::-1])):
        assert other["assessment_snapshot"] != probe["assessment_snapshot"]


def test_unsupported_or_ambiguous_input_never_becomes_a_partial_suite():
    first = "assert retry(500) == 'retry'"
    for invalid in ("assert retry(f()) == 'retry'", "assert another() == 1", "assert retry(1) == None; pass",
                    "assert retry(1,2) == None", "assert retry(flag) == None"):
        assert project_probe("w.py", SOURCE, [first, invalid]) is None
    assert project_probe("w.py", SOURCE + SOURCE, [first]) is None
    assert project_probe("w.py", SOURCE.replace("return None", "return OTHER"), [first]) is None
    assert project_probe("w.py", SOURCE.replace("def retry", "@decorator\ndef retry"), [first]) is None
    assert project_probe("w.py", SOURCE, []) is None


def test_string_length_uses_decoded_python_codepoints():
    probe = project_probe("worker.py", "def count(text):\n    return len(text)", [
        'assert count("👨‍👩‍👧‍👦") == 2', r'assert count("a\nb") == 3',
    ])
    assert probe["input_facts"] == ["样例1的第1个字符串实参的Python len值为7", "样例2的第1个字符串实参的Python len值为3"]
    assert probe["project_task"]["tests"][0]["expected"] == 2


def test_first_prediction_is_checked_before_an_unnecessary_invitation():
    probe = project_probe("w.py", SOURCE, ["assert retry(599) == 'retry'"])
    draft = {"verdict": "contradicted", "next_action": "challenge", "summary": "模型误读了边界", "gaps": ["原缺口"]}
    check_first_prediction(draft, probe, "我预测全部通过。我同意实战验证。")
    assert draft["verdict"] == "supported" and draft["next_action"] == "advance"
    assert draft["static_review"]["model_verdict"] == "contradicted"
    assert not draft["gaps"] and "原缺口" not in str(draft)
    for answer in ["我预测全部通过。不过还需看日志。", "我还需要想一下。"]:
        initial = {"verdict": "contradicted", "next_action": "wait"}
        check_first_prediction(initial, probe, answer)
        assert initial == {"verdict": "contradicted", "next_action": "wait"}


def test_invitation_permission_is_separate_from_the_original_prediction():
    """同一份首答可以选择不同的邀请权限，两种情况下技术判断完全相同。"""
    probe = project_probe("w.py", SOURCE, ["assert retry(600) == 'retry'"])
    answer = "我预测全部通过。"
    for permitted in (True, False):
        draft = {"verdict": "contradicted", "next_action": "challenge"}
        check_first_prediction(draft, probe, answer, allow_invitation=permitted)
        assert draft["verdict"] == "contradicted"
        assert draft["next_action"] == ("challenge" if permitted else "clarify")


def test_only_the_literal_prediction_is_checked_and_not_a_free_explanation():
    probe = project_probe("w.py", SOURCE, ["assert retry(599) == 'retry'", "assert retry(600) == 'retry'"])
    initial = {"verdict": "supported", "next_action": "advance"}
    check_first_prediction(initial, probe, "我预测全部通过。")
    assert initial["verdict"] == "contradicted" and initial["next_action"] == "clarify"
    assert "600" in initial["summary"] and "None" in initial["summary"]
    assert initial["static_review"]["model_verdict"] == "supported"
    unsupported = project_probe("w.py", "def trim(s):\n    return s.strip()", ["assert trim(' x') == 'x'"])
    initial = {"verdict": "insufficient", "next_action": "clarify"}
    check_first_prediction(initial, unsupported, "我预测全部通过。")
    assert "static_review" not in initial
