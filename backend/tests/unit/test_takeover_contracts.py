"""接手回归覆盖跨版本议程与归属边界。"""

from types import SimpleNamespace

from proofpilot.domain import interview_agenda as agenda
from proofpilot.domain import interview_catalog as catalog
from proofpilot.domain import live_dialogue as live


def test_replay_is_scoped_to_session_stage_and_project():
    """其他项目和控制事件不能消耗当前项目的追问深度。"""
    rows = [
        dict(turn_id="a", session_id="s", stage_id="resume", answer="我做了页面。",
             decision=dict(project_id="p1", asked_target="opening", next_target="opening",
                           probe="observe", difficulty=2)),
        dict(turn_id="b", session_id="s", stage_id="resume", control=True, answer="",
             decision=dict(project_id="p1", intent="rephrase", probe="observe")),
        dict(turn_id="c", session_id="s", stage_id="resume", answer="我做了调度。",
             decision=dict(project_id="p2", probe="observe")),
        dict(turn_id="d", session_id="other", stage_id="resume", answer="其他场次",
             decision=dict(project_id="p1", probe="observe")),
    ]
    view = agenda.restore({"id": "resume"}, live.active_records(rows, "s"), {}, "p1")
    assert view.depth == 1
    assert view.coverage == ("opening",)
    other = agenda.restore({"id": "resume"}, live.active_records(rows, "s"), {}, "p2")
    assert other.depth == 1


def test_switch_and_correction_hide_old_attribution():
    """更正职责后目录保留身份，隐藏未确认代码与结果。"""
    source = {"origin": "file", "commit": "v1", "claim": "",
              "dossier": {"projects": [
                  {"name": "订单台", "contribution": "我负责订单页面与提示。", "result": "已交付"},
                  {"name": "报表助手", "contribution": "我负责报表调度与文件校验。"}]}}
    base = catalog.build(source, {})
    first, second = base.projects
    turns = [dict(turn_id="c", session_id="s", stage_id="resume", control=True,
                  decision={"project_switch": {"project_id": second.project_id, "ownership": "teammate"}})]
    changed = catalog.with_corrections(base, turns, "s")
    target = catalog.target_for(changed, {"id": "resume", "project_id": first.project_id})
    assert target.project_id == second.project_id and target.ownership == "teammate"
    card = catalog.directory(changed, target)["本题项目"]
    assert card["本人陈述的分工"] == "以本场更正为准"
    assert card["已报告结果"] == "未归属本人" and "代码" not in card
    assert catalog.with_corrections(base, turns, "other").projects[1].ownership == "confirmed"


def test_transition_ignores_controls_but_accepts_answer():
    """接近预算时仅真实回答允许提前转场。"""
    stages = [{"id": "resume", "minutes": 8}, {"id": "design", "minutes": 8}]
    pace = dict(index=0, elapsed=400, budget_seconds=480, spent_seconds=400)
    body = SimpleNamespace(oral_only=False, correction_of=None)
    row = dict(turn_id="c", stage_id="resume", control=True, answer="")
    _, options, _ = live.transition_options({"stages": stages}, stages[0], [row], pace, None, body)
    assert "next" not in options
    _, options, _ = live.transition_options(
        {"stages": stages}, stages[0], [row, dict(row, turn_id="a", control=False, answer="我负责页面。")],
        pace, None, body)
    assert "next" in options


def test_reference_requires_real_identifier():
    """没有给出的标识不能被当作已读源码。"""
    evidence = [{"id": "src", "excerpt": "def save_order(): return 1"}]
    assert not agenda.unsupported_reference({}, "save_order()如何工作？", evidence, ["src"])
    assert agenda.unsupported_reference({}, "delete_order()如何工作？", evidence, ["src"])
    assert agenda.unsupported_reference({}, "题面明确要求去重", [], [])
    assert not agenda.unsupported_reference({}, "如何处理并发？", [], [])

def test_basis_distinguishes_example_and_personal_project():
    """示例不得展示为本人分工，切换为个人来源后才可展示。"""
    from proofpilot.domain import interview_basis, interview_catalog

    material = {"origin": "example", "claim": "示例代码", "dossier": {
        "projects": [{"name": "订单台", "contribution": "我负责页面提示。"}]}}
    plan = {"session_id": "s", "material": material, "profile": {"role": "开发"}}
    project = interview_catalog.catalog_for(plan).projects[0]
    stage = {"id": "resume", "opening": "你负责什么？", "project_id": project.project_id}
    example = interview_basis.explain(plan, stage, [])
    assert example["project"]["contribution"] == "" and "示例" in example["scope"]
    material["origin"] = "file"
    personal = interview_basis.explain(plan, stage, [])
    assert personal["project"]["contribution"] == "我负责页面提示。"

def test_employer_quote_must_be_verbatim_and_authorized():
    """招聘方答复只引用获授权的岗位原句，未知政策不作承诺。"""
    from proofpilot.domain.interview_dialogue import _employer_answer

    jd = "岗位说明：每月安排一次技术分享。"
    def response(quote, ids, kind="fact", topic="pay"):
        result = dict(next_action="answer", employer_topic=topic, employer_kind=kind,
                      employer_quote=quote, evidence_ids=ids)
        _employer_answer(result, jd, False)
        return result

    exact = response("每月安排一次技术分享。", ["role"], topic="growth")
    assert exact["reply_source"] == "posting" and "每月安排一次技术分享" in exact["next_step"]
    for quote, ids in [("每月安排两次技术分享", ["role"]), ("每月安排一次技术分享", ["reply"])]:
        unknown = response(quote, ids)
        assert unknown["reply_source"] == "unknown" and "还不能确定" in unknown["next_step"]
    hypothetical = response("", ["role"], kind="example", topic="mentoring")
    assert hypothetical["reply_source"] == "hypothetical" and "如果" in hypothetical["next_step"]
    pay = response("", ["role"], kind="example", topic="pay")
    assert pay["reply_source"] == "unknown"


def test_agenda_role_ranking_and_scope_recovery():
    """岗位词仅调整排序，不能将岗位要求视为本人覆盖。"""
    stage = {"id": "knowledge"}
    concurrent = agenda.restore(stage, [], {"jd": "并发事务"})
    retrieval = agenda.restore(stage, [], {"jd": "检索评测"})
    assert concurrent.next_option[0] == "concurrency"
    assert retrieval.next_option[0] == "testing"
    assert concurrent.coverage == retrieval.coverage == ()
    assert concurrent.level == retrieval.level == 2

def test_focus_respects_frozen_stage_bindings():
    """切项目可延续到未绑定经历题，岗位与源码题保持原边界。"""
    source = {"origin": "file", "claim": "", "dossier": {"projects": [
        {"name": "订单台", "contribution": "我负责页面。"},
        {"name": "报表助手", "contribution": "我负责调度。"},
    ]}}
    base = catalog.build(source, {})
    first, second = base.projects
    turns = [{"turn_id": "c", "session_id": "s", "stage_id": "resume",
              "decision": {"project_switch": {"project_id": second.project_id}}}]
    selected = catalog.with_corrections(base, turns, "s")
    assert catalog.target_for(selected, {"id": "resume", "project_id": first.project_id}) == second
    assert catalog.target_for(selected, {"id": "design"}) == second
    assert catalog.target_for(selected, {"id": "intro"}) == second
    assert catalog.target_for(selected, {"id": "design", "project_id": first.project_id}) == first
    assert catalog.target_for(selected, {"id": "knowledge"}) is None
    assert catalog.target_for(selected, {"id": "project", "project_id": first.project_id}) == first
