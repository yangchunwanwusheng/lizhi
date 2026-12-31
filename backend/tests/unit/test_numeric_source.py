from mindiff import list_functions

from proofpilot.domain import mind_sources


def test_arithmetic_return_is_worth_checking_even_without_branches():
    source = """def per_page(total, pages):
    return total // pages

def elapsed(start, end):
    return (end - start) / 1000

def fixed():
    return 1 / 2

def same(x):
    return x
"""
    names = {row["name"] for row in list_functions(source)}
    assert names == {"per_page", "elapsed"}
    items = mind_sources.pick({"metrics.py": source})
    assert {row["entry"] for row in items} == names

def test_supported_claim_only_describes_inputs_actually_tried():
    from proofpilot.domain import live_check

    result = {"text": "只要出现同一编号就一定只计一次", "altered": False, "kind": "holds"}
    for line in (live_check.line_for(result), live_check.line_for({**result, "asked": True}),
                 live_check.at_once(result), live_check.review_line(result)):
        assert "试过的输入" in line
