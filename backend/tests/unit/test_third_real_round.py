"""照着第三场试用面试的记录写的回归。模型是替身，看听没听懂、放行了什么、换到哪个项目。"""

import re
from types import SimpleNamespace

import pytest

from proofpilot.domain import (
    casefile,
    guide,
    interview_catalog,
    interview_modules,
    interview_objectives,
    tempo,
    turn_rules,
)
from proofpilot.domain.reporting.questions import bare_question
from tests.unit.test_guide_turns import ANSWER, say, setup

RETRY = {"name": "重试库retry", "contribution": "给不稳定的调用加自动重试，有次数上限、退避倍数和随机抖动。", "stack": "Python", "result": "", "quote": ""}
CONTRACT = {"name": "合同问答助手", "contribution": "检索同时用条款编号和向量找，找不到依据就直说。回答必须带条款引用。", "stack": "FastAPI、向量检索", "result": "", "quote": ""}
ENOUGH = "重试库这边我讲得差不多了，后面能不能问得简单一点，先聊聊合同问答那个项目？"
CODE = "def retry_call(f, tries=-1, delay=0, max_delay=None, backoff=1, jitter=0): ..."


def two_projects(monkeypatch, *stages, probe=True):
    """照真机那份计划：源码推演读重试库，后面跟着别的环节。"""
    plan, pace = setup(monkeypatch)
    plan["material"]["dossier"]["projects"] = [RETRY, CONTRACT]
    ids = [p.project_id for p in interview_catalog.catalog_for(plan, (), "s").projects]
    first = {"id": "project", "project_id": ids[0], **({"probe": {"before_code": CODE, "after_code": CODE}} if probe else {})}
    plan["stages"] = [{"title": interview_modules.TITLES[s["id"]], "minutes": 5, "host": "技术面试官", "opening": "假设依据没出现在回答里，你先查哪一步？", **s}
                      for s in (first, *({"id": key, "project_id": None} for key in stages))]
    return (plan, pace), ids


# 1. “换到那个项目，问简单点”要当场听懂


def test_my_own_side_of_things_is_not_about_their_company():
    assert "ask_employer" not in turn_rules.exchanges(ENOUGH) and guide.read(ENOUGH).pace == "easier"
    for theirs in ("请问这边实习多久能转正？", "想问一下这边用什么技术栈？", "你们这边几个人？", "这边主要做什么业务？"):
        assert "ask_employer" in turn_rules.exchanges(theirs), theirs


@pytest.mark.parametrize(("said", "pace"), [
    ("能不能问得浅一点？", "easier"), ("后面问简单点吧。", "easier"), ("接下来问得难一点。", "harder"), ("我讲完了，往后可以问得深一些。", "harder")])
def test_the_pace_can_be_about_what_comes_next(said, pace):
    assert guide.read(said).pace == pace


async def test_naming_another_project_during_the_code_moves_on_to_it(monkeypatch):
    ctx, (_, contract) = two_projects(monkeypatch, "knowledge", "questions")
    out, sent = await say(ctx, ENOUGH, question="反过来以后哪种输入会不一样？")
    assert not sent and out["control"] and out["move_to"] == "knowledge" and out["next_action"] == "advance"
    said = out["followup_question"]
    assert said.startswith("好，代码先看到这里。后面问得浅一点。咱们聊「合同问答助手」。") and said.endswith("当时是怎么做的？") and "接下来" not in said
    assert out["decision"]["pace"] == "easier" and out["decision"]["project_switch"] == {"project_id": contract, "stage_id": "knowledge"}
    # 进了下一环节，面试官问的、听的都是那个项目，节奏也跟着放慢。
    turn = {**out, "turn_id": "t1", "session_id": "s", "stage_id": "project"}
    plan = ctx[0]
    catalog = interview_catalog.catalog_for(plan, [turn], "s")
    assert interview_catalog.target_for(catalog, plan["stages"][1]).project_id == contract
    assert interview_catalog.target_for(catalog, plan["stages"][0]).project_id != contract
    assert tempo.state([turn], "s").gear == tempo.SLOW


async def test_before_the_hiring_manager_the_code_is_just_put_away(monkeypatch):
    ctx, (_, contract) = two_projects(monkeypatch, "match", "questions")
    out, _ = await say(ctx, ENOUGH, question="反过来以后哪种输入会不一样？")
    assert out["move_to"] == "match" and "合同" not in out["followup_question"] and out["decision"]["project_switch"] == {"project_id": contract}


@pytest.mark.parametrize("said", [
    "我跟同事聊过检索，最后还是按条款编号切的。", "你能先说说每个参数是干嘛的吗？", "当时谈到合同检索，我们就定了次数上限。",
    "抖动是随机加的一段等待，我用替身时钟测过。"])
def test_recounting_is_not_asking_for_another_project(monkeypatch, said):
    (plan, _), _ = two_projects(monkeypatch, "knowledge")
    catalog = interview_catalog.catalog_for(plan, (), "s")
    assert turn_rules.requested_project(catalog, catalog.projects[0], said) is None


@pytest.mark.parametrize("said", ["先聊聊合同问答吧。", "我还有个合同问答的项目，能不能聊聊那个？", "换到检索那个项目吧。", "这块说完了，说说合同助手。"])
def test_naming_it_in_other_words(monkeypatch, said):
    (plan, _), _ = two_projects(monkeypatch, "knowledge")
    catalog = interview_catalog.catalog_for(plan, (), "s")
    assert turn_rules.requested_project(catalog, catalog.projects[0], said).name == "合同问答助手"


# 2. 问一个词什么意思，不是在问公司


@pytest.mark.parametrize("said", ["这个“抖动”你们一般说的是什么意思？", "你们说的幂等是什么意思？", "想问一下你们说的退避指什么？"])
def test_asking_what_a_word_means_is_not_about_the_company(said):
    assert guide.read(said).asks == "term" and "ask_employer" not in turn_rules.exchanges(said) and not turn_rules.asks_back(said)


def test_words_used_only_there_still_go_to_the_company():
    assert guide.read("你们公司的中台是什么意思？").asks == "employer"


# 3. 念的是给过他的代码，忘了报出处，不当成编的


async def test_a_line_quoting_the_code_he_was_given_is_not_thrown_away(monkeypatch):
    code = {"id": "code_more", "path": "retry 仓库里的其他实现", "source_type": "code", "excerpt": CODE}
    line = "代码里写的是“tries=-1”，你刚才说默认重试三次，中间是怎么处理的？"
    assert turn_rules.unfounded(line, ANSWER) and turn_rules.cite_code(line, [code], ["reply"], ANSWER) == ["reply", "code_more"]
    made_up = "代码里写的是“tries=3”，你怎么看？"
    assert turn_rules.cite_code(made_up, [code], ["reply"], ANSWER) == ["reply"]
    # 他亲口说过的，不用再去代码里找出处。
    assert turn_rules.cite_code("“tries=-1”是你定的吗？", [code], ["reply"], ANSWER + "tries=-1") == ["reply"]


async def test_what_was_held_back_is_kept_for_checking(monkeypatch):
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": "你用的“布隆过滤器”会不会误判？"}, {"line": "你用的“布隆过滤器”多大？"})
    assert len(sent) == 2 and [h["reason"] for h in out["decision"]["held_back"]] == ["invented_quote", "invented_quote"]
    assert "布隆" in out["decision"]["held_back"][0]["line"] and "布隆" not in out["followup_question"]
    fine, _ = await say(setup(monkeypatch), ANSWER)
    assert "held_back" not in fine["decision"]


# 4. 听完自我介绍，兜底的问法要点明聊哪个项目


async def test_the_fallback_after_an_introduction_names_the_project(monkeypatch):
    (plan, pace), _ = two_projects(monkeypatch, "knowledge")
    plan["stages"][0] = {**plan["stages"][1], "id": "intro", "title": "自我介绍", "opening": "先请你做个自我介绍。", "project_id": plan["stages"][0]["project_id"]}
    said = "我做过合同问答助手，检索用条款编号加向量，回答都带条款引用。另外写过一个重试库。"
    out, _ = await say((plan, pace), said, {"line": "你说的“分布式锁”怎么做的？"}, {"line": "“分布式锁”用了多久？"}, question="先请你做个自我介绍。")
    assert out["followup_question"].endswith("先聊你说的「合同问答助手」。里面哪个地方是你自己定的，当时怎么想的？")


# 5. 几个项目怎么分到各环节


@pytest.mark.parametrize(("projects", "reading", "resume", "design"), [
    ([RETRY, CONTRACT], 0, 1, 1),  # 源码推演读重试库，最对口的合同问答多聊
    ([RETRY, CONTRACT], None, 1, 0),  # 没有源码推演，两个都聊到
    ([CONTRACT, RETRY], 0, 1, 0),  # 最对口的正好在读，项目经历让给另一个
    ([RETRY], 0, 0, 0),
    ([{**RETRY, "contribution": ""}, CONTRACT], None, 1, 1),  # 没写分工的不排
    ([CONTRACT, {"name": "社团招新", "contribution": "我负责摆摊和发传单。"}], None, 0, 0)])
def test_projects_are_shared_out_by_fit(projects, reading, resume, design):
    profile = {"role": "大模型应用开发工程师", "jd": "负责检索和问答，熟悉向量检索与召回评测。"}
    assert interview_objectives.spread(projects, profile, reading) == {"resume": resume, "design": design}


def test_without_a_posting_the_order_he_wrote_stays():
    assert interview_objectives.spread([RETRY, CONTRACT], {"role": "", "jd": ""}) == {"resume": 0, "design": 1}
    assert interview_objectives.spread([], {"role": "后端", "jd": ""}) == {}


def test_the_openings_name_the_project_of_that_part():
    request = SimpleNamespace(live=SimpleNamespace(kind="full", focus="balanced", round=None, practice="oral"),
                              profile=SimpleNamespace(role="后端", language="zh"))
    choices = [{"id": key} for key in ("intro", "resume", "design", "match")]
    out = {s["id"]: s for s in interview_modules.live_catalog(request, {"dossier": {"projects": [RETRY, CONTRACT]}}, choices, {"resume": 1, "design": 0})}
    assert "合同问答助手" in out["resume"]["opening"] and out["resume"]["project_name"] == "合同问答助手"
    assert out["design"]["opening"] == "说到重试库retry，当时哪一条限制最影响你的方案？" and "project_name" not in out["match"]


# 6. 案卷里只写题目，不带面试官的接话


def test_case_titles_leave_out_what_he_said_first():
    asked = "嗯，按条款切我记下了。那条款跨页的时候怎么切？"
    turn = {"turn_id": "t1", "session_id": "s", "stage_title": "项目经历", "question": asked, "answer": ANSWER, "decision": {"intent": "ask", "reply": "嗯，按条款切我记下了。"}}
    items = list(casefile._live_items({"session_id": "s"}, [turn], {}))
    assert items[0].title == "那条款跨页的时候怎么切？" and re.search("单号", items[0].text)


def test_a_line_made_for_leaving_the_code_reads_like_a_plain_question():
    assert bare_question("好，代码先看到这里。后面问得浅一点。咱们聊「合同问答助手」。这件事当时是怎么做的？") == "咱们聊「合同问答助手」。这件事当时是怎么做的？"
