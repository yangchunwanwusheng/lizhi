"""首问要像人说话：按函数的业务含义问，内部术语和代码差异不进题面，绑定关系不变。"""
import pytest

from proofpilot.domain.counterfactual.mutator import generate_counterfactual_probes

CASES = {
    "bound": ("py", "def invoke_tool(session):\n    if session.remaining_calls <= 0:\n        raise RuntimeError('x')\n    return 1\n"),
    "upper": ("py", "def admit(used, limit):\n    return used >= limit\n"),
    "status": ("py", "def visible(doc):\n    return doc.status == 'active'\n"),
    "fingerprint": ("py", "def replay(old, new):\n    if old.fingerprint != new.fingerprint:\n        raise ValueError()\n    return old\n"),
    "timeout": ("py", "def fetch(client, url):\n    return client.get(url, timeout=3)\n"),
    "order": ("py", "def create(db, queue, job):\n    db.commit()\n    queue.enqueue(job)\n"),
    "branch": ("py", "def pick(cache):\n    if cache:\n        return cache\n    return load()\n"),
    "script": ("ts", "function allow(n: number) {\n  return n <= 3\n}\n"),
}
BANNED = ("AST", "Diff", "变异", "弱化", "oracle", "Oracle", "谓词", "临界输入", "行为分歧", "反事实", "左侧")


@pytest.mark.parametrize("name", CASES)
def test_opening_question_is_plain_speech_and_bound_to_its_source(name):
    suffix, code = CASES[name]
    symbol = code.split("(")[0].split()[-1]
    probe = generate_counterfactual_probes(
        [{"path": f"src/tools/router.{suffix}", "symbol": symbol, "excerpt": code, "line_start": 7}])[0]
    text = probe.question
    assert not [word for word in BANNED if word in text], text
    assert f"`{symbol}`" in text and "src/tools" not in text and "\n" not in text
    assert len(text) <= 110 and text.count("。") + text.count("？") <= 3, text
    assert probe.line_start == 7 and probe.path.endswith(suffix) and probe.unified_diff
    assert "counterfactual" not in probe.unified_diff
    assert not [word for word in ("AST", "变异", "弱化") if word in probe.mutation_label]


def test_question_uses_the_functions_own_description():
    code = 'def invoke_tool(session):\n    """按剩余次数放行工具调用。"""\n    return session.remaining_calls <= 0\n'
    probe = generate_counterfactual_probes([{"path": "a.py", "symbol": "invoke_tool", "excerpt": code}])[0]
    assert "按剩余次数放行工具调用" in probe.question and "刚好等于 0" in probe.question
