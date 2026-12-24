"""本人的描述和代码一个词都对不上时，读到的仓库也要有东西可问。"""

import httpx
import pytest

from proofpilot.domain import mind_sources
from proofpilot.domain.evidence import snapshot
from proofpilot.domain.repository_adapters import GitHubAdapter
from proofpilot.domain.retrieval import representatives, retrieve_from_local_files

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
