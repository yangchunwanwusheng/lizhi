"""开场先请人介绍自己；英文场的题面不能被中文盖掉。"""

import re

import pytest

from proofpilot.domain import interview_plan as agenda

HAN = re.compile(r"[一-鿿]")
JD = "负责检索评测，要求熟悉工具调用超时与幂等重试。必须处理多租户权限隔离，关注接口并发。"
LABS = {"retries": {"title": "防止重复投递", "skill_id": "permissions-recovery", "kind": "python", "split": "train",
                    "prompt": "同一条消息只能处理一次。"}}
SCAN = {
    "scan_id": "scan", "repository": "me/orders", "evidence_origin": "file", "source_file_sha256": "a" * 64,
    "counterfactual_probes": [{"question": "消息入队在提交前会怎样？", "path": "jobs.py", "skill_domain": "permissions-recovery",
                               "mutation_type": "order_swap", "probe_id": "p1"}],
}
PROJECTS = [
    {"name": "订单助手", "contribution": "我负责订单去重与超时重试。", "stack": "Python", "result": "", "quote": ""},
    {"name": "课表导出", "contribution": "我写了导出脚本。", "stack": "Python", "result": "", "quote": ""},
]


def plan_for(stages, *, language="zh", projects=PROJECTS, chosen=None, role="后端开发", scan=None, focus="balanced"):
    """走真实的开场入口，材料校验以外的每一层改写都生效。"""
    request = agenda.ConfirmedPlan(
        profile={"role": role, "jd": JD, "track": "rounds", "interviewer": "panel", "language": language,
                 "contribution": projects[0]["contribution"] if projects else ""},
        minutes=45, live={"focus": focus, "practice": "code" if "code" in stages else "vibe" if "vibe" in stages else "auto"},
        dossier_id="d" * 32,
        stages=[{"id": key, "minutes": 45 - len(stages) + 1 if i == 0 else 1,
                 **({"project_index": chosen} if chosen is not None and key in {"intro", "resume", "design"} else {})}
                for i, key in enumerate(stages)],
    )
    source = {"scan_id": scan and scan["scan_id"], "origin": "file" if scan else "role", "repository": "me/orders",
              "commit": "a" * 64, "claim": projects[0]["contribution"] if projects else "", "previous": None,
              "dossier_id": "d" * 32, "dossier": {"role": role, "company": "", "jd": JD, "projects": projects, "priority": ""}}
    original = agenda.planning_material
    agenda.planning_material = lambda *_: source
    try:
        return agenda.build_plan(request, scan, LABS, [])
    finally:
        agenda.planning_material = original


def opening(**kwargs):
    return plan_for(["intro", "match"], **kwargs)["stages"][0]["opening"]


def test_opening_invites_a_self_introduction_before_any_project_question():
    default = opening()
    assert "自我介绍" in default and "后端开发" in default and "岗位" in default
    assert "订单助手" not in default and "负责什么" not in default
    picked = opening(chosen=1)
    assert "自我介绍" in picked and "课表导出" in picked
    assert picked.index("自我介绍") < picked.index("课表导出"), "先请人介绍自己，项目只提示多讲几句"
    nothing = opening(projects=[])
    assert "自我介绍" in nothing and "后端开发" in nothing


def test_opening_preview_matches_what_the_session_will_say():
    query = agenda.PlanningInput(profile={"role": "后端开发", "track": "rounds", "interviewer": "panel"}, minutes=30, live={})
    options = agenda.plan_catalog(query, agenda.material(query.profile, None, []), None, LABS)
    assert "自我介绍" in next(o["opening"] for o in options if o["id"] == "intro")
    # 旧版工作区不带live，同样先请人介绍自己。
    classic = agenda.PlanningInput(profile={"role": "后端开发"}, minutes=30)
    options = agenda.plan_catalog(classic, agenda.material(classic.profile, None, []), None, LABS)
    assert "自我介绍" in next(o["opening"] for o in options if o["id"] == "intro")


@pytest.mark.parametrize("chosen", [None, 1])
@pytest.mark.parametrize("projects", [PROJECTS, []])
@pytest.mark.parametrize("role", ["Backend Engineer", "后端开发"])
def test_english_interview_opens_and_continues_in_english(chosen, projects, role):
    if chosen is not None and not projects:
        pytest.skip("没有项目时没有可指定的对象")
    stages = ["intro", "resume", "knowledge", "design", "industry", "match", "questions"]
    if not projects:
        stages.remove("resume")
    plan = plan_for(stages, language="en", projects=projects, chosen=chosen, role=role)
    by_id = {s["id"]: s["opening"] for s in plan["stages"]}
    assert "introduce yourself" in by_id["intro"]
    assert not {k: v for k, v in by_id.items() if HAN.search(v)}


@pytest.mark.parametrize("practice", ["code", "vibe"])
def test_english_source_and_coding_questions_are_not_overwritten_in_chinese(practice):
    plan = plan_for(["project", practice, "match"], language="en", scan=SCAN)
    assert not [s["opening"] for s in plan["stages"] if HAN.search(s["opening"])]
    source = plan["stages"][0]
    # 核对原函数时按冻结题面比对，两处必须是同一句。
    assert source["opening"] == source["probe"]["question"]
    chinese = plan_for(["project", practice, "match"], scan=SCAN)["stages"][0]
    assert chinese["opening"] == SCAN["counterfactual_probes"][0]["question"] == chinese["probe"]["question"]


# ---------------------------------------------------------------- 时长


def minutes(total, **stage_weights):
    items = [{"id": key, "weight": weight, **({"min_minutes": 3, "max_minutes": 5} if key == "intro" else {})}
             for key, weight in stage_weights.items()]
    parts = {p["id"]: p["minutes"] for p in agenda.allocate(items, total)}
    assert sum(parts.values()) == total and all(v >= 1 for v in parts.values())
    return parts


@pytest.mark.parametrize("total", [15, 20, 30, 45, 60, 90])
@pytest.mark.parametrize("focus", ["balanced", "communication", "project"])
@pytest.mark.parametrize("contribution", ["", "我做了订单去重"])
def test_introduction_gets_room_for_a_real_answer_and_one_followup(total, focus, contribution):
    query = agenda.PlanningInput(
        profile={"role": "后端开发", "track": "rounds", "interviewer": "panel", "contribution": contribution},
        minutes=total, live={"focus": focus})
    source = agenda.material(query.profile, None, [])
    stages = {s["id"]: s["minutes"] for s in agenda.recommend(query, source, agenda.plan_catalog(query, source, None, LABS))}
    assert sum(stages.values()) == total and all(v >= 1 for v in stages.values())
    if "intro" in stages:
        assert 3 <= stages["intro"] <= 5, stages


def test_introduction_bounds_never_break_the_total():
    assert minutes(20, intro=3, project=8, code=9, resume=6, match=5)["intro"] == 3
    assert minutes(60, intro=6, match=10, questions=3)["intro"] == 5
    assert minutes(20, intro=3) == {"intro": 20}
    # 时间不够分时先保证每个环节都有一分钟。
    assert minutes(4, intro=3, resume=6, match=5) == {"intro": 2, "resume": 1, "match": 1}
    assert minutes(3, intro=3, resume=6, match=5) == {"intro": 1, "resume": 1, "match": 1}
