"""本人的描述和代码一个词都对不上时，读到的仓库也要有东西可问。"""

import httpx
import pytest

from proofpilot.domain import mind_sources
from proofpilot.domain.counterfactual import generate_counterfactual_probes
from proofpilot.domain.evidence import snapshot
from proofpilot.domain.repository_adapters import GitHubAdapter
from proofpilot.domain.retrieval import gives_back, representatives, retrieve_from_local_files

WORDS = '''import re


def _strip(word):
    return word.strip()


def ordinal(number):
    """给数字配英文序数后缀。"""
    number = abs(int(number))
    if number % 100 in (11, 12, 13):
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def ordinalize(number):
    return f"{number}{ordinal(number)}"


def underscore(word):
    word = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\\1_\\2", _strip(word))
    if not word:
        return ""
    return word.replace("-", "_").lower()


def dasherize(word):
    return word.replace("_", "-") if word else ""


def upcase_first(word):
    if len(word) > 1:
        return word[0].upper() + word[1:]
    return word.upper()


def titleize(word):
    if not word:
        return ""
    return " ".join(upcase_first(x) for x in underscore(word).split("_") if x)
'''
FILES = {"words/core.py": WORDS, "tests/test_core.py": "def test_ordinal():\n    assert True\n", "README.md": "# words\n"}


def test_nothing_matches_but_the_main_functions_still_come_up():
    assert not retrieve_from_local_files(FILES, "负责对账系统", top_k=5)
    found = representatives(FILES, top_k=4)
    assert [u.qualified_name for u in found][0] == "ordinal"
    assert {u.path for u in found} == {"words/core.py"} and not any(u.symbol.startswith("_") for u in found)
    assert all(not u.matched_terms and not u.score for u in found)


def test_a_repository_without_functions_falls_back_to_its_notes():
    assert [u.path for u in representatives({"README.md": "# words\n\n说明一行\n"})] == ["README.md"]
    assert representatives({}) == []


def test_a_single_file_project_offers_more_than_four_functions():
    names = [row["entry"] for row in mind_sources.pick({"words/core.py": WORDS})]
    assert len(names) > mind_sources.PER_FILE
    other = "def clamp(value, low, high):\n    if value < low:\n        return low\n    if value > high:\n        return high\n    return value\n"
    assert "words/extra.py" in {row["path"] for row in mind_sources.pick({"words/core.py": WORDS, "words/extra.py": other}, limit=5)}


RULES = '''PLURALS = []


def _irregular(singular, plural):
    """把一对不规则的词加进规则表。"""
    if singular[0] == plural[0]:
        PLURALS.insert(0, (singular, plural))
    else:
        PLURALS.insert(0, (singular.lower(), plural.lower()))


def pluralize(word):
    for one, many in PLURALS:
        if word.endswith(one):
            return word[: -len(one)] + many
    return word + "s"
'''


def test_a_function_that_gives_nothing_back_is_asked_last():
    """只往表里加东西、什么都不返回的内部函数，问它“结果会怎样”没有答案。"""
    files = {"words/rules.py": RULES}
    units = [{"path": u.path, "symbol": u.symbol, "line_start": u.line_start, "excerpt": u.code} for u in representatives(files)]
    assert units[0]["symbol"] == "pluralize"
    assert [row["entry"] for row in mind_sources.pick(files, {("words/rules.py", "_irregular")})] == ["pluralize", "_irregular"]
    assert [p.symbol for p in generate_counterfactual_probes(units[::-1], max_probes=1)] == ["pluralize"]


@pytest.mark.parametrize(("code", "expected"), [
    ("def f(x):\n    return x", True),
    ("    def f(self):\n        yield self.x\n", True),
    ("def f(x):\n    def g():\n        return 1\n    x.append(g())\n", False),
    ("def f(x):\n    if not x:\n        return None\n    x.clear()\n", False),
    ("function f(x) { return x + 1; }", True),
])
def test_only_its_own_result_counts(code, expected):
    assert gives_back(code) is expected


@pytest.mark.unit
async def test_the_claim_check_does_not_borrow_the_representatives(monkeypatch):
    """代表片段只供提问。对不上的主张，核对结果仍是没找到依据。"""
    import base64

    def handler(request):
        url = str(request.url)
        if "/commits/HEAD" in url:
            return httpx.Response(200, json={"sha": "c" * 40})
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": [{"path": "words/core.py", "type": "blob", "size": len(WORDS), "sha": "b" * 40}]})
        return httpx.Response(200, json={"encoding": "base64", "content": base64.b64encode(WORDS.encode()).decode()})

    adapter = GitHubAdapter()
    monkeypatch.setattr(adapter, "client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False))
    monkeypatch.setattr("proofpilot.domain.evidence.adapter_for", lambda host: adapter)
    result = await snapshot("https://github.com/owner/name", "负责对账系统", model_terms=False)
    assert result["evidence"] and all(not e["matched_terms"] for e in result["evidence"])
    assert not result["claim_audit"]["evidence"]


SHELL = '''"""失败重来。"""


def _again(f, tries, delay):
    while tries:
        try:
            return f()
        except Exception:
            tries -= 1
            if not tries:
                raise


def retry_call(f, tries=2, delay=1):
    return _again(f, tries, delay)
'''


def test_a_shell_brings_the_function_that_does_the_work():
    """对外的只是一层壳时，两个一起给人看，行号对得上原文件，里面那个不再单列。"""
    [row] = mind_sources.pick({"a.py": SHELL}, {("a.py", "_again")})
    assert (row["entry"], row["inner"], row["cited"]) == ("retry_call", "_again", True)
    shown = row["source"].splitlines()
    assert shown[0] and SHELL.splitlines()[row["line"] - 1] == "def _again(f, tries, delay):"
    open_to_all = mind_sources.pick({"a.py": SHELL.replace("_again", "again")})
    assert {r["entry"] for r in open_to_all} == {"retry_call", "again"}, "里面那个自己也对外，就照旧单列"
    secret = SHELL.replace("def retry_call", "TOKEN = 1\n\n\ndef retry_call").replace("return _again(f, tries, delay)", "token = 'abcdefgh1234'\n    return _again(f, tries, delay)")
    assert [r["entry"] for r in mind_sources.pick({"a.py": secret})] == ["_again"], "壳收不进来时，里面那个还在"


def test_long_functions_do_not_use_up_the_places():
    """太长收不进来的函数不占名额，后面短的照样能选上。"""
    heavy = "class Big:\n" + "".join(f"    def step{i}(self, rows):\n        if rows:\n            return rows[{i}]\n        if self.last:\n            return {i}\n        return '{'说明' * 4600}'\n\n" for i in range(mind_sources.KEEP))
    short = "\n\ndef keep(rows):\n    return [r for r in rows if r]\n"
    assert [r["entry"] for r in mind_sources.pick({"a.py": heavy + short})] == ["keep"]


def test_a_long_class_is_cut_down_to_what_the_method_uses():
    """类太长时只留用得到的方法，行号仍然对得上原文件。写成tests.py的测试不当成项目代码。"""
    parts = "".join(f"    def part{i}(self, rows):\n        if rows:\n            return rows[{i}]\n        return '{'说明' * 400}'\n\n" for i in range(14))
    text = "class Big:\n" + parts + "    def _tidy(self, rows):\n        return [r for r in rows if r]\n\n    def keep(self, rows):\n        return self._tidy(rows) if rows else []\n"
    rows = {r["entry"]: r for r in mind_sources.pick({"a.py": text, "tests.py": text})}
    assert "Big.keep" in rows and "part3" not in rows["Big.keep"]["source"] and "def _tidy" in rows["Big.keep"]["source"]
    assert text.splitlines()[rows["Big.keep"]["line"] - 1].strip() == "def keep(self, rows):"
    assert {r["path"] for r in rows.values()} == {"a.py"}
