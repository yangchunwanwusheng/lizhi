"""照着从头面完的一整场写的回归：不随口说他错、公司的事照着招聘信息答、答应的问法当场照做、没评完不下结论。模型是替身。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import approach, approach_study, guide, interview_catalog, interview_probes, live_check, tempo
from proofpilot.domain import interview_dialogue as dialogue
from proofpilot.domain import live_dialogue as live
from proofpilot.domain.reporting import interview_notes as notes
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

SAID = "更新时带上版本号就行，影响行数是0就重试。这样说对吗？"
JD = """某科技公司 智能体开发工程师（校招）
岗位职责：
1. 开发合同审阅、问答类智能体，负责检索、工具调用和多步任务编排；
2. 搭建评测集和回归流程。
任职要求：熟悉Python。"""


# ---------------------------------------------------------------- 他问说得对不对


async def test_pending_check_does_not_prejudge_another_function(monkeypatch):
    plan, pace = setup(monkeypatch, stage="project")
    plan["material"]["scan_id"] = "s1"
    plan["stages"][0]["probe"] = {"probe_id": "p1", "symbol": "dispatch_order_job", "path": "jobs.py", "before_code": "", "after_code": ""}
    answer = "fetch_order第一次遇到ConnectionError也会继续试到第三次才抛错，对吗？"
    about = {"scan_id": "s1", "entry": "fetch_order", "path": "orders.py"}
    pace["probes"] = {"runs": {"known": None, "about": about, "answer": answer, "question": ASKED}}
    out, _ = await say((plan, pace), answer, {"action": "ask", "line": "代码里没定义重试逻辑，这三次是你在哪看到的？", "basis_quote": "继续试到第三次"})
    assert out["decision"]["explain"]["about"] == about
    assert "真跑一遍再告诉你" in out["followup_question"] and "没定义重试逻辑" not in out["followup_question"]
    assert out["decision"]["wording_reason"] == "pending_check"


@pytest.mark.parametrize(("reply", "second", "kept"), [
    ("不对，影响行数是0也可能是数据没变。", "wrong", True), ("不对，影响行数是0也可能是数据没变。", "right", False),
    ("不对，影响行数是0也可能是数据没变。", "unclear", False), ("不对，影响行数是0也可能是数据没变。", None, False),
    ("对，靠版本号能挡住覆盖。", "right", True), ("对，靠版本号能挡住覆盖。", None, True), ("对，靠版本号能挡住覆盖。", "wrong", False)])
async def test_he_is_told_wrong_only_when_a_second_look_agrees(monkeypatch, reply, second, kept):
    """说对的人被凭印象说成错，是整场里最伤人的一次。两次独立的判断对不上，就直说拿不准。"""
    asked = {}

    async def judge(rules, facts, answer, *, short=False):
        asked.update(rules=rules, facts=facts, answer=answer, short=short)
        return second and {"verdict": second, "quote": "影响行数是0就重试"}

    monkeypatch.setattr(interview_probes, "judge", judge)
    out, _ = await say(setup(monkeypatch), SAID, {"reply": reply, "line": "数据没变的那一单，你怎么认出来？", "basis_quote": "影响行数是0就重试"})
    said, found = out["followup_question"], out["decision"]["explain"]
    assert asked["rules"] == guide.SECOND_LOOK and asked["short"] and ASKED in asked["facts"] and asked["answer"] == SAID and out["answer"] == SAID
    assert said.startswith(reply if kept else guide.UNSURE["check"][False]) and found["kind"] == "check"
    if not kept:
        assert found["source"] == "none" and reply not in said
    if not kept and guide.denies(reply):
        assert "数据没变的那一单" not in said and out["decision"]["wording_reason"] == "verdict_withdrawn", "照着那个判断想出来的追问也不能留"


async def test_the_second_look_is_also_taken_when_he_only_asks(monkeypatch):
    async def judge(rules, facts, answer, *, short=False):
        assert answer == ANSWER, "说的是他上一次的回答"
        return {"verdict": "unclear", "quote": ""}

    monkeypatch.setattr(interview_probes, "judge", judge)
    before = {"turn_id": "t1", "session_id": "s", "stage_id": "resume", "question": ASKED, "question_id": "opening:resume", "answer": ANSWER,
              "followup_question": ASKED, "next_action": "clarify", "decision": {"intent": "ask"}}
    out, _ = await say(setup(monkeypatch), "我这样理解对吗？", {"heard": "只在提问", "reply": "不对，你说反了。", "line": ""}, turns=[before])
    assert out["control"] and out["decision"]["explain"] == {"kind": "check", "source": "none"} and "说反" not in out["followup_question"]


NAGS = "多调一次和结果覆盖都是会发生的后果，但这没说明怎么防止。你漏掉了拦截重复请求的关键一步。"


@pytest.mark.parametrize(("reply", "second", "said", "source"), [
    (NAGS, "right", "多调一次和结果覆盖都是会发生的后果。", "general"), (NAGS, None, "多调一次和结果覆盖都是会发生的后果。", "general"),
    (NAGS, "short", NAGS, "general"),
    ("主干答到了，还差一处。", "right", "主干答到了。", "general"),
    ("防覆盖这半句站得住，前提是重试有次数上限。", "right", "防覆盖这一点站得住，前提是重试有次数上限。", "general"),
    ("防覆盖这半句站得住，前提是重试有次数上限。", None, "防覆盖这半句站得住，前提是重试有次数上限。", "general"),
    ("只说对了一半，还缺关键条件。细节复盘里会讲。", "right", guide.STANDS[False], "general"),
    ("只说对了一半，还缺关键条件。细节复盘里会讲。", "unclear", guide.UNSURE["check"][False], "none"),
    ("只说对了一半，还缺关键条件。细节复盘里会讲。", None, guide.UNSURE["check"][False], "none"),
    ("先查后扣在单线程下成立。但并发时两个请求会同时查到未支付。", "right", "先查后扣在单线程下成立。但并发时两个请求会同时查到未支付。", "general")])
async def test_what_was_never_asked_is_not_called_missing(monkeypatch, reply, second, said, source):
    """题目问会出什么事，他答全了，就不能说他漏了怎么防止。说他没讲全，也要另一次独立的判断这么看。"""
    async def judge(rules, facts, answer, *, short=False):
        return second and {"verdict": second, "quote": "影响行数是0就重试"}

    monkeypatch.setattr(interview_probes, "judge", judge)
    out, _ = await say(setup(monkeypatch), SAID, {"reply": reply, "line": "数据没变的那一单，你怎么认出来？", "basis_quote": "影响行数是0就重试"})
    assert out["decision"]["reply"] == said and out["decision"]["explain"]["source"] == source


@pytest.mark.parametrize(("line", "wrong"), [
    ("不对，它会返回空。", True), ("这半句不太准确。", True), ("不完全对，还差一个条件。", True), ("正好相反，先抛的是外层。", True), ("你说反了。", True), ("和代码里的行为还有一处出入。", True),
    ("对，就是这样。", False), ("这半句站得住，前提是有次数上限。", False), ("大方向没问题，漏了一种情况。", False)])
def test_what_counts_as_telling_him_he_is_wrong(line, wrong):
    assert guide.denies(line) is wrong


# ---------------------------------------------------------------- 先摆个情形再问


@pytest.mark.parametrize("said", ["以后问我的时候能不能先给个具体场景再问？", "你先摆个情形再问吧。", "希望你先说个实际的例子再提问。", "能不能问得具体一点？", "别问这么抽象。"])
def test_he_wants_a_scene_first(said):
    assert guide.read(said).style == "scene"


@pytest.mark.parametrize("said", ["我们先拿一个真实案例来问业务同学。", "我会先给具体场景再问用户能不能接受。", "同事会先讲个例子再问客户。", "这个例子里先查缓存再问数据库。"])
def test_how_he_asks_other_people_is_not_a_request(said):
    assert guide.read(said).style == ""


async def test_a_scene_is_given_at_once_and_it_is_still_the_same_question(monkeypatch):
    line = "用户付款时页面转了五秒，他又点了一次。你怎么保证只扣一次？"
    out, sent = await say(setup(monkeypatch), "以后问我的时候能不能先给个具体场景再问？", {"heard": "只在提问", "line": line, "reply": ""})
    assert len(sent) == 1 and "情形" in sent[0]["instruction"]
    assert out["followup_question"] == guide.STYLED["scene"][False] + line and out["control_label"] == "换个问法"
    assert out["decision"]["intent"] == "style" and out["decision"]["style"] == "scene"
    turn = {**out, "turn_id": "t1", "session_id": "s", "stage_id": "resume", "question": ASKED, "question_id": "opening:resume", "next_question_id": "t1"}
    assert guide.standing([turn], "s", "resume").origin["text"] == ASKED, "换成情形来问，问的还是原来那件事"
    # 后面的每一问都照这样来，直到他改口。
    later, sent = await say(setup(monkeypatch), ANSWER, turns=[turn], question=line)
    assert "情形" in sent[0]["instruction"] and not later.get("control")


async def test_his_wish_is_heard_even_when_this_part_is_over(monkeypatch):
    """他刚说完想让你怎么问，这一轮正好换环节，也要应一声。"""
    rows = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}问？", "question_id": f"q{n}", "answer": ANSWER, "followup_question": f"第{n + 1}问？",
             "next_action": "clarify", "decision": {"intent": "ask", "wording": "generated", "clarity": "clear"}} for n in range(7)]
    said = "查不到就往下走，没有别的要补充了。以后问我的时候，能不能先给个具体场景再问？"
    out, _ = await say(setup(monkeypatch, "match", spent=290), said, {"action": "next", "line": "好，换个话题。"}, turns=[{**r, "stage_id": "match"} for r in rows], question="第7问？")
    assert out["decision"]["style"] == "scene" and out["decision"]["reply"] == guide.STYLED["scene"][False]
    assert guide.STYLED["scene"][False] in (out.get("lead_in") or "") + out["followup_question"]


# ---------------------------------------------------------------- 公司和岗位的事


def test_duties_are_read_from_where_the_posting_lists_them():
    assert dialogue.duties(JD).startswith("开发合同审阅、问答类智能体") and "校招" not in dialogue.duties(JD) and "某科技公司" not in dialogue.duties(JD)


@pytest.mark.parametrize(("asked", "work"), [
    ("这个岗位进去是做合同审阅还是做平台？", True), ("进来以后主要做什么？", True), ("你们团队现在有多大？", False), ("接口是做成同步还是异步？", False)])
def test_asking_what_the_job_is(asked, work):
    assert dialogue.asks_work(asked) is work


@pytest.mark.parametrize("reply", ["岗位说明里写的是开发合同审阅、问答类智能体。团队有多大没写，这个我不知道。", ""])
async def test_both_questions_about_the_company_are_answered(monkeypatch, reply):
    """招聘信息里写着做什么，却被说成“材料里没写”。说一句“没写”不是在打包票。"""
    plan, pace = setup(monkeypatch)
    plan["profile"]["jd"] = JD
    asked = "你们团队现在有多大？这个岗位进去是做合同审阅还是做平台？"
    out, sent = await say((plan, pace), asked, {"heard": "只在提问", "reply": reply, "line": ""})
    assert "多大" in sent[0]["instruction"] and "合同审阅还是做平台" in sent[0]["instruction"]
    assert out["decision"]["explain"] == {"kind": "employer", "source": "material"} and "开发合同审阅、问答类智能体" in out["followup_question"]
    assert "校招" not in out["followup_question"] and "没写" in out["followup_question"], "一起问的团队多大，也要说一声没写"


async def test_a_comment_after_the_duties_is_left_off(monkeypatch):
    plan, pace = setup(monkeypatch)
    plan["profile"]["jd"] = JD
    out, _ = await say((plan, pace), "这个岗位进去是做合同审阅还是做平台？", {
        "heard": "只在提问", "reply": "岗位说明里写的是开发合同审阅、问答类智能体，负责检索、工具调用和多步任务编排，更偏业务落地。平台那边机会也很多。", "line": ""})
    assert out["followup_question"].startswith("岗位说明里写的是开发合同审阅、问答类智能体，负责检索、工具调用和多步任务编排。刚才那题") and "机会" not in out["followup_question"]


@pytest.mark.parametrize("reply", ["岗位说明里写了开发合同审阅，转正名额很多，你放心。", "转正问题不大，岗位说明里写了检索和工具调用。", "肯定能转正。"])
async def test_a_promise_is_never_read_out(monkeypatch, reply):
    plan, pace = setup(monkeypatch)
    plan["profile"]["jd"] = JD
    out, _ = await say((plan, pace), "你们这边实习能转正吗？", {"heard": "只在提问", "reply": reply, "line": ""})
    assert not any(w in out["followup_question"] for w in ("放心", "问题不大", "肯定")) and out["decision"]["explain"]["source"] == "none"


async def test_only_the_sentence_without_a_source_is_dropped(monkeypatch):
    plan, pace = setup(monkeypatch)
    plan["profile"]["jd"] = "每位实习生配一名导师，每周到岗四天。"
    reply = "岗位说明只写了每周到岗四天和配一名导师，没提几点下班。这属于团队内部的节奏，一般不会太晚。这个细节见面时可以直接问导师。"
    out, _ = await say((plan, pace), "你们组一般几点下班？", {"heard": "只在提问", "reply": reply, "line": ""})
    assert out["followup_question"].startswith("岗位说明只写了每周到岗四天和配一名导师，没提几点下班。这个细节见面时可以直接问导师。") and "太晚" not in out["followup_question"]


# ---------------------------------------------------------------- 快慢和换题


def test_the_pace_is_not_mentioned_while_he_is_the_one_asking():
    turns = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "project", "answer": ANSWER, "decision": {"intent": "ask", "clarity": "clear"}} for n in range(4)]
    changed = [tempo.state(turns[:n], "s") for n in range(1, 5)]
    assert any(t.changed for t in changed)
    last = next(n for n, t in enumerate(changed, 1) if t.changed)
    asking = {"turn_id": "q", "session_id": "s", "stage_id": "questions", "control_text": "团队多大？", "control": True, "decision": {"intent": "ask_employer"}}
    now = tempo.state([*turns[:last], asking], "s")
    assert now.gear == changed[last - 1].gear and not now.changed


@pytest.mark.parametrize(("pace", "moves"), [("easier", True), ("", False)])
async def test_when_he_asked_for_easier_the_same_point_is_not_pressed_three_times(monkeypatch, pace, moves):
    """说了要简单一点，还在同一处接着追，等于没听见。"""
    rows = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}问？", "question_id": f"q{n}", "answer": ANSWER, "followup_question": f"第{n + 1}问？",
             "next_action": "clarify", "decision": {"intent": "ask", "wording": "generated", "clarity": "half" if n else "clear", **({"pace": pace} if pace and not n else {})}} for n in range(2)]
    out, sent = await say(setup(monkeypatch), ANSWER, turns=rows, question="第2问？")
    assert ("observe" not in sent[0]["actions"]) is moves and out["followup_question"]


def test_an_everyday_word_does_not_belong_to_a_project(monkeypatch):
    """简介里写过“只用标准库”，问一句“按什么标准分级”就被当成在说那个项目。"""
    plan, _ = setup(monkeypatch)
    plan["material"]["dossier"]["projects"] = [
        {"name": "合同问答助手", "contribution": "我负责按条款切分和向量检索。", "stack": "FastAPI", "result": "", "quote": ""},
        {"name": "重试库", "contribution": "只用标准库实现指数退避。", "stack": "Python", "result": "", "quote": ""}]
    catalog = interview_catalog.catalog_for(plan, (), "s")
    foreign = live._foreign_words(catalog, catalog.projects[0])
    assert "标准" not in foreign and any("退避" in w for w in foreign)


# ---------------------------------------------------------------- 当场核对说到一半换了项目


@pytest.mark.parametrize(("kind", "asked_for", "now", "left"), [
    ("holds", False, "B", True), ("fails", False, "B", False), ("fails", True, "B", True), ("holds", False, "A", False), ("holds", False, "", False)])
def test_what_is_left_behind_goes_to_the_review(kind, asked_for, now, left):
    turns = [{"turn_id": "t1", "decision": {"project_id": "A"}}, {"turn_id": "t2", "decision": {"project_id": "B", **({"project_switch": {"project_id": "B"}} if asked_for else {})}}]
    assert interview_probes._left_behind({"kind": kind, "turn_id": "t1"}, turns, {"decision": {"project_id": now}}) is left


@pytest.mark.parametrize(("scene", "spoken"), [
    ("被装饰的函数每次都超时的时", "被装饰的函数每次都超时的时候"), ("每次都超时的时侯", "每次都超时的时候"), ("每次都超时的", "每次都超时的时候"), ("每次都超时", "每次都超时的时候"), ("金额是0时", "金额是0时"), ("金额是0的时候", "金额是0的时候"),
    ("默认情况下", "默认情况下"), ("请求超时", "请求超时的时候"), ("", "")])
def test_the_moment_reads_like_speech(scene, spoken):
    assert live_check._moment(scene) == spoken


def _ran(kind, *, fits=3, fair="edge", told=""):
    """一句核对和它在对质里的结论。"""
    proof = [{"conditions": ["`tries`是`1`", "`f`每次都抛出`TimeoutError`"], "text": "调用`f`，然后返回`None`"}]
    row = SimpleNamespace(id="c1", entry="retry", altered=True, quote="第一次失败就直接抛了", turn_id="t1", claim="第一次失败就直接抛出异常", scene="只允许试一次的时候",
                          outcome="没有抛出异常，直接返回了None", fair=fair, told_turn=told)
    part = {"id": "s1", "text": row.claim, "kind": kind, "fits": fits, "proof": proof, "records": []}
    return row, SimpleNamespace(id="d1", board_id="b1", state="done", log={"results": {"s1": part}})


def test_mostly_right_with_one_exception_is_an_answer_when_he_asked():
    """他问过对不对，跑出来多数情形和他说的一样、只有一种不一样，就这么告诉他，不说成没跑出结论。没问过的不提。"""
    row, said = _ran("ask")
    found = live_check._reply_to("t1", [(row, said)], False)
    assert found["kind"] == "partial" and live_check.line_for(found) == (
        "你刚才问“第一次失败就直接抛出异常”对不对。我把改过的那一版真跑了一下，大体是这样，不过有一种情形不一样：只允许试一次的时候，没有抛出异常，直接返回了None。你看看是哪一步让它这样的？")
    assert live_check.brief(row, said) is None, "没问过的，拿不准的不去说他"
    assert live_check.brief(*_ran("ask", told="t2"))["kind"] == "partial", "说过的，复盘里也要看得到"
    for unsure in (_ran("ask", fits=0), _ran("ask", fair="unsure"), _ran("unclear")):
        assert live_check._reply_to("t1", [unsure], False)["kind"] == "unsure"
    assert live_check._reply_to("t1", [_ran("ask", fair="same")], False)["kind"] == "holds"


def test_the_cut_off_of_a_trial_run_is_not_read_out():
    record = "调用f、调用logging_logger.warning、等待0秒（这样重复13轮）、调用f，然后一直循环，停不下来"
    assert live_check._endless(record) == "调用f、调用logging_logger.warning、等待0秒，就这样一直循环，停不下来"
    counted = "调用f、等待0秒（这样重复3轮），然后抛出TimeoutError"
    assert live_check._endless(counted) == counted, "停得下来的，几轮就是几轮"


# ---------------------------------------------------------------- 复盘和进化


def graded(*grades):
    return [{"turn_id": f"t{n}", "grade": g} for n, g in enumerate(grades)]


@pytest.mark.parametrize(("grades", "unread", "level", "words"), [
    (["clear"], 10, "none", "还有10问没讲评完，先不下结论"), ([], 3, "none", "还有3问没讲评完，先不下结论"),
    (["clear"] * 7 + ["partial"] * 2, 1, "ready", "还有1问没讲评完，没有算进来。"), (["clear"], 0, "short", "只有1问能评"), ([], 0, "none", "这场还没有能下判断的回答")])
def test_nothing_is_concluded_while_most_of_it_is_unread(grades, unread, level, words):
    """模型没接上、只评出一问时，不能说成“只有1问能评”。"""
    found = notes.conclusion("s", graded(*grades), [], [], unread=unread)
    assert found["level"] == level and words in found["headline"] + found["basis"]


def test_an_unread_answer_he_took_back_is_not_waited_for():
    turns = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": "怎么做的？", "answer": ANSWER, "next_action": "clarify", "decision": {"intent": "ask"},
              **({"retracted": True} if n == 2 else {})} for n in range(3)]
    data = {"session_id": "s", "version": notes.FEEDBACK_VERSION, "turns": [], "points": [], "failures": [{"turns": ["t1"], "reason": "没接上"}, {"turns": ["t2"], "reason": "没接上"}, {"turns": ["t0"], "reason": "没核对完", "check": True}]}
    assert notes.current_feedback(data, turns)["conclusion"]["headline"] == "还有1问没讲评完，先不下结论"


def test_the_two_wordings_shown_side_by_side_are_about_one_thing():
    same = {"id": "a", "turn_id": "t1", "said": "先查缓存", "before": "缓存里的单号什么时候过期？", "after": "用户隔天又点了一次，缓存里的单号还在吗？"}
    other = {"id": "b", "turn_id": "t2", "said": "先查缓存", "before": "条款跨页怎么切？", "after": "用户付款时页面卡住了，这一单重不重试？"}
    # 两句都从“岗位看重”说起，问的却是两道题。看一场完整的面试里摆出来过，看的人分不清是换了问法还是换了题。
    swapped = {"id": "c", "turn_id": "t3", "said": "先查缓存", "before": "岗位看重失败恢复，你写重试时怎么判断该继续还是放弃？", "after": "岗位很看重防止重复扣款，你当时是怎么保证用户连点两次退款只退一笔的？"}
    for mode in ("said", "blind"):
        assert approach_study._shown([other, swapped, same], {}, mode)["before"] == same["before"]
        assert "before" not in approach_study._shown([other, swapped], {}, mode)


def test_a_long_quote_is_cut_to_the_part_that_matters():
    row = SimpleNamespace(evidence=[{"quote": "版本号加一，影响行数是0就重试。另外以后你先给个具体场景再问行吗？"}, {"quote": "再提示一点", "did": True}, {"quote": "再提示一点", "did": True}, {"quote": ""}])
    assert approach.quoted(row) == ["另外以后你先给个具体场景再问行吗", "按了“再提示一点”"]
