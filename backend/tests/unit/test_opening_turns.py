"""开场先请人介绍自己，至少一问一追才转场；英文场的题面不能被中文盖掉。"""

import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from proofpilot.domain import interview_plan as agenda
from proofpilot.domain import live_dialogue as live
from proofpilot.domain import studio_workflow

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


# ---------------------------------------------------------------- 一问一追再转场

INTRO = {"id": "intro", "title": "自我介绍", "host": "技术面试官", "minutes": 3, "opening": "先请你做个自我介绍。"}
NEXT = {"id": "resume", "title": "项目经历", "host": "技术负责人", "minutes": 8, "opening": "哪个决定是你自己做的？"}
CODE = {"id": "code", "title": "独立编程", "host": "技术面试官", "minutes": 8, "opening": "看道题。", "task_summary": "去重"}
SAID = "我是计算机专业大四的学生，去年做过一个订单系统，我负责消息去重和超时重试。"


def ready(monkeypatch, *, following=NEXT, answer=SAID, language="zh"):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    plan = {"session_id": "s", "stages": [INTRO, following, {**NEXT, "id": "questions", "title": "候选人反问", "minutes": 3}],
            "live": {"kind": "full"}, "interaction_policy": "host-v2",
            "profile": {"role": "后端开发", "company": "", "jd": "", "goal": "", "language": language}, "material": {"claim": SAID}}
    pace = dict(index=0, elapsed=95, budget_seconds=180, spent_seconds=95, remaining_seconds=745)
    body = SimpleNamespace(answer=answer, oral_only=False, correction_of=None, interaction_mode="voice")
    return plan, pace, body


def opened(plan, pace, body, rows=()):
    return set(live.transition_options(plan, INTRO, list(rows), pace, None, body)[1])


@pytest.mark.parametrize("following", [NEXT, CODE])
@pytest.mark.parametrize("spent", [20, 95, 178, 260])
def test_first_answer_is_followed_up_before_leaving_the_introduction(monkeypatch, following, spent):
    plan, pace, body = ready(monkeypatch, following=following)
    pace.update(elapsed=spent, spent_seconds=spent, remaining_seconds=840 - spent)
    actions = opened(plan, pace, body)
    assert "ask" in actions and not actions & {"next", "invite", "oral", "finish"}
    # 只要过题意、想过一会儿，都还不算介绍过自己。
    asked = {"turn_id": "a", "session_id": "s", "stage_id": "intro", "question": "q", "answer": "什么意思？",
             "decision": {"intent": "rephrase"}}
    actions = opened(plan, pace, body, [asked])
    assert "ask" in actions and not actions & {"next", "invite", "oral"}
    done = {**asked, "answer": SAID, "decision": {"intent": "ask"}}
    after = opened(plan, pace, body, [done])
    assert {"next", "invite"} & after, "追问过一次就可以往下走"


def test_correcting_the_only_introduction_still_leaves_one_followup(monkeypatch):
    plan, pace, body = ready(monkeypatch)
    body.correction_of = "a"
    actions = opened(plan, pace, body)
    assert "ask" in actions and "next" not in actions


def test_introduction_may_end_early_only_when_the_session_is_really_out_of_time(monkeypatch):
    plan, pace, body = ready(monkeypatch)
    # 剩下的时间只够每个环节各一分钟，再追问后面的环节就没了。
    pace.update(elapsed=700, spent_seconds=700, remaining_seconds=140)
    assert "next" in opened(plan, pace, body)


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("raised", [True, False])
async def test_model_insisting_on_moving_on_gets_a_question_not_an_error(monkeypatch, language, raised):
    answer = SAID if language == "zh" else "I'm a final-year student. I built the retry logic for an order system."
    plan, pace, body = ready(monkeypatch, language=language, answer=answer)

    async def generate(*args, **kwargs):
        assert "next" not in {c["action"] for c in kwargs["candidates"]}
        if raised:
            # 工作流先一步拦下未开放的动作，后端只收到一个带原因的失败。
            raise HTTPException(502, "回复未通过证据核对，请稍后重试。", headers={"X-Workflow-Failure": "action"})
        return {"action": "next", "line": "那我们进入下一环节。", "evidence_ids": ["reply"], "engine": "test", "usage": {}}

    out = await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, generate)
    assert out["next_action"] == "clarify" and "move_to" not in out and out["answer"] == answer
    assert out["decision"]["intent"] == "ask" and out["decision"]["wording"] == "stage_prompt"
    assert out["followup_question"].endswith(("？", "?")) and out["followup_question"] != INTRO["opening"]
    assert bool(HAN.search(out["followup_question"])) is (language == "zh")


@pytest.mark.parametrize("language", ["zh", "en"])
async def test_a_refused_choice_before_a_hands_on_stage_still_asks_first(monkeypatch, language):
    """下一环节要动手，只开放了邀请和口述。模型选错时不能跳过邀请，直接把人带进编程题。"""
    plan, pace, body = ready(monkeypatch, following=CODE, language=language)
    pace.update(elapsed=178, spent_seconds=178, remaining_seconds=662)
    told = {"turn_id": "a", "session_id": "s", "stage_id": "intro", "question": "q", "answer": SAID, "decision": {"intent": "ask"}}

    async def generate(*args, **kwargs):
        assert not {"ask", "next"} & {c["action"] for c in kwargs["candidates"]}
        raise HTTPException(502, "回复未通过证据核对，请稍后重试。", headers={"X-Workflow-Failure": "action"})

    out = await live.respond("m", plan, INTRO, [told], INTRO["opening"], body, pace, told, generate)
    assert out["next_action"] == "challenge" and out["move_to"] == out["challenge_mode"] == "code"
    assert out["followup_question"].endswith(("？", "?")) and out["answer"] == SAID
    assert bool(HAN.search(out["followup_question"])) is (language == "zh")


async def test_insisting_on_a_closed_action_without_a_question_left_moves_on(monkeypatch):
    plan, pace, body = ready(monkeypatch)
    pace.update(elapsed=830, spent_seconds=830, remaining_seconds=10)

    async def generate(*args, **kwargs):
        raise HTTPException(502, "回复未通过证据核对，请稍后重试。", headers={"X-Workflow-Failure": "action"})

    out = await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, generate)
    assert out["move_to"] == "resume" and out["followup_question"].endswith(NEXT["opening"])


async def test_a_service_that_cannot_be_reached_still_asks_for_a_retry(monkeypatch):
    plan, pace, body = ready(monkeypatch)

    async def generate(*args, **kwargs):
        raise HTTPException(503, "面试服务暂不可用，请稍后重试。")

    with pytest.raises(HTTPException):
        await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, generate)


async def test_introduction_prompt_does_not_pin_the_answer_to_the_first_project(monkeypatch):
    plan, pace, body = ready(monkeypatch)
    plan["material"]["dossier"] = {"projects": PROJECTS}
    stage = {**INTRO, "project_id": live.interview_catalog.catalog_for(plan, [], "s").projects[0].project_id}
    seen = []

    async def generate(purpose, mid, instruction, evidence, **kwargs):
        seen.append(instruction)
        return {"action": "ask", "line": "消息去重那一步，你当时是怎么判断重复的？", "evidence_ids": ["reply"],
                "engine": "test", "usage": {}}

    await live.respond("m", plan, stage, [], INTRO["opening"], body, pace, None, generate)
    assert "本题问的是" not in seen[0]


def test_fallback_question_does_not_quote_name_school_or_year():
    from proofpilot.domain import turn_rules

    assert turn_rules.grounded_question("面试官好，我叫小林，我是计算机专业大四的学生，谢谢面试官给我这次机会。", []) == (None, None)
    line, quoted = turn_rules.grounded_question("我叫小林，我是计算机专业大四的学生，毕业设计做了一个课程推荐系统。", [])
    assert quoted == "毕业设计做了一个课程推荐系统"


@pytest.mark.parametrize(("said", "kind", "expected"), [
    ("Could you say that again?", "repeat", INTRO["opening"]),
    ("Sorry, let me think for a second.", "wait", "Take your time."),
])
async def test_english_requests_are_not_recorded_as_answers(monkeypatch, said, kind, expected):
    plan, pace, body = ready(monkeypatch, language="en", answer=said)

    async def generate(*args, **kwargs):
        assert kind in kwargs["allowed_exchanges"]
        return {"action": "rephrase" if kind == "repeat" else "wait", "line": "Sure.", "interaction": kind,
                "evidence_ids": ["reply"], "engine": "test", "usage": {}}

    out = await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, generate)
    assert out["control"] is True and out["answer"] == "" and out["followup_question"] == expected


async def test_english_interview_never_falls_back_to_chinese(monkeypatch):
    plan, pace, body = ready(monkeypatch, language="en", answer="Can we go to another topic?")
    changed = await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, None)
    assert changed["control"] is True and not HAN.search(changed["followup_question"])

    # 模型自己想等一等，但对方已经答完了：不能把一句“慢慢想”当成下一问。
    body.answer = "I rebuilt the retry logic and cut duplicate orders."

    async def generate(*args, **kwargs):
        return {"action": "wait", "line": "Take your time.", "evidence_ids": ["reply"], "engine": "test", "usage": {}}

    out = await live.respond("m", plan, INTRO, [], INTRO["opening"], body, pace, None, generate)
    assert out["answer"] == body.answer and out["followup_question"].endswith("?") and not HAN.search(out["followup_question"])


@pytest.mark.parametrize(("failure", "kept"), [("action", "action"), ("connect", None), (None, None)])
async def test_closed_action_reason_survives_the_service_boundary(monkeypatch, failure, kept):
    """工作流和后端是两个进程，原因要带得过来，否则只能当成一般失败报错。"""
    def handler(request):
        return httpx.Response(502, json={"detail": "x"}, headers={"X-Workflow-Failure": failure} if failure else {})

    real = httpx.AsyncClient
    monkeypatch.setattr(studio_workflow.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), timeout=kw.get("timeout")))
    monkeypatch.setattr(studio_workflow, "get_settings",
                        lambda: SimpleNamespace(jiuwen_url="http://workflow", jiuwen_service_token="t"))
    with pytest.raises(HTTPException) as caught:
        await studio_workflow.invoke_workflow({"request_id": "r"})
    assert (caught.value.headers or {}).get("X-Workflow-Failure") == kept
