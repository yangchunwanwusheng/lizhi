"""他问清了，就把话交回给他：不另起一问，不照念原题；刚带他走到一步，先让他用上。例子取自模拟候选人的对话，模型是替身。"""

import pytest

from proofpilot.domain import guide, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, hinted, late, say, setup

# ---------------------------------------------------------------- 说清想听哪种，就停下等他

LOCAL = "网关层确实能挡掉一部分重复请求，不过这块我没有深入评估过。您是想听我对比一下网关去重和业务层幂等的优缺点，还是想聊聊具体怎么选型？"
CODE = "我可能就是试着解析一下，报错了就标记成异常。具体到代码上，您是想听我用正则去匹配关键字，还是说有什么更通用的库？"
FIELD = "之前我只存了生成的结果，没存过等待处理的状态。您说的数据格式，是指在数据库里新建一张表吗？还是说在原来的表里加几个字段？"


@pytest.mark.parametrize(("said", "reply", "line", "told"), [
    (LOCAL, "我问的是具体怎么选型。", "假如结果只出来一半就断了，接口该怎么告诉调用方？", "我问的是具体怎么选型。"),
    (CODE, "两种都可以，挑你最熟的那种说。", "机器和预算都不能再加，质量和速度你先保哪个？", "两种都可以，挑你最熟的那种说。"),
    (FIELD, "我问的是在原来的表里加字段。", "你打算用哪个字段标记它还没开始算？", "我问的是在原来的表里加字段。"),
])
@pytest.mark.parametrize("before", [(), (hinted(1, ASKED),)])
async def test_once_he_knows_what_is_asked_it_is_his_turn(monkeypatch, said, reply, line, told, before):
    out, _ = await say(setup(monkeypatch), said, {"reply": reply, "line": line, "basis_quote": said[:12]}, turns=before)
    rest = out["followup_question"].removeprefix(told)
    assert out["followup_question"].startswith(told) and out["answer"] == said
    assert not rest or rest in {pair[0] for pair in (*guide.GO_ON, *guide.THAT_STEP)}
    assert "？" not in out["followup_question"] and guide.core(ASKED) not in out["followup_question"]
    assert out["decision"]["explain"]["back"] and not out["decision"].get("topic") and not out["decision"].get("new_point")


async def test_asking_again_about_the_same_question_is_answered_the_same_way(monkeypatch):
    """第二次还在问指的是哪块，照样说清、等他。问到第三次才往下走。"""
    first, _ = await say(setup(monkeypatch), LOCAL, {"reply": "我问的是具体怎么选型。", "line": "接口该怎么告诉调用方？"})
    kept = {**first, "turn_id": "t1", "session_id": "s", "question_id": "opening:resume", "next_question_id": "t1"}
    heard = {"reply": "我问的是在原来的表里加字段。", "line": "用哪个字段标记它还没开始算？", "basis_quote": "没存过等待处理的状态"}
    again, _ = await say(setup(monkeypatch), FIELD, heard, turns=[kept])
    assert again["decision"]["explain"]["back"] and "标记" not in again["followup_question"]
    third, _ = await say(setup(monkeypatch), FIELD, heard, turns=[kept, {**kept, "turn_id": "t2", "question_id": "t1", "next_question_id": "t2"}])
    assert not third["decision"]["explain"].get("back") and third["followup_question"].endswith("用哪个字段标记它还没开始算？")


async def test_the_interviewer_still_knows_which_question_he_is_answering(monkeypatch):
    """上一句只请他接着说，没有念题。面试官要知道他在答哪一问，岔开的时候也回到那一问。"""
    first, _ = await say(setup(monkeypatch), LOCAL, {"reply": "我问的是具体怎么选型。", "line": "接口该怎么告诉调用方？"})
    kept = {**first, "turn_id": "t1", "session_id": "s", "question_id": "opening:resume", "next_question_id": "t1"}
    again, _ = await say(setup(monkeypatch), FIELD, {"reply": "我问的是在原来的表里加字段。", "line": "用哪个字段？"}, turns=[kept], question=first["followup_question"])
    twice = {**again, "turn_id": "t2", "session_id": "s", "question_id": "t1", "next_question_id": "t2"}
    for turns in ([kept], [kept, twice]):
        out, sent = await say(setup(monkeypatch), ANSWER, {"line": "这和刚才的题没关系，你先说单号。"}, turns=turns, question=turns[-1]["followup_question"])
        assert f"他现在答的是这一问：“{ASKED}”" in sent[0]["instruction"] and "原题是：" not in sent[0]["instruction"]
        assert out["followup_question"].endswith(ASKED) and "接着说" not in out["followup_question"]
    _, sent = await say(setup(monkeypatch), ANSWER)
    assert "他现在答的是这一问" not in sent[0]["instruction"]


async def test_asked_to_repeat_it_he_hears_the_question_not_go_on(monkeypatch):
    kept = {**(await say(setup(monkeypatch), LOCAL, {"reply": "我问的是具体怎么选型。", "line": ""}))[0],
            "turn_id": "t1", "session_id": "s", "question_id": "opening:resume", "next_question_id": "t1"}
    out, sent = await say(setup(monkeypatch), "没听明白，能换个说法吗？", {"line": ""}, turns=[kept], question=kept["followup_question"])
    assert ASKED in sent[0]["instruction"] and out["followup_question"].endswith(ASKED)


def test_the_question_is_not_read_out_again():
    for hinted_, told in ((0, False), (0, True), (1, False), (1, True)):
        said = [guide.go_on(n, hinted_, told=told) for n in range(6)]
        assert len(set(said)) > 1 and not any("？" in line or "回到" in line for line in said)


@pytest.mark.parametrize(("reply", "kept"), [
    ("我问的是高并发和稳定性。你之前做的是个人小工具，现在面对多人同时使用，你最担心哪方面出问题。", "我问的是高并发和稳定性。"),
    ("我问的是有报错的情况。先说说你会挑哪些题来人工复核。", "我问的是有报错的情况。先说说你会挑哪些题来人工复核。"),
    ("我问的是后一种。你当时写的那份就是。", "我问的是后一种。你当时写的那份就是。"),
])
def test_the_reply_does_not_slip_in_another_question(reply, kept):
    assert guide.only_which(reply) == kept


def test_saying_plainly_what_to_start_with_is_an_answer():
    asking = "你想听的是代码怎么写吗，还是流程？"
    assert not guide.left_open("我想先听查不到单号以后你怎么处理。", asking) and guide.left_open("先把这题讲完。", asking)


# ---------------------------------------------------------------- 刚带他走到一步，先让他用上再换题


def worn(**last):
    """同一处已经追问了三次，照常该换题了。"""
    rows = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}个追问？", "question_id": f"q{n}", "answer": ANSWER,
             "followup_question": f"第{n + 1}个追问？", "next_action": "clarify", "decision": {"intent": "ask", "clarity": "half"}} for n in (1, 2, 3)]
    rows[-1]["decision"].update(last)
    return rows


HOW = "当时主要是为了快速上线，直接按用户限流，两种的拦截数量没有去比对过。如果要分析这个的话，一般是从哪些维度去看呢？"
TRY = "拿一张图试的话，就是不停地改压缩参数然后看？但是怎么判断还能看清这个标准呢，是靠人眼一直盯着看吗？这好像有点主观。而且用什么工具去调，我也不太清楚，感觉这块完全没接触过，不知道该怎么下手。"
SMALL = "我当时主要是看请求量和处理器占用。要区分是流量大还是阈值低，这块没深入做过，我不太确定该接哪类数据。要不您从简单具体的点问起，慢慢加难？"


@pytest.mark.parametrize(("said", "brief"), [(HOW, "再问他有了这一步接着怎么做"), (TRY, "提示"), (SMALL, "拆小")])
async def test_what_he_was_just_told_is_used_before_the_topic_changes(monkeypatch, said, brief):
    heard = {"reply": "先看误杀率，就是正常用户被挡下的比例。", "line": "放到你这儿，会先数哪一类用户？", "basis_quote": said[:10]}
    out, sent = await say(setup(monkeypatch), said, heard, turns=worn())
    assert not {"pivot", "next"} & set(sent[0]["actions"]) and any(brief in str(choice) for choice in sent[0]["candidates"])
    assert out["answer"] == said and not out.get("move_to") and not out["decision"].get("topic") and not out["decision"].get("new_point")


@pytest.mark.parametrize(("said", "last"), [(ANSWER, {}), (HOW, {"explain": {"kind": "usual", "source": "general"}})])
async def test_otherwise_a_worn_out_question_is_left_behind(monkeypatch, said, last):
    """他没在等人带，或者上一轮刚讲过一次做法，照常换题。"""
    _, sent = await say(setup(monkeypatch), said, {"reply": "先看误杀率。", "line": "换个方向，你怎么验收的？"}, turns=worn(**last))
    assert not {"ask", "observe"} & set(sent[0]["actions"])


@pytest.mark.parametrize(("clarity", "stays"), [("只说了大概", True), ("讲得具体", False)])
async def test_asking_how_in_the_middle_is_the_same(monkeypatch, clarity, stays):
    """问完又补了一句，词面上认不出他在等回话，由面试官听出来的。他自己已经讲清了的，不拦着换题。"""
    said = "那个脚本我确实没写过。既然参数在脚本里配置，这种乱码问题，大家通常会去改哪个参数来解决？我想听听大概的方向。"
    heard = {"asks": "做法", "waiting": "这种乱码问题，大家通常会去改哪个参数来解决？", "reply": "先看停止词和最大长度。", "line": "换个方向，你怎么验收的？", "clarity": clarity}
    out, sent = await say(setup(monkeypatch), said, heard, turns=worn())
    assert sent[0]["listen"] and out["decision"]["explain"]["kind"] == "usual" and out["followup_question"].startswith("先看停止词和最大长度。")
    assert bool(out["decision"]["explain"].get("back")) is stays and bool(out["decision"].get("new_point")) is not stays


@pytest.mark.parametrize(("clarity", "stays"), [("只说了大概", True), ("讲得具体", False)])
async def test_nor_does_a_new_topic_of_his_own_choosing_cut_in(monkeypatch, clarity, stays):
    """还没到非换不可的时候，面试官答完“一般怎么做”又自己另起一题，同样让他先用上。"""
    said = "这个我不太会查，当时对账主要是同事做的，我只看了最后的总数对不对得上。要是串了单，是不是得看当天的流水？或者有什么具体的指标能看出来吗？"
    heard = {"action": "pivot", "asks": "做法", "reply": "先数串单的有多少条。", "line": "假如对账脚本报了一批差异，你怎么分清是哪一边的问题？", "basis_quote": "这个我不太会查", "clarity": clarity}
    out, sent = await say(setup(monkeypatch), said, heard)
    assert "pivot" in sent[0]["actions"] and out["followup_question"].startswith("先数串单的有多少条。")
    assert ("哪一边的问题" in out["followup_question"]) is not stays and bool(out["decision"].get("new_point")) is not stays


@pytest.mark.parametrize(("said", "leaves"), [(ANSWER, True), (HOW, False)])
async def test_nor_does_he_change_the_part_in_the_same_breath(monkeypatch, said, leaves):
    """这一环节快到点、但还问得下一轮：刚讲了一步做法就接一句“接下来聊聊”，他没机会用上。"""
    plan, pace = setup(monkeypatch, spent=250)
    plan["stages"].insert(1, {**plan["stages"][0], "id": "match", "title": "岗位匹配", "host": "招聘经理", "opening": "为什么想来这边？", "project_id": ""})
    _, sent = await say((plan, pace), said, {"reply": "先看误杀率。", "line": "放到你这儿，会先数哪一类用户？"}, turns=worn()[:1])
    assert ("next" in sent[0]["actions"]) is leaves and {"ask", "observe"} & set(sent[0]["actions"])


# ---------------------------------------------------------------- 答假设的题，说的是打算

@pytest.mark.parametrize(("question", "said", "basis", "line", "plain"), [
    ("如果两边都查不到这个单号，你会先看哪里？", "我会先看写入的日志。我先去确认一下那一单有没有真的写进库里。", "我先去确认一下那一单有没有真的写进库里",
     "你当时是怎么确认这一单没写进库里的？", "你会怎么确认这一单没写进库里？"),
    ("你们平时怎么对账？", "对账脚本跑的时候，我会先把前一天的单号取出来，再逐条比。", "我会先把前一天的单号取出来", "你当时是怎么把前一天的单号取出来的？", "你当时是怎么把前一天的单号取出来的？"),
])
def test_what_he_would_do_is_not_asked_as_done(question, said, basis, line, plain):
    assert turn_rules.as_supposed(line, said, basis, said, question) == plain


# ---------------------------------------------------------------- 要收住了，不再留一问

@pytest.mark.parametrize(("said", "kept"), [
    ("不用讲预测。直接说碰上大促，你当时配的上限是多少，系统有没有扛住。", ""),
    ("先保响应没错。还要看机器撑不撑得住。结合你说的那次超时，讲讲怎么平衡这两点。", "先保响应没错。还要看机器撑不撑得住。"),
    ("预测不是重点。你当时配的上限是多少？", ""),
    ("先看能不能恢复。你会选哪一种？", "先看能不能恢复。"),
    ("先看错误率。说到底看的是什么时候开始报错。", "先看错误率。说到底看的是什么时候开始报错。"),
    ("不用怕说错。先看错误率。", "不用怕说错。先看错误率。"),
])
def test_nothing_is_asked_on_the_way_out(said, kept):
    assert live._nothing_asked(said) == kept


async def test_time_is_up_so_he_is_told_and_not_asked(monkeypatch):
    out, _ = await say(late(monkeypatch, 420), "能给点提示吗？", {"reply": "先查单号有没有落库。直接说你当时设的上限是多少。", "line": ""})
    assert out["move_to"] == "questions" and out["followup_question"].startswith("先查单号有没有落库。") and "上限是多少" not in out["followup_question"]
