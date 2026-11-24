"""岗位包契约：目录、能力状态与旧文本兼容。"""

import pytest

from proofpilot.domain import roles
from proofpilot.domain.contracts import (
    CODE_ROLE_CONFLICT,
    CODE_ROLE_UNAVAILABLE,
    CODE_ROLE_UNKNOWN,
    resolve_role,
)
from proofpilot.core.errors import InvalidInputError, StateConflictError

AGENT = "agent-app-dev"
INFRA = "ai-infra"


def test_catalog_separates_role_from_language():
    """岗位描述方向，语言偏好单列；Agent 应用是候选主入口。"""
    profile = roles.public_profile(AGENT)
    assert profile["title"] == "Agent 应用开发"
    assert profile["status"] == "preview"
    assert profile["languages"] == ["python"]
    assert {item["skill_id"] for item in profile["skills"]} == {
        "tool-calling",
        "retrieval",
        "agent-evaluation",
        "context-management",
        "programming-api",
        "llm-structured-output",
        "permissions-recovery",
        "cost-observability",
    }


def test_public_profile_hides_matching_aliases():
    """对外只暴露技能标识与名称，不暴露匹配别名。"""
    profile = roles.public_profile(AGENT)
    for skill in profile["skills"]:
        assert set(skill) == {"skill_id", "name"}


def test_planned_role_is_not_open_for_new_missions():
    """planned 只登记不开放，preview 允许建任务。"""
    assert roles.accepts_new_missions(AGENT) is True
    assert roles.accepts_new_missions(INFRA) is False
    assert roles.accepts_new_missions("no-such-role") is False


def test_unknown_role_is_rejected():
    """未知 role_id 明确拒绝，不回落到任意默认岗位。"""
    with pytest.raises(InvalidInputError) as error:
        resolve_role("no-such-role", None)
    assert error.value.code == CODE_ROLE_UNKNOWN


def test_planned_role_is_rejected_with_conflict():
    """未开放岗位不能建任务。"""
    with pytest.raises(StateConflictError) as error:
        resolve_role(INFRA, None)
    assert error.value.code == CODE_ROLE_UNAVAILABLE


def test_role_id_pins_title_and_revision():
    """role_id 决定岗位名称，并钉住当前目录版本。"""
    values = resolve_role(AGENT, None)
    assert values == {"role": "Agent 应用开发", "role_id": AGENT, "profile_revision": roles.PROFILE_REVISION}


def test_role_id_and_matching_text_is_accepted():
    """同时给出与目录一致的名称不算矛盾。"""
    values = resolve_role(AGENT, "Agent 应用开发")
    assert values["role_id"] == AGENT


def test_conflicting_role_id_and_text_is_rejected():
    """两种岗位同时出现且互相矛盾时拒绝，不做静默取舍。"""
    with pytest.raises(InvalidInputError) as error:
        resolve_role(AGENT, "Java 后端")
    assert error.value.code == CODE_ROLE_CONFLICT


def test_legacy_role_text_is_kept_verbatim():
    """旧文本按原样写入，不映射成新岗位，也不写目录版本。"""
    values = resolve_role(None, "Python 后端")
    assert values == {"role": "Python 后端", "role_id": None, "profile_revision": None}


def test_missing_role_is_rejected():
    """既没有 role_id 也没有文本时拒绝，而不是默认成某个岗位。"""
    with pytest.raises(InvalidInputError) as error:
        resolve_role(None, "   ")
    assert error.value.code == CODE_ROLE_CONFLICT


def test_role_text_length_is_bounded():
    """旧文本仍需受列宽约束。"""
    with pytest.raises(InvalidInputError):
        resolve_role(None, "岗" * 41)


def _variant(monkeypatch, key: str, **overrides):
    """在目录里临时挂一个变体岗位，用完自动还原。"""
    base = roles.profile(AGENT)
    monkeypatch.setitem(roles.ROLE_PROFILES, key, {**base, **overrides})
    return key


def test_available_role_requires_real_content(monkeypatch):
    """available 必须有真实存在的关联题族：空关联或写错的标识都不算就绪。"""
    empty = _variant(monkeypatch, "empty-avail", status="available", families=[])
    assert roles.content_ready(empty) is False
    assert roles.accepts_new_missions(empty) is False

    broken = _variant(monkeypatch, "broken-avail", status="available", families=["no-such-family"])
    assert roles.content_ready(broken) is False
    assert roles.accepts_new_missions(broken) is False

    ready = _variant(monkeypatch, "ready-avail", status="available", families=["sequence-initialization"])
    assert roles.content_ready(ready) is True
    assert roles.accepts_new_missions(ready) is True


def test_preview_may_lack_content_but_planned_never_opens(monkeypatch):
    """preview 允许暂时没有专属题族；planned 即使内容齐全也不开放。"""
    preview = _variant(monkeypatch, "empty-preview", status="preview", families=[])
    assert roles.content_ready(preview) is True
    assert roles.accepts_new_missions(preview) is True

    planned = _variant(monkeypatch, "loaded-planned", status="planned", families=["sequence-initialization"])
    assert roles.content_ready(planned) is True
    assert roles.accepts_new_missions(planned) is False


def test_current_catalog_declares_content_dependencies():
    """现有岗位都要显式声明关联题族（可为空），并且声明的内容真实存在。"""
    for role_id in roles.ROLE_PROFILES:
        value = roles.profile(role_id)
        assert "families" in value, role_id
        assert roles.content_ready(role_id) is True, role_id
        known = roles.known_families()
        assert all(family in known for family in value["families"]), role_id


def _old_snapshot(title="Agent 应用开发（旧版）", skill_id="tool-calling"):
    """构造一份历史目录快照，用来验证旧任务读的是自己那个版本。"""
    base = roles.profile(AGENT)
    base["title"] = title
    base["skills"] = [{"skill_id": skill_id, "name": "旧版技能名", "aliases": ["旧别名"]}]
    return {AGENT: base}


def test_profile_at_reads_the_pinned_revision(monkeypatch):
    """按任务钉住的版本取岗位包，取到的是当时的内容而不是当前目录。"""
    monkeypatch.setitem(roles.PROFILE_HISTORY, "2026-10-01.0", _old_snapshot())
    old = roles.profile_at(AGENT, "2026-10-01.0")
    current = roles.profile_at(AGENT, roles.PROFILE_REVISION)
    assert old["title"] == "Agent 应用开发（旧版）"
    assert [item["skill_id"] for item in old["skills"]] == ["tool-calling"]
    assert current["title"] == "Agent 应用开发"
    assert len(current["skills"]) > 1


def test_profile_at_returns_none_when_revision_is_unknown():
    """版本没有快照时返回 None，由调用方显式降级，不能拿当前内容顶上。"""
    assert roles.profile_at(AGENT, "2099-01-01.9") is None


def test_role_view_uses_historical_snapshot(monkeypatch):
    """旧任务即使目录改了名，投影仍给当时的标题与技能。"""
    from types import SimpleNamespace

    from proofpilot.domain.projections import role_view

    monkeypatch.setitem(roles.PROFILE_HISTORY, "2026-10-01.0", _old_snapshot())
    mission = SimpleNamespace(role_id=AGENT, profile_revision="2026-10-01.0", role="建任务时的文本")
    view = role_view(mission)
    assert view["title"] == "Agent 应用开发（旧版）"
    assert view["profile_revision"] == "2026-10-01.0"
    assert [item["skill_id"] for item in view["skills"]] == ["tool-calling"]
    assert view["status"] == "preview"


def test_role_view_degrades_without_reinventing_content():
    """版本无快照时明确 unresolved：既不贴当前目录内容，也不装作岗位被移除。"""
    from types import SimpleNamespace

    from proofpilot.domain.projections import role_view

    mission = SimpleNamespace(role_id=AGENT, profile_revision="2099-01-01.9", role="建任务时的文本")
    view = role_view(mission)
    assert view["status"] == "unresolved"
    assert view["title"] == "建任务时的文本"
    assert view["skills"] == [] and view["languages"] == []
    assert view["profile_revision"] == "2099-01-01.9"


def test_role_view_marks_removed_role_as_retired():
    """岗位在当前目录和历史快照里都不存在，才是 retired。"""
    from types import SimpleNamespace

    from proofpilot.domain.projections import role_view

    mission = SimpleNamespace(role_id="ghost-role", profile_revision="2026-11-04.1", role="幽灵岗位")
    view = role_view(mission)
    assert view["status"] == "retired"
    assert view["title"] == "幽灵岗位"


def test_historical_2026_11_07_snapshot_preserved_when_agent_families_added():
    """升级目录关联 E07 题族后，钉在 2026-11-07.1 的旧任务仍读到空 families 快照。"""
    old = roles.profile_at(AGENT, "2026-11-07.1")
    current = roles.profile_at(AGENT, roles.PROFILE_REVISION)
    assert old is not None and old["families"] == []
    assert len(old["skills"]) == 8
    assert current is not None and set(current["families"]) >= {"agent-tool-authorization", "agent-rag-evidence"}
    assert current["status"] == "preview"
