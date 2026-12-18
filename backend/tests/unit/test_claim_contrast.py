"""相同源码和原样例，候选人的不同说法应该产生不同追问。"""

import pytest

from proofpilot.domain.counterfactual.contrast import distinguish_rule
from proofpilot.domain.source_practice import offer_rule_check, project_probe

SOURCE = """def leap(year):
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
"""


def select(rule, claim="assert leap(2024) == True"):
    probe = project_probe("calendar.py", SOURCE, [claim])
    return distinguish_rule(probe["before_code"], probe["project_task"], rule)


def test_choose_a_witness_for_the_specific_misconception():
    assert select("x % 4 == 0")["input"] == 2100
    assert select("x % 4 == 0 and x % 100 != 0")["input"] == 2000
    assert select("x % 4 == 0 and (x % 100 != 0 or x % 400 == 0)") is None
    assert select("x % 4 == 0", "assert leap(2100) == False") is None


def test_only_literal_membership_collections_are_normalized():
    probe = project_probe("c.py", "def accepted(x):\n    return x in (9, 32)", ["assert accepted(32) == True"])
    for expr in ("x in [9, 10, 32]", "x in {9, 10, 32}", "x in (9, 10, 32)"):
        case = distinguish_rule(probe["before_code"], probe["project_task"], expr)
        assert case["input"] == 10 and case["expression"] == "x in (9, 10, 32)"


@pytest.mark.parametrize("rule", [
    "True", "y > 1", "x ** 2", "x // 0", "print(x)", "x.__class__", "x or __import__('os')",
    "x if x else [0]", "x > 0; pass", "len(x)" * 80, "lambda: x",
])
def test_rule_is_data_and_all_branches_must_be_safe(rule):
    assert select(rule) is None


def test_confirm_only_the_candidates_own_quote_and_keep_the_proposed_return_hidden():
    probe = project_probe("calendar.py", SOURCE, ["assert leap(2024) == True"])
    draft = dict(verdict="contradicted", retained_quote="整除四就算闰年", next_action="advance",
                 rule_expression="x % 4 == 0", rule_summary="只要年份能被四整除就算闰年")
    for answer, blocked in [("我没说过", {}), ("整除四就算闰年", {"next_action":"wait"}),
                             ("整除四就算闰年", {"retained_quote":""})]:
        result = dict(draft, **blocked)
        offer_rule_check(result, probe, answer)
        assert "rule_offer" not in result and "rule_expression" not in result

    offer_rule_check(draft, probe, "我觉得整除四就算闰年")
    assert draft["verdict"] == "ungraded" and draft["next_action"] == "clarify"
    assert draft["rule_offer"]["input"] == 2100
    assert "expected" not in draft["rule_offer"] and "actual" not in draft["rule_offer"]
    assert draft["followup_question"].startswith(draft["rule_offer"]["confirmation"])
