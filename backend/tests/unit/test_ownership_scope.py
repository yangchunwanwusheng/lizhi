"""分工归属分四类，拿不准就保留原句等本人确认；限制只属于它所在的项目。"""
from proofpilot.domain import interview_catalog
from proofpilot.domain.candidate_materials import Inputs, organize_sources, shared_exclusions
from proofpilot.domain.reporting.interview_notes import review_hint


def _project(text):
    data, _ = organize_sources(Inputs(text="项目名称：知识库问答。" + text))
    return data, data["projects"][0]


def test_team_sentence_is_shared_not_someone_elses_and_keeps_numbers():
    data, p = _project("我们把chunk从500调到200后，召回率从0.61提升到0.78。")
    assert "500调到200" in p["shared"] and "0.78" in p["shared"]
    assert not p["exclusions"] and not data["exclusions"] and not p["contribution"]


def test_sentences_without_a_subject_are_kept_for_confirmation():
    text = "登录模块是AI写的。测试集和训练集同源。响应时间从3秒降到800毫秒。"
    _, p = _project(text)
    for piece in ("AI写的", "测试集和训练集同源", "800毫秒"):
        assert piece in p["unstated"]
    assert not p["contribution"] and not p["exclusions"]


def test_four_categories_are_separated():
    _, p = _project("我负责评测脚本。前端由队友负责。我和同事一起设计了接口。缓存命中率达到九成。")
    assert p["contribution"] == "我负责评测脚本"
    assert p["exclusions"] == "前端由队友负责"
    assert p["shared"] == "我和同事一起设计了接口"
    assert p["unstated"] == "缓存命中率达到九成"


def test_extraction_does_not_copy_project_limits_into_the_global_field():
    data, _ = organize_sources(Inputs(text="项目：订单工具\n我负责重试，检索由同事负责。\n项目：任务队列\n我负责去重。"))
    assert data["exclusions"] == ""
    assert data["projects"][0]["exclusions"] == "检索由同事负责"
    assert data["projects"][1]["exclusions"] == ""


def _doc(global_text, *projects):
    return {"exclusions": global_text, "projects": [
        {"id": f"p{i}", "name": f"项目{i}", "contribution": "我负责评测", "exclusions": x} for i, x in enumerate(projects)]}


def test_single_project_limit_is_not_repeated_as_shared():
    doc = _doc("前端由队友负责", "前端由队友负责")
    assert shared_exclusions(doc) == ""
    catalog = interview_catalog.build({"dossier": doc}, {})
    assert catalog.exclusions == "" and catalog.projects[0].exclusions == "前端由队友负责"


def test_review_hint_reads_each_projects_own_limits():
    hint = review_hint({"profile": {"role": "后端"}, "material": {"dossier": _doc("", "前端由队友负责", "")}})
    assert "前端由队友负责" in hint and "项目0" in hint
    cleared = review_hint({"profile": {"role": "后端"}, "material": {"dossier": _doc("", "", "")}})
    assert "队友" not in cleared
