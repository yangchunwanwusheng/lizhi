"""来源契约、JD 关联与契约样例：全部不依赖数据库。"""

import pytest

from proofpilot.domain import samples, sources
from proofpilot.domain.challenges import catalog
from proofpilot.domain.contracts import jd_skill_links


def _source(**overrides):
    base = {"source_kind": "user_project", "purpose": "claim_evidence", "review_status": "reviewed", "revision": 1}
    return {**base, **overrides}


def test_source_kinds_cover_the_four_declared_categories():
    """四类来源固定：知识、面经、用户项目、参考项目。"""
    assert set(sources.SOURCE_KINDS) == {"knowledge", "interview", "user_project", "reference_project"}


def test_normalise_rejects_values_outside_the_vocabulary():
    """枚举外的来源类型、用途、审核状态一律拒绝，不做兜底猜测。"""
    with pytest.raises(ValueError):
        sources.normalise("blog", "background")
    with pytest.raises(ValueError):
        sources.normalise("knowledge", "training")
    with pytest.raises(ValueError):
        sources.normalise("knowledge", "background", review_status="approved")


def test_normalise_rejects_non_positive_revision():
    """版本必须是正整数：0 会让「内容变过」和「没变过」无法区分。"""
    with pytest.raises(ValueError):
        sources.normalise("knowledge", "background", revision=0)
    with pytest.raises(ValueError):
        sources.normalise("knowledge", "background", revision="1")


def test_legacy_source_is_not_treated_as_reviewed():
    """旧记录缺字段时是 legacy，不能因为「以前就在库里」就算已审核。"""
    legacy = {"commit": "abc", "evidence": []}
    assert sources.review_state(legacy) == "legacy"
    assert sources.source_kind(legacy) is None
    assert sources.revision(legacy) == 0
    assert sources.admitted_to_catalog(legacy) is False
    assert sources.supports_evidence(legacy) is False


def test_only_reviewed_sources_enter_catalog():
    """draft 与 rejected 都不进普通目录；只有 reviewed 才进。"""
    assert sources.admitted_to_catalog(_source(review_status="draft")) is False
    assert sources.admitted_to_catalog(_source(review_status="rejected")) is False
    assert sources.admitted_to_catalog(_source(review_status="reviewed")) is True


def test_background_and_prompt_sources_never_support_evidence():
    """背景材料与题面即使已审核，也不能支撑能力结论。"""
    assert sources.supports_evidence(_source(purpose="claim_evidence")) is True
    assert sources.supports_evidence(_source(purpose="background")) is False
    assert sources.supports_evidence(_source(purpose="question_prompt")) is False


def test_interview_source_can_be_catalogued_but_stays_weak():
    """面经可以进目录作背景，但不能当作证据。"""
    data = _source(source_kind="interview", purpose="background", review_status="reviewed")
    assert sources.admitted_to_catalog(data) is True
    assert sources.supports_evidence(data) is False


def test_public_source_hides_nothing_but_reports_state():
    """对外视图给出分类、状态与准入结果，不复制正文。"""
    view = sources.public_source(_source())
    assert view == {
        "source_kind": "user_project",
        "purpose": "claim_evidence",
        "review_status": "reviewed",
        "revision": 1,
        "catalog_admitted": True,
        "supports_evidence": True,
    }


def test_jd_without_text_produces_no_skill_conclusion():
    """没有 JD 原文时不推断技能缺口，也不给结论。"""
    result = jd_skill_links("", "Python 后端")
    assert result["status"] == "no_text"
    assert result["skills"] == []
    assert result["conclusions"] == []


def test_jd_hit_is_a_candidate_not_a_capability():
    """命中只说明原文提到，状态是待确认，且结论区恒为空。"""
    result = jd_skill_links("熟悉 Python 与 SQL，做过幂等改造")
    assert result["status"] == "needs_confirmation"
    ids = {item["skill_id"] for item in result["skills"]}
    assert {"python", "sql", "idempotency"}.issubset(ids)
    assert result["conclusions"] == []
    assert all(item["status"] == "needs_confirmation" for item in result["skills"])
    for item in result["skills"]:
        assert item["evidence"], "命中必须带原文区间"
        assert {"field", "quote", "start", "end"} == set(item["evidence"][0])


def test_jd_without_match_is_not_a_gap():
    """有原文但没命中词表，不等于技能缺口，只是无结论。"""
    result = jd_skill_links("负责团队协作与需求沟通")
    assert result["status"] == "no_match"
    assert result["skills"] == []
    assert result["conclusions"] == []


def test_sample_names_are_frozen():
    """四个契约样例固定，顺序稳定，供下游文档与测试引用。"""
    assert samples.SAMPLE_NAMES == ("no_jd", "no_project", "source_invalid", "unknown_usage")
    assert [item["name"] for item in samples.all_samples()] == list(samples.SAMPLE_NAMES)
    with pytest.raises(ValueError):
        samples.build("partial_jd")


def test_no_sample_fabricates_a_conclusion():
    """四种不完整状态都不产生能力结论——缺信息不能被读成能力差或成功。"""
    for sample in samples.all_samples():
        assert sample["conclusions"] == [], sample["name"]
        assert sample["reason"], sample["name"]


def test_unknown_usage_is_unknown_not_zero():
    """供应商没回报用量时费用是 None，不是 0 元；未知不等于免费。"""
    sample = samples.build("unknown_usage")
    assert sample["metrics"]["usage_reported"] is False
    assert sample["budget"]["pricing"]["known"] is False
    assert sample["budget"]["accounts"]["cost_micros"]["committed"] is None
    assert sample["budget"]["accounts"]["cost_micros"]["remaining"] is None


def test_source_invalid_keeps_valid_sources_and_flags_degradation():
    """部分来源失效时，失效的退出目录，有效的保留，并整体标注降级。"""
    sample = samples.build("source_invalid")
    admitted = [item for item in sample["sources"] if item["catalog_admitted"]]
    rejected = [item for item in sample["sources"] if not item["catalog_admitted"]]
    assert len(admitted) == 1 and len(rejected) == 1
    assert sample["degraded"] is True


def test_catalog_never_exposes_answers_or_hidden_tests():
    """对外题面白名单：不含答案、解释、提示正文与隐藏测试。"""
    forbidden = {"answer", "options_answer", "explanation", "hint", "tests", "function"}
    for entry in catalog():
        leaked = forbidden.intersection(entry)
        assert not leaked, f"{entry['id']} 泄露了 {leaked}"


def test_catalog_declares_hint_and_feedback_exposure():
    """帮助暴露字段：训练题有提示且即时反馈，复测题两者都不给。"""
    entries = {entry["id"]: entry for entry in catalog()}
    training = entries["python-boundary"]
    retest = entries["python-retest"]
    assert training["hint_exposure"] == "training_only"
    assert training["feedback_exposure"] == "immediate"
    assert retest["hint_exposure"] == "none"
    assert retest["feedback_exposure"] == "after_mission"


def test_jd_links_use_the_role_package_vocabulary():
    """AI 岗位的 JD 关联走岗位包自己的词表，而不是只用 Python/SQL 旧表。"""
    result = jd_skill_links("需要 tool calling、RAG 和 Agent 评测经验", "Agent 应用开发", role_id="agent-app-dev")
    assert result["vocabulary"] == "role_package"
    assert result["role_id"] == "agent-app-dev"
    assert result["status"] == "needs_confirmation"
    ids = {item["skill_id"] for item in result["skills"]}
    assert ids == {"tool-calling", "retrieval", "agent-evaluation"}
    assert result["conclusions"] == []
    # 命中带原文区间，语义仍是待确认
    assert all(item["status"] == "needs_confirmation" and item["evidence"] for item in result["skills"])


def test_role_vocabulary_does_not_leak_legacy_terms():
    """岗位词表只含该岗位声明的技能：SQL 不在 Agent 岗位包里，就不该命中。"""
    result = jd_skill_links("熟悉 SQL 与 Python", "Agent 应用开发", role_id="agent-app-dev")
    assert result["vocabulary"] == "role_package"
    assert result["status"] == "no_match"
    assert result["skills"] == []


def test_legacy_text_missions_keep_the_old_vocabulary():
    """没有岗位包的旧任务仍用旧词表，不能被新词表悄悄改写。"""
    result = jd_skill_links("熟悉 Python 与 SQL，做过幂等改造")
    assert result["vocabulary"] == "legacy"
    assert result["role_id"] is None
    assert {item["skill_id"] for item in result["skills"]} == {"python", "sql", "idempotency"}


def test_unknown_profile_revision_does_not_fall_back_to_old_vocabulary():
    """岗位版本取不到词表时明确降级，不拿旧词表冒充岗位词表。"""
    result = jd_skill_links("熟悉 Python", "Agent 应用开发", role_id="agent-app-dev", profile_revision="2099-01-01.9")
    assert result["status"] == "vocabulary_unavailable"
    assert result["skills"] == []
    assert result["conclusions"] == []
    assert "不退回旧词表" in result["reason"]
