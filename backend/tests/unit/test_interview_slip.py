"""面试官认下自己故意说错的那一句时，说得短，复盘里也认得出那不是题目。"""

import pytest

from proofpilot.domain import interview_slip
from proofpilot.domain.reporting.questions import bare_question

GIVEN = ["session.remaining_calls是1", "tool_name在session.allowed_tools里", "session.client.post抛出TimeoutError"]


@pytest.mark.parametrize(("claim", "observed", "told"), [
    ("session.client.post抛出TimeoutError时，会返回None", "调用session.client.post，然后抛出TimeoutError", "session.client.post抛出TimeoutError时，结果是抛出TimeoutError"),
    ("rows是空的时，会抛出KeyError", "返回0", "rows是空的时，结果是返回0"),
    ("store.insert出错时，不会调用store.search", "调用store.search、调用store.insert，然后抛出TimeoutError",
     "store.insert出错时，结果是调用store.search、调用store.insert，然后抛出TimeoutError"),
    ("连着来两次时，只会调用一次send", "第一次调用send。第二次调用send", "连着来两次时，结果是第一次调用send；第二次调用send"),
])
def test_the_admission_repeats_only_what_he_claimed(claim, observed, told):
    line = interview_slip.admission({"claim": claim, "conditions": GIVEN, "observed": observed})
    assert line == f"你说得对，这处是我说错了。我实际跑过，{told}。"
    assert bare_question(line + "你独立交付的东西有哪些？") == "你独立交付的东西有哪些？"
