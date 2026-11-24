"""独立验证输入边界、题目保密和预算事实。"""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from proofpilot.domain.challenges import TASKS, catalog, grade
from proofpilot.domain.evidence import repository_identity
from proofpilot.domain.materials import extract_claims, parse_material
from proofpilot.domain.policy import recommend
from proofpilot.domain.portfolio import project_portfolio
from proofpilot.domain.sandbox_runner import validate_function
from proofpilot.domain.service import remove_dependents


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/a/b",
        "https://github.com.evil.test/a/b",
        "https://user:secret@github.com/a/b",
        "https://github.com:443/a/b",
        "https://127.0.0.1/a/b",
        "https://github.com/a/b/tree/main",
        "https://github.com/a/b?token=secret",
    ],
)
def test_repository_rejects_noncanonical_addresses(url):
    with pytest.raises(ValueError):
        repository_identity(url)


def test_repository_accepts_supported_public_roots():
    assert repository_identity("https://github.com/example/project.git") == ("github.com", "example", "project")
    assert repository_identity("https://atomgit.com/example/project/") == ("atomgit.com", "example", "project")


def test_material_requires_confirmation_and_preserves_text():
    text = "我实现了订单服务的幂等处理，并准备通过测试核对并发行为。"
    material = parse_material("resume.txt", text.encode())
    assert material["text"] == text
    assert material["confirmed"] is False
    assert extract_claims(text) == [text[:-1]]


@pytest.mark.parametrize("name,content", [("x.txt", b""), ("x.exe", b"text"), ("x.txt", b" " * 8), ("x.txt", b"a" * (5 * 1024 * 1024 + 1))])
def test_material_rejects_empty_unsupported_or_oversized(name, content):
    with pytest.raises(ValueError):
        parse_material(name, content)


def test_catalog_does_not_disclose_oracles():
    for task in catalog():
        assert not {"tests", "answer", "explanation", "hint"}.intersection(task)
    assert TASKS["python-retest"]["tests"] != TASKS["python-boundary"]["tests"]
    assert grade("java-idempotency", 2)["passed"]
    assert not grade("java-idempotency", 0)["passed"]


def test_deleted_answer_does_not_refund_time():
    now = datetime.now(UTC).isoformat()
    mission = SimpleNamespace(daily_minutes=8)
    records = [{"id": "cost", "kind": "cost", "data": {"minutes": 8}, "created_at": now}]
    plan = recommend(mission, records)
    assert plan["remaining_minutes"] == 0
    assert plan["actions"][0]["action"] == "report"


def test_next_question_waits_for_answer():
    now = datetime.now(UTC).isoformat()
    records = [
        {"id": "claim", "kind": "claim", "data": {}, "created_at": now},
        {"id": "question", "kind": "question", "data": {}, "created_at": now},
    ]
    assert recommend(SimpleNamespace(daily_minutes=30), records)["actions"][0]["title"] == "继续回答当前问题"


@pytest.mark.parametrize(
    "source",
    [
        "import os\nos.write(1,b'[null,-2,4,7]')\nos._exit(0)",
        "def maximum(xs):\n return xs.__class__",
        "def maximum(xs):\n return eval('1')",
        "def maximum(xs):\n import os\n return os.getenv('SECRET')",
    ],
)
def test_function_rejects_output_forgery_and_introspection(source):
    with pytest.raises(ValueError):
        validate_function(source, "maximum")


def test_function_accepts_simple_algorithms():
    validate_function("def maximum(xs):\n return max(xs) if xs else None", "maximum")
    validate_function("def shortest(xs):\n return min(xs,key=len) if xs else None", "shortest")


async def test_deletion_follows_all_model_context_but_preserves_unrelated_material():
    rows = [
        SimpleNamespace(id="m", kind="material", data={}),
        SimpleNamespace(id="c", kind="claim", data={"material_id": "m"}),
        SimpleNamespace(id="s", kind="source", data={"claim_ids": ["c"]}),
        SimpleNamespace(id="e", kind="evidence", data={"source_id": "s"}),
        SimpleNamespace(id="q", kind="question", data={"context_ids": ["c"]}),
        SimpleNamespace(id="a", kind="answer", data={"question_id": "q"}),
        SimpleNamespace(id="unrelated", kind="material", data={}),
        SimpleNamespace(id="cost", kind="cost", data={"minutes": 3}),
    ]
    removed = []

    class Session:
        async def delete(self, row):
            removed.append(row.id)

    await remove_dependents(Session(), rows, {"m"})
    assert set(removed) == {"m", "c", "s", "e", "q", "a"}


def test_portfolio_does_not_promote_repository_match_into_support():
    records = [{"id": "c", "kind": "claim", "data": {"text": "实现幂等"}}, {"id": "e", "kind": "evidence", "data": {"claim_ids": ["c"]}}]
    result = project_portfolio(records)
    assert result["claims"][0]["verdict"] is None
    assert result["claims"][0]["status"] == "已有候选代码，待核对"
    assert result["edges"] == [{"from": "e", "to": "c", "relation": "claim_ids"}]


def test_jd_changes_skill_priority_without_inventing_learning_gain():
    mission = SimpleNamespace(daily_minutes=30, role="Python 后端", jd="MySQL SQL 数据库")
    plan = recommend(mission, [])
    assert plan["skills"][0]["task_id"] == "sql-join"
