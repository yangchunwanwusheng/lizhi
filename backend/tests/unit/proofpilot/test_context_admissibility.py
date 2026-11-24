"""证据准入判定：哪些来源能支撑结论，哪些只能当提问素材。

纯逻辑，不依赖数据库。裁决边界的集成用例见
``test/integration/proofpilot_sources/test_source_evidence.py``。
"""

from types import SimpleNamespace

from proofpilot.domain import sources
from proofpilot.domain.model_context import build_context, citations_verdict


def _record(record_id: str, kind: str, **data) -> SimpleNamespace:
    return SimpleNamespace(id=record_id, kind=kind, data=data)


def _mission_records(*, source_data: dict | None) -> list:
    """一条主张 + 一条证据；source_data 为 None 表示来源已被删除。"""
    records = [
        _record("c1", "claim", text="我在项目里做了幂等改造"),
        _record("e1", "evidence", source_id="s1", path="src/app.py", excerpt="def handler(): ...", claim_ids=["c1"]),
    ]
    if source_data is not None:
        records.append(_record("s1", "source", **source_data))
    return records


def _evidence(records) -> dict:
    context = build_context(records, action="interview")
    return next(item for item in context["evidence"] if item["id"] == "e1")


def test_reviewed_claim_evidence_is_admissible():
    """已审核且用途是证据：可以支撑 supported/contradicted。"""
    data = sources.normalise("reference_project", "claim_evidence", review_status="reviewed", commit="a" * 40)
    item = _evidence(_mission_records(source_data=data))
    assert item["admissible"] is True
    assert item["review_status"] == "reviewed"


def test_draft_source_is_material_but_not_admissible():
    """draft 来源能进上下文（提问素材），但不支撑结论。"""
    data = sources.normalise("reference_project", "claim_evidence", review_status="draft", commit="a" * 40)
    item = _evidence(_mission_records(source_data=data))
    assert item["source_type"] == "repository"
    assert item["admissible"] is False
    assert item["review_status"] == "draft"


def test_background_source_is_never_admissible():
    """背景用途即使审核通过也不能支撑结论。"""
    data = sources.normalise("interview", "background", review_status="reviewed", commit="a" * 40)
    assert _evidence(_mission_records(source_data=data))["admissible"] is False


def test_legacy_source_keeps_working_and_reports_state():
    """契约前的来源保留可用，但状态明确是 legacy，不冒充已审核。"""
    item = _evidence(_mission_records(source_data={"commit": "b" * 40}))
    assert item["admissible"] is True
    assert item["review_status"] == "legacy"


def test_missing_source_is_not_admissible():
    """来源已被删除时，残留证据不能继续支撑结论。"""
    item = _evidence(_mission_records(source_data=None))
    assert item["admissible"] is False
    assert item["review_status"] == "missing"


def test_self_declared_claim_is_never_admissible():
    """没有仓库证据时，自述只能当素材。"""
    records = [_record("c1", "claim", text="我做过幂等改造")]
    context = build_context(records, action="interview")
    item = context["evidence"][0]
    assert item["source_type"] == "self_declared"
    assert item["admissible"] is False


def _item(source_type: str, admissible: bool) -> dict:
    return {"id": "x", "source_type": source_type, "admissible": admissible}


def test_citations_verdict_rejects_pure_self_declaration():
    """只有自述时不算存在证据。"""
    assert citations_verdict([_item("self_declared", False)]) == "no_repository"


def test_citations_verdict_accepts_fully_admitted_set():
    """全部引用都已准入时才 ok。"""
    assert citations_verdict([_item("repository", True), _item("repository", True)]) == "ok"


def test_citations_verdict_rejects_mixed_set():
    """一条已准入引用不能为同一裁决里未准入的引用背书——这是复核指出的漏洞。"""
    assert citations_verdict([_item("repository", True), _item("repository", False)]) == "inadmissible"
    assert citations_verdict([_item("repository", False), _item("repository", True)]) == "inadmissible"


def test_citations_verdict_prefers_missing_repository_reason():
    """自述 + 一条未准入证据时，先报「没有独立佐证」还是「未准入」要说清楚。

    这里引用集合里确实有 repository 证据（只是未准入），所以给 inadmissible，
    文案不会错误地指责用户只写了自述。
    """
    assert citations_verdict([_item("self_declared", False), _item("repository", False)]) == "inadmissible"
