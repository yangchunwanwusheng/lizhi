"""照着第二场试用面试的记录写的回归。模型是替身，看听没听懂、放行了什么、留下什么记录。"""

import pytest

from proofpilot.domain import guide, interview_probes
from proofpilot.domain import interview_dialogue as dialogue
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

SHOW = "这个我还没真做过，只是想过。你能先简单讲讲一般都怎么做吗？"
TAUGHT = {"reply": "常见做法是先在缓存里减，减成功再发消息去改数据库，定时把两边对一遍，防的是只减了一边。", "line": "放到你的报名里，消息丢了怎么发现？"}


# 1. 请面试官先讲讲


@pytest.mark.parametrize("said", [
    SHOW, "能不能先给我举个例子？", "麻烦示范一下。", "给我讲讲常见的做法吧。", "我先查缓存，再查库。后面这步你能说说一般怎么处理吗？", "你可以先解释一下大概思路吗？"])
def test_asking_the_interviewer_to_explain_is_heard(said):
    assert guide.read(said).help == "show"


@pytest.mark.parametrize("said", [
    "用户会问你能讲讲吗。", "我能先说说我的思路吗？", "可以先讲讲我的背景吗？", "你能解释一下这个题目吗？", "你能介绍一下你们团队吗？", "我给组里讲讲怎么用，大家就会了。"])
def test_other_kinds_of_explaining_are_not_that(said):
    assert guide.read(said).help != "show"


async def test_he_gets_the_usual_way_first_then_a_smaller_question(monkeypatch):
    out, sent = await say(setup(monkeypatch), SHOW, TAUGHT)
    assert len(sent) == 1 and sent[0]["actions"] == ["hint"] and guide.SHOW_BRIEF in sent[0]["instruction"]
    assert out["followup_question"].startswith("常见做法是") and out["followup_question"].endswith("？")
    assert out["control"] and not out["answer"] and out["decision"]["help"] == {"level": 3, "asked": True}


def rounds(count, clarity):
    return tuple({"turn_id": f"a{i}", "session_id": "s", "stage_id": "resume", "question": f"第{i}问？", "question_id": f"a{i - 1}",
                  "next_question_id": f"a{i}", "answer": ANSWER, "followup_question": f"第{i + 1}问？", "next_action": "clarify",
                  "decision": {"intent": "ask", "clarity": clarity}} for i in range(count))


async def test_asked_enough_never_talks_over_a_request(monkeypatch):
    said = "我先在缓存里把名额减掉，再去改数据库。后面你能讲讲一般怎么做吗？"
    out, sent = await say(setup(monkeypatch), said, {**TAUGHT, "clarity": "讲得具体"}, turns=rounds(4, "clear"), question="第5问？")
    assert len(sent) == 1 and sent[0]["actions"] == ["hint"] and out["followup_question"].startswith("常见做法是")
    assert out["answer"] and out["decision"]["clarity"] == "half"


# 2. 长回答里的“简单”不是在提要求


@pytest.mark.parametrize("said", [
    "最后选了数据库条件更新，简单，靠一条语句就能保证。", "方案容易，就是难维护。", "难，但是值得做。", "我用了条件更新，简单一点，靠一条语句。",
    "这套方案慢一点，但是稳。", "先写死配置，基础，后面再换。", "上手容易，改起来难。", "我们选了轮询，简单，也够用。",
    "队列那套太难，我们三个人维护不了。", "规则表很简单，新词能猜个大概。", "一条语句，容易，不用额外的服务。", "先跑通，简单点，再考虑分桶。"])
def test_describing_a_plan_does_not_change_the_pace(said):
    assert not guide.read(said).pace


@pytest.mark.parametrize(("said", "pace"), [
    ("简单一点。", "easier"), ("难一点", "harder"), ("能不能问简单点的？", "easier"), ("我先查单号再落库。来道难一点的吧。", "harder"),
    ("我刚才那段说完了，先查单号再落库。换个简单的吧。", "easier"), ("你慢一点说，我先查单号再落库。", "slower"), ("嗯，简单点。", "easier"),
    ("想要容易一点的题。", "easier"), ("我先查单号再落库。慢一点。", "slower"), ("太简单了。", "harder")])
def test_asking_for_a_change_of_pace_is_heard(said, pace):
    assert guide.read(said).pace == pace


# 3. 同一个点讲清两次就往下走


async def test_a_point_made_clear_twice_is_left(monkeypatch):
    _, clear = await say(setup(monkeypatch), ANSWER, turns=rounds(2, "clear"), question="第3问？")
    _, half = await say(setup(monkeypatch), ANSWER, turns=rounds(2, "half"), question="第3问？")
    assert "这个考点已经问够了" in clear[0]["instruction"] and "这个考点已经问够了" not in half[0]["instruction"]


# 6. 他说起别的事


@pytest.mark.parametrize("line", ["这两件事没关系，我先重述一下问题：姓名是空字符串时，你会报错吗？", "这个待会儿细聊。"])
async def test_talking_about_something_else_is_parked_and_the_same_question_returns(monkeypatch, line):
    out, sent = await say(setup(monkeypatch), "名额扣减我是用一条带条件的更新语句做的，看影响行数判断抢没抢到。", {"line": line})
    assert out["followup_question"] == "这个待会儿细聊。先说刚才的问题：" + guide.core(ASKED) and len(sent) == 1
    assert out["answer"] and "没关系" not in out["followup_question"]
    kept, _ = await say(setup(monkeypatch), ANSWER, {"line": "要是召回了不相关的单号，你怎么认出来？"})
    assert "待会儿" not in kept["followup_question"]


# 9. 解释归解释，题留在原处


async def test_an_explanation_does_not_ask_the_question_again(monkeypatch):
    out, _ = await say(setup(monkeypatch), "你说的重复扣款是指什么？", {"reply": "就是只买一次，钱扣了两回。", "line": "支付超时后怎么避免重复扣款？"})
    assert "？" not in out["followup_question"] and out["followup_question"].startswith("就是只买一次") and out["control"]


# 7. “想不出来”以后的台阶算提示


async def test_drawing_a_blank_is_heard_and_counted_as_help(monkeypatch):
    out, _ = await say(setup(monkeypatch), "嗯……我一下子想不出来具体例子。", {"reply": "没关系，先只看第二次点击。", "line": "这时候后端收到了什么？"})
    assert out["decision"]["help"] == {"level": 1, "asked": False} and out["control"]


# 8. 他提了问法上的要求


async def test_he_is_told_the_request_was_heard(monkeypatch):
    said = "会走到另一支，首字母会原样留着。另外你问的时候可以一次问完整，不用拆成小步，我跟得上。"
    out, _ = await say(setup(monkeypatch), said, {"line": "另一支里，首字母是怎么留下来的？"})
    assert out["followup_question"].startswith("好，往后我一次把问题问完整。") and out["decision"]["style"] == "whole"


# 4、5. 反问


JD = "岗位职责：\n1. 负责大模型应用的后端接口开发\n2. 参与检索与评测流程建设\n任职要求：\n1. 熟悉Python"


def employer(reply, question, topic="onboarding", jd=JD):
    result = {"next_action": "answer", "employer_topic": topic, "employer_kind": "fact", "employer_quote": "", "employer_reply": reply, "evidence_ids": ["role"]}
    dialogue._employer_answer(result, jd, False, question)
    return result


def test_first_months_are_answered_from_the_posting():
    out = employer("这点我不清楚。可以问带教的人，上一位新人先做了哪个模块。", "这个岗位进来以后，前三个月大概会做什么？")
    assert "「负责大模型应用的后端接口开发；参与检索与评测流程建设」" in out["next_step"] and "没写" in out["next_step"]
    assert out["reply_source"] == "posting" and "上一位新人先做了哪个模块" in out["next_step"]
    assert employer("", "前三个月做什么？", jd="熟悉Python，本科以上。")["reply_source"] == "unknown"


def test_how_teams_usually_decide_gets_a_real_answer():
    said = "这家具体怎么定我不清楚。常见的做法是，多数团队会先用规则跑通，错得多的那部分再换成词典。"
    assert employer(said, "规则和词典的选择，你们团队一般怎么定？", "technical_process")["next_step"] == said
    bare = "常见的做法是依据能容忍多少错误来选，先保证核心场景准确。"
    assert employer(bare, "你们团队一般怎么定？", "technical_process")["next_step"] == "这家具体怎么做，我不清楚。" + bare
    assert not dialogue.vouches("多数团队会先用规则跑通") and dialogue.vouches("我们团队会先用规则跑通")


def turn(n, answer, clarity, **extra):
    return {"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}问？", "answer": answer, "decision": {"clarity": clarity}, **extra}


GOOD = "靠数据库的行锁，后面的更新拿到锁会按最新的值重新判断，剩余大于零不成立，我就返回已抢完。"
WEAK = "预扣这一步我只想过，没想好怎么对账。"


def test_the_two_places_come_from_what_he_said():
    turns = [turn(1, GOOD, "clear"), turn(2, WEAK, "half"), turn(3, "", "", control=True), turn(4, "随便说说别的", "clear", session_id="other")]
    good, weak = guide.review_of(turns, "s")
    assert good["turn_id"] == "t1" and weak["turn_id"] == "t2"
    assert guide.about_himself("那我今天的表现怎么样？哪里最需要补？") and not guide.about_himself("团队目前哪方面最需要提升？")


@pytest.mark.parametrize(("reply", "kept"), [
    ("你说“拿到锁会按最新的值重新判断”，这一步讲到了点上。要补的是“没想好怎么对账”，可以先说多久对一次、以哪边为准。", True),
    ("整体不错，能打85分。你说“拿到锁会按最新的值重新判断”很好，“没想好怎么对账”要补。", False), ("讲得都挺清楚，继续加油就行，没有什么特别需要再补的地方了。", False)])
async def test_he_hears_one_good_thing_and_one_to_work_on(monkeypatch, reply, kept):
    monkeypatch.setattr(dialogue, "get_settings", lambda: type("S", (), {"jiuwen_configured": True})())

    async def judge(*args, **kwargs):
        return {"verdict": "short", "quote": "没想好怎么对账"}

    monkeypatch.setattr(interview_probes, "judge", judge)

    async def generate(*args, **kwargs):
        return {"action": "explain", "reply": reply, "line": "", "evidence_ids": ["h1"], "engine": "openjiuwen", "workflow_trace": [], "usage": {}}

    body = type("B", (), {"answer": "我今天表现怎么样？", "interaction_mode": "text"})()
    out = await dialogue._own_performance(generate, "m", {"session_id": "s"}, [turn(1, GOOD, "clear"), turn(2, WEAK, "half")], "还有什么想问的？", body, False)
    assert (reply in out["next_step"]) is kept and out["next_step"].endswith("完整的在复盘里。还有别的想问吗？")
    assert "分" not in out["next_step"].replace("部分", "") and dialogue._quoted(out["next_step"], GOOD) and dialogue._quoted(out["next_step"], WEAK)


@pytest.mark.parametrize("said, asks, kept", [
    ("死锁我知道是啥，但怎么避免……呃，真不知道咋说。", "", True),
    ("我知道死锁是什么，就是两个线程互相等对方手里的锁。", "", True),
    ("死锁是啥？", "term", False),
    ("我不知道死锁是什么。", "term", False),
])
def test_saying_he_knows_a_term_is_not_asking_about_it(said, asks, kept):
    """原来被当成在问术语：解释一遍死锁，他说过的话不算作答，题也换掉了。"""
    heard = guide.read(said, "什么是死锁，怎么避免？")
    assert heard.asks == asks and heard.answered is kept


async def test_too_fast_slow_down_is_one_request(monkeypatch):
    """“太快了，慢一点”是两小句说同一件事。原来没认出来，还换了一道题。"""
    out, sent = await say(setup(monkeypatch), "太快了，慢一点。", {"line": "第二次点击过来，后端先查什么？"})
    assert sent[0]["actions"] == ["slower"] and out["control"] and out["decision"]["pace"] == "slower"
    assert not guide.read("检索太快了，慢一点的是重排。").pace


async def test_the_verdict_stays_when_the_next_question_repeats_it(monkeypatch):
    """回应和问句说的是同一件事时，留下的是他问的对不对，不是换成“拿不准”。说他不对，要另一次独立的判断也这么看。"""
    async def judge(rules, facts, answer, **_):
        return {"verdict": "wrong", "quote": "先查状态再扣库存"}

    monkeypatch.setattr(interview_probes, "judge", judge)
    reply = "查状态和扣库存分开做，两个请求会同时看到没支付。这个说法不成立，要让两步一起成功。"
    out, _ = await say(setup(monkeypatch), "我先查状态再扣库存，这样说对吗？", {"clarity": "几乎没说", "reply": reply, "line": "你当时查状态和扣库存是放在一起做的吗？"})
    assert reply in out["followup_question"] and "拿不准" not in out["followup_question"]


def test_naming_hr_does_not_throw_the_answer_away():
    out = employer("岗位说明没写导师制，具体情况可以问HR。常见做法是新人配导师，但本题关注支付逻辑。", "你们实习生有导师带吗？")
    assert "常见做法是新人配导师。" in out["next_step"] and "本题" not in out["next_step"]
