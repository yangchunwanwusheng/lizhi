"""他在问、说不上来、想换个快慢时，面试官怎么接。模型是替身，只看发给它的要求和后端最后放行的话。"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from proofpilot.domain import approach, guide, interview_modules, interview_plan, tempo
from proofpilot.domain import live_dialogue as live

JD = "负责订单系统的稳定性。实习生会有一名导师带教，每周一次代码评审。"
PROJECTS = [
    {"name": "订单台", "contribution": "我负责订单提交和超时重试，提交前先查缓存里的单号。", "stack": "Python", "result": "", "quote": ""},
    {"name": "报表助手", "contribution": "我负责报表调度。", "stack": "ARQ", "result": "", "quote": ""},
]
ASKED = "支付超时以后，怎么保证不重复扣款？"
HOSTS = {"match": "招聘经理", "questions": "招聘经理", "resume": "技术负责人", "design": "技术负责人"}
ANSWER = "我提交前先查缓存里的单号，查到就直接返回上次的结果。"


def setup(monkeypatch, stage="resume", *, spent=60, style="formal", language="zh", online=True, knobs=(), following=True, difficulty="adaptive"):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=online))
    stages = [{"id": key, "title": interview_modules.TITLES[key], "minutes": 5, "host": HOSTS.get(key, "技术面试官"),
               "opening": ASKED if key == stage else "你有什么想问我的？", "project_id": ""}
              for key in (stage, *(("questions",) if following else ()))]
    plan = {"session_id": "s", "stages": stages, "live": {"kind": "full"}, "interaction_policy": "host-v2",
            "profile": {"role": "后端开发", "company": "", "jd": JD, "goal": "", "language": language, "style": style, "difficulty": difficulty},
            "material": {"claim": "", "dossier": {"projects": PROJECTS, "jd": JD, "company": "", "skills": [], "education": ""}}}
    if stage in {"resume", "design"}:
        stages[0]["project_id"] = live.interview_catalog.catalog_for(plan, (), "s").projects[0].project_id
    known = approach.Approaches(tuple({"knob": k, "value": v, "say": "", "line": ""} for k, v in dict(knobs).items()))
    return plan, dict(index=0, elapsed=min(spent, 290), budget_seconds=300, spent_seconds=spent, approach=known)


async def say(ctx, said, *replies, turns=(), question=ASKED, **body):
    plan, pace = ctx
    sent, queue = [], list(replies)

    async def generate(purpose, mission, instruction, evidence, **kwargs):
        sent.append({**kwargs, "instruction": instruction, "evidence": evidence, "actions": [c["action"] for c in kwargs["candidates"]]})
        reply = queue.pop(0) if queue else {}
        if isinstance(reply, Exception):
            raise reply
        action = next((a for a in (reply.get("action"), "observe", "ask", "pivot") if a in sent[-1]["actions"]), sent[-1]["actions"][0])
        return {"line": "第二次提交时，缓存里还查得到单号吗？", "basis_quote": "先查缓存", "evidence_ids": ["reply"], "engine": "test",
                "usage": {"model_calls": 1, "complete": True}, **reply, "action": action}

    packet = SimpleNamespace(answer=said, oral_only=False, correction_of=None, interaction_mode="text", **body)
    out = await live.respond("m", plan, plan["stages"][0], list(turns), question, packet, pace, turns[-1] if turns else None, generate)
    return out, sent


def hinted(level, line="先看第二次点击那一下，后端收到了什么？", **extra):
    return {"turn_id": f"h{level}", "session_id": "s", "stage_id": "resume", "question": ASKED, "question_id": "opening:resume",
            "followup_question": line, "answer": "", "control": True, "control_text": "不会", "next_action": "clarify",
            "decision": {"intent": "hint", "help": {"level": level, "asked": False}}, **extra}


# ---------------------------------------------------------------- 听清他在问什么，把话说完整

SCOPE = "这个‘外部依赖’，具体是指我去调的那个第三方接口吗？还是说，也包括内部的服务？因为……如果是第三方，网络波动大；如果是内部，处理方式好像不太一样。我想确认一下范围。"


def test_a_question_followed_by_its_reason_is_still_a_question():
    """问完又说为什么要问，还是在等回话。问完接着讲自己做过的，讲的照算。"""
    heard = guide.read(SCOPE, "外部依赖一分钟没响应，用户该看到什么？")
    assert heard.asks == "which" and "第三方接口" in heard.question and guide.awaits(SCOPE)
    told = "你说的依赖是指第三方接口吗？因为两种处理不太一样。我当时对接的是支付那边，超时三秒就返回处理中，后台再去查结果。"
    assert guide.read(told, ASKED).answered and not guide.awaits(told)


@pytest.mark.parametrize(("said", "kind"), [
    ("我先想好历史记录存哪儿，是加个表还是另外弄个文件。这个一般是从哪下手比较好呀？", "usual"),
    ("我先想好历史记录存哪儿，是加个表还是另外弄个文件。这种题一般从哪儿入手比较好？", "method"),
])
def test_where_to_start_the_work_is_not_how_to_answer(said, kind):
    assert guide.read(said, ASKED).asks == kind


def test_a_quote_is_never_split_at_its_own_question_mark():
    assert guide.sentences("前端每隔几秒问一次‘好了没？’。没好就再等。") == ["前端每隔几秒问一次‘好了没？’。", "没好就再等。"]
    assert guide.sentences("他问“行吗？”我说行。") == ["他问“行吗？”", "我说行。"]
    assert guide.sentences("先查单号。查到就返回！然后呢？") == ["先查单号。", "查到就返回！", "然后呢？"]


async def test_asking_which_side_to_talk_about_does_not_change_the_project(monkeypatch):
    said = "这种题，您是想听我讲讲报表助手里调度是怎么实现的呢？还是说，更想聊聊报表在什么场景下重试？您希望我从哪个角度切入？"
    out, sent = await say(setup(monkeypatch), said, {"reply": "我问的是调度怎么实现。", "line": ""})
    assert sent and sent[0]["actions"] == ["explain"] and "project_switch" not in out["decision"]


async def test_asking_for_a_lighter_tone_still_gets_a_next_question(monkeypatch):
    said = ANSWER + "不过，咱们能不能聊得轻松一点？"
    out, sent = await say(setup(monkeypatch), said, {"reply": "行，那咱就随意点。", "line": "缓存清空以后，这笔单还认得出来吗？"})
    assert "explain" not in out["decision"] and out["followup_question"].endswith("缓存清空以后，这笔单还认得出来吗？")


async def test_after_a_hint_he_goes_on_with_that_step(monkeypatch):
    """带他走到一小步，他又问了个词。答完点明是那一步，请他接着说，不把题再念一遍。"""
    step = "拿到这个完成标记后，你第一步做什么？"
    before = (hinted(1, step),)
    out, _ = await say(setup(monkeypatch), "完成标记是指返回的JSON里有个字段吗？还是藏在请求头里？", {"reply": "对，就是JSON里的字段。", "line": ""}, turns=before, question=step)
    assert out["followup_question"] == "对，就是JSON里的字段。" + guide.THAT_STEP[1][0]
    assert guide.go_on(0, 0) == guide.GO_ON[0][0]
    # 他问的就是这一步怎么做，已经告诉他了，不把同一步再问一遍。
    assert guide.go_on(0, 1, told=True) == guide.YOUR_WORDS[0][0] and guide.go_on(0, 0, told=True) == guide.GO_ON[0][0]


LOST = "这个我确实不太清楚。之前那个看板是本地直接跑的，数据也是处理好的文件，没怎么调过外部服务，所以没什么实际经验，不太好回答。"


@pytest.mark.parametrize("said", [LOST, "哦，就是单号得一模一样。那确认完这个之后，如果单号确实没变，那接下来……那个，我是不是该看看……嗯……"])
async def test_out_of_time_and_lost_he_is_told_the_key_step(monkeypatch, said):
    """到点了，他说的是答不上来。应一句“这块我清楚了”就走，等于没听。"""
    out, sent = await say(late(monkeypatch, 420), said, {"action": "next", "reply": "把外部接口换成假的，固定返回一份数据，只测自己这段。", "line": "你有什么想问我的？"})
    assert guide.closing_brief("resume") in sent[0]["instruction"] and "我清楚了" not in out["followup_question"]
    assert "换成假的" in out["followup_question"]


# ---------------------------------------------------------------- 请你换个问法


@pytest.mark.parametrize("said", [
    "你能换个问法吗？", "能不能换种方式问？", "没听懂，能换个说法吗？", "这题我不太明白，你能换个问法吗？",
    "换个问法吧。", "可以换个方式问我吗？", "你能说简单点吗？", "能不能讲得通俗一点？", "能解释一下这道题吗？", "我没太懂你的意思，能换个说法吗？",
])
async def test_asked_to_put_it_another_way_the_same_question_comes_back(monkeypatch, said):
    """他要的是同一道题换个说法。换一道题，或者把答案讲出来，都不是他要的。"""
    out, sent = await say(setup(monkeypatch), said, {"reply": "先查单号就行。", "line": "第一次付款没等到结果，他又点了一次。这笔钱怎么才不会扣两遍？"})
    assert len(sent) == 1 and sent[0]["actions"] == ["reword"]
    assert out["followup_question"] == guide.REWORDED[0] + "第一次付款没等到结果，他又点了一次。这笔钱怎么才不会扣两遍？"
    assert out["control"] and out["answer"] == "" and out["decision"]["intent"] == "rephrase"
    assert not {"new_point", "topic", "help", "pace"} & set(out["decision"])


@pytest.mark.parametrize("said", ["幂等是什么意思？你换个问法。", "幂等是什么意思？你能换个问法吗？"])
async def test_a_real_question_alongside_it_is_answered_first(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said, {"reply": "同一笔请求来几次，结果都和来一次一样。", "line": ""})
    assert sent[0]["actions"] == ["explain"] and out["followup_question"].startswith("同一笔请求来几次")


async def test_asked_again_he_is_helped_instead_of_reworded_again(monkeypatch):
    """换过一次还接不上，难住他的就不是措辞了。答过一次再要换的，照样给换。"""
    first = {"turn_id": "r1", "session_id": "s", "stage_id": "resume", "question": ASKED, "question_id": "opening:resume", "followup_question": "这笔钱怎么才不会扣两遍？",
             "answer": "", "control": True, "control_text": "你能换个问法吗？", "next_action": "clarify", "decision": {"intent": "rephrase"}}
    now = {"question": first["followup_question"], "turns": (first,)}
    out, sent = await say(setup(monkeypatch), "还是不太明白，能再换个问法吗？", {"reply": "同一个单号第二次进来时，库里已经有一条付过的记录。", "line": "看到这条记录，你接着会怎么做？"}, **now)
    assert sent[0]["actions"] == ["hint"] and out["decision"]["help"]["level"]
    answered = {"turn_id": "a1", "session_id": "s", "stage_id": "resume", "question": first["followup_question"], "question_id": "r1", "answer": ANSWER,
                "followup_question": "缓存丢了怎么办？", "next_action": "clarify", "decision": {"intent": "ask", "clarity": "clear"}}
    _, sent = await say(setup(monkeypatch), "你能换个问法吗？", {"line": "缓存要是清空了，你靠什么认出这笔单？"}, question="缓存丢了怎么办？", turns=(first, answered))
    assert sent[0]["actions"] == ["reword"]


async def test_what_he_did_answer_is_kept_when_he_asks_for_other_words(monkeypatch):
    said = "我先查单号，查到就返回旧结果。后面那半没听懂，你能换个问法吗？"
    out, sent = await say(setup(monkeypatch), said, {"line": "缓存清空以后，这笔单还认得出来吗？"})
    assert "listen" not in sent[0] and not {"pivot", "tradeoff", "counterexample"} & set(sent[0]["actions"])
    assert guide.PUT_IT_PLAINLY in sent[0]["instruction"] and out["answer"] == said and not out.get("control")


async def test_with_no_model_the_question_is_read_out_again_honestly(monkeypatch):
    for replies, online in (((HTTPException(502, "没接上"),), True), ((), False)):
        out, _ = await say(setup(monkeypatch, online=online), "你能换个问法吗？", *replies)
        assert out["followup_question"] == guide.SAY_AGAIN[0] + ASKED and out["decision"]["intent"] == "rephrase"


@pytest.mark.parametrize("said", [
    "我换个说法吧，提交前先查缓存里的单号，查到就直接返回。", "用户换个问法就搜不到了，所以我加了同义词。", "说简单点，就是先查单号再落库。",
    "模型能不能换个说法回答，我们测了二十条。", "我得把提示词写得更明白一点，不然它会漏字段。",
])
def test_talking_about_other_words_is_not_asking_for_them(said):
    assert not guide.read(said, ASKED).reword and not guide.asks_reword(said)


# ---------------------------------------------------------------- 答疑


async def test_a_term_is_explained_and_the_same_question_comes_back(monkeypatch):
    out, sent = await say(setup(monkeypatch), "你说的重复扣款是指什么？", {
        "heard": "只在提问", "reply": "就是用户只买一次，钱却扣了两回。多半是超时以后又点了一下。", "line": "支付超时以后又点了一下，你怎么认出是同一单？"})
    assert len(sent) == 1 and sent[0]["actions"] == ["explain"]
    assert out["control"] and not out["answer"] and out["next_action"] == "control"
    assert out["decision"]["explain"] == {"kind": "term", "source": "general"}
    assert out["followup_question"] == "就是用户只买一次，钱却扣了两回。多半是超时以后又点了一下。" + guide.GO_ON[0][False]


async def test_answer_then_question_keeps_the_answer_and_replies_first(monkeypatch):
    out, sent = await say(setup(monkeypatch), "更新时带上版本号就行，影响行数是0就重试。这样说对吗？", {
        "reply": "防覆盖这半句站得住，前提是重试有次数上限。", "line": "重试一直失败的那一单，最后怎么处理？", "basis_quote": "影响行数是0就重试"})
    assert len(sent) == 1 and sent[0]["aside"] == "这样说对吗" and "allowed_exchanges" not in sent[0]
    assert not out.get("control") and out["answer"].startswith("更新时带上版本号")
    assert out["decision"]["explain"]["kind"] == "check"
    assert out["followup_question"].startswith("防覆盖这半句站得住") and out["followup_question"].endswith("最后怎么处理？")


@pytest.mark.parametrize(("style", "told"), [("formal", "不说差的是什么"), ("pressure", "不说差的是什么"), ("coaching", "还缺哪个条件")])
async def test_strict_interviews_do_not_reveal_what_is_missing(monkeypatch, style, told):
    _, sent = await say(setup(monkeypatch, style=style), "我这样说对吗？", {"reply": "主干答到了，还差一处。"})
    assert told in sent[0]["instruction"]


@pytest.mark.parametrize("reply", ["对，你说得很好。", "很好的问题！", "对。", ""])
async def test_agreeing_just_to_please_is_never_spoken(monkeypatch, reply):
    out, _ = await say(setup(monkeypatch), "我这样说对吗？", {"reply": reply, "line": "单号是在哪一步生成的？"})
    assert "拿不准" in out["followup_question"] and "很好" not in out["followup_question"]
    assert out["decision"]["explain"]["source"] == "none"


async def test_reply_cannot_put_words_in_his_mouth(monkeypatch):
    out, _ = await say(setup(monkeypatch), "这种题该怎么答？", {
        "reply": "你当时用Kafka做了削峰。先说情况，再说你怎么选的。", "line": "当时摆在你面前的是哪两条路？"})
    assert "Kafka" not in out["followup_question"] and "先说情况" in out["followup_question"]


@pytest.mark.parametrize(("asked", "reply", "source", "said"), [
    ("你们实习生有人带吗？", "岗位说明里写了，实习生会有一名导师带教。", "material", "导师带教"),
    ("你们团队有多少人？", "我们团队有12个人，氛围很好。", "none", ""),
])
async def test_company_questions_are_answered_from_the_posting_or_not_at_all(monkeypatch, asked, reply, source, said):
    out, sent = await say(setup(monkeypatch), asked, {"reply": reply, "line": "刚才那题，你先看哪一步？"})
    assert {e["id"] for e in sent[0]["evidence"]} == {"reply", "posting"}
    assert out["decision"]["explain"] == {"kind": "employer", "source": source} and said in out["followup_question"]
    assert "12" not in out["followup_question"]


async def test_after_the_company_question_we_return_to_the_same_topic(monkeypatch):
    drifted, _ = await say(setup(monkeypatch), "实习生有导师带吗？", {"reply": "岗位说明里写了，有一名导师带教。", "line": "当时摆在你面前的是哪两条路？"})
    assert drifted["followup_question"] == "岗位说明里写了，有一名导师带教。" + guide.GO_ON[0][False]
    near, _ = await say(setup(monkeypatch), "实习生有导师带吗？", {"reply": "岗位说明里写了，有一名导师带教。", "line": "支付超时那一下，你先查什么？"})
    assert near["followup_question"] == drifted["followup_question"]  # 说完就请他接着讲，题不再换说法问一遍


async def test_an_answer_that_asks_nothing_gets_no_explanation(monkeypatch):
    text = "可能是没有哪一步去核对单号，才扣了两次。"
    out, _ = await say(setup(monkeypatch), text, {"action": "explain", "reply": "你讲的是现象，不是原因。", "line": "单号是在哪一步核对的？"})
    assert out["answer"] == text and "explain" not in out["decision"] and "现象" not in out["followup_question"]


async def test_model_hears_an_answer_where_the_words_looked_like_a_question(monkeypatch):
    out, _ = await say(setup(monkeypatch), "加锁，对吗？", {"heard": "作答后又问", "reply": "锁能挡住同时进来的，前提是锁别提前过期。",
                                                      "line": "锁提前过期了会怎样？"})
    assert out["answer"] == "加锁，对吗？" and not out.get("control")


async def test_asides_the_words_cannot_settle_are_left_to_the_same_call(monkeypatch):
    said = "你问的是用户点两次，还是消息来两次？"
    out, sent = await say(setup(monkeypatch), said, {"action": "explain", "reply": "都算，先说用户点两次的。", "line": "第二次点击，后端先查什么？"})
    assert len(sent) == 1 and "explain" in sent[0]["actions"] and out["control"]
    # 他讲了一大段自己的做法，模型却说只是在问：以他的回答为准。
    kept, _ = await say(setup(monkeypatch), "我先按单号查一遍。查到就返回旧结果，查不到再落库。你看还要讲哪块？",
                        {"action": "explain", "reply": "讲讲落库那步。", "line": "落库失败时返回什么？"})
    assert kept["answer"] and not kept.get("control")


async def test_an_answer_kept_from_a_misreading_still_says_how_clear_it_was(monkeypatch):
    said = "我按单号先查缓存，再查订单表，两边都没有才落库。除了这两处，一般还会看哪里？"
    out, _ = await say(setup(monkeypatch), said, {"action": "explain", "clarity": "讲得具体", "reply": "常见的还会看支付流水。", "line": "别谈理论，讲讲你自己的。"})
    assert out["decision"]["clarity"] == "clear" and out["answer"] and "回到刚才那题" not in out["followup_question"]


def test_asking_what_is_not_asking_whether():
    # 问句以“什么”收尾时，一句“不会”是答不上来，不是在答会不会。
    assert guide.read("不会。", "交给别人接手，你会提醒他注意什么？").stuck and guide.read("不会。", "这一步该怎么？").stuck
    assert not guide.read("不会。", "第二次还会重试吗？").stuck


@pytest.mark.parametrize(("said", "asked"), [("先按单号查一遍，查到就返回旧结果，大概就是这样。", ""), ("先按单号查一遍，查到就返回旧结果，是这样吗？", "check"),
                                             ("先按单号查一遍，查到就返回旧结果，是不是这个意思？", "check")])
def test_rounding_off_is_not_a_question(said, asked):
    assert guide.read(said).asks == asked


def test_a_clue_in_his_story_is_not_a_request_for_one():
    assert not guide.read("一段话虽然没给完整步骤，但给了关键线索，我也算它够用。").help
    assert guide.read("我先查缓存里的单号，后面能给点线索吗？").help == "hint"


async def test_the_reply_and_the_question_do_not_say_the_same_thing_twice(monkeypatch):
    said = "先按单号查一遍，查到就返回旧结果。你想听的是代码怎么写吗，还是流程？你看还要讲哪块？"
    out, _ = await say(setup(monkeypatch), said, {"action": "explain", "reply": "我想先听查不到单号以后你怎么处理。", "line": "先说说查不到单号以后你怎么处理的？"})
    assert out["followup_question"].count("查不到单号以后你怎么处理") == 1 and out["answer"]


def test_notes_for_the_interviewer_are_never_read_out():
    assert guide.spoken_reply("用他自己的说法点出是哪一点：先按单号查这一步站得住。") == "先按单号查这一步站得住。"
    assert guide.spoken_reply("分两步：先查单号，再落库。") == "分两步：先查单号，再落库。"


def test_admitting_he_is_stuck_is_never_the_full_story():
    assert guide.heard_as("clear", "先查缓存里的单号，后面怎么处理我卡住了，能给个提示吗？") == "half"
    assert guide.heard_as("clear", "先查缓存里的单号，再落库。") == "clear"


# ---------------------------------------------------------------- 引路


@pytest.mark.parametrize(("turns", "level"), [((), 1), ((hinted(1),), 3), ((hinted(2),), 3), ((hinted(1), hinted(2)), 3)])
async def test_still_stuck_after_one_hint_he_is_simply_told(monkeypatch, turns, level):
    out, sent = await say(setup(monkeypatch), "还是想不出来。", {"reply": "给你个线索，两次请求里总有一样东西相同。", "line": "你拿什么当这个记号？"}, turns=turns)
    assert len(sent) == 1 and sent[0]["actions"] == ["hint"]
    assert out["decision"]["help"] == {"level": level, "asked": False} and out["control"]
    assert guide._LEVEL_BRIEF[level][:6] in sent[0]["instruction"]


async def test_never_done_it_and_asking_how_is_answered_and_tried_before_moving_on(monkeypatch):
    said = "我当时就是看一眼列表最上面那条。这个我没想过，一般是怎么验证的呀？"
    out, sent = await say(setup(monkeypatch), said, {"reply": "写一条、查一条，再和刚才写的对一遍。", "line": "放到你那个列表上，你会先对哪一条？"})
    assert sent[0]["actions"] == ["hint"] and "一般是怎么验证的" in sent[0]["instruction"] and guide._LEVEL_BRIEF[guide.EXAMPLE][:6] in sent[0]["instruction"]
    assert out["answer"] == said and out["decision"]["help"]["level"] == 3 and not out["decision"].get("new_point")
    # 自己有做法，只是顺口问一句通行的，照常往下聊。
    plain, sent = await say(setup(monkeypatch), "我先按单号查一遍，查到就返回旧结果，查不到再扣款。一般是怎么做的呀？", {"line": "查的时候又来一次呢？", "basis_quote": "查一遍"})
    assert sent[0]["actions"] != ["hint"] and "help" not in plain["decision"]


async def test_checking_what_the_hint_meant_does_not_change_the_subject(monkeypatch):
    said = "你说的那条记录，是指第一次点击时写进库里的那条吗？"
    _, sent = await say(setup(monkeypatch), said, {"reply": "对，就是第一次写进去的那条。", "line": "查到它，接着怎么做？"}, turns=(hinted(1),))
    assert not {"pivot", "topic_a", "topic_b"} & set(sent[0]["actions"])


async def test_after_three_steps_it_is_put_down_kindly(monkeypatch):
    turns = (hinted(1), hinted(2), hinted(3))
    out, sent = await say(setup(monkeypatch), "还是不会。", turns=turns)
    assert not sent and out["answer"] == "还是不会。" and out["decision"]["help"]["let_go"] and out["decision"]["new_point"]
    assert out["followup_question"].startswith("没关系，这题先放下") and out["followup_question"].endswith("？")
    asked, _ = await say(setup(monkeypatch), "再给点提示吧。", turns=turns)
    assert asked["control"] and not asked["answer"]


async def test_just_tell_me_goes_straight_to_the_explanation(monkeypatch):
    out, _ = await say(setup(monkeypatch), "直接告诉我吧。", {"reply": "提交前先生成一个单号，两次都带着它。", "line": "换成退款，单号在哪一步生成？"})
    assert out["decision"]["help"] == {"level": 3, "asked": True}


async def test_a_new_question_starts_with_the_clue_that_worked(monkeypatch):
    fresh = {"turn_id": "t9", "session_id": "s", "stage_id": "resume", "question": ASKED, "question_id": "opening:resume", "next_question_id": "t9",
             "followup_question": "落库失败时怎么办？", "answer": ANSWER, "next_action": "clarify", "decision": {"intent": "ask"}}
    out, _ = await say(setup(monkeypatch), "不会。", turns=(hinted(1), hinted(2), fresh), question="落库失败时怎么办？")
    assert out["decision"]["help"]["level"] == 2


async def test_pressure_waits_until_he_asks(monkeypatch):
    out, sent = await say(setup(monkeypatch, style="pressure"), "这个我不会。")
    assert "help" not in out["decision"] and sent[0]["actions"] != ["hint"]
    asked, _ = await say(setup(monkeypatch, style="pressure"), "给点提示吧。", {"reply": "先只看第二次点击。", "line": "后端先查什么？"})
    assert asked["decision"]["help"] == {"level": 1, "asked": True}


async def test_introductions_are_only_narrowed(monkeypatch):
    ctx = setup(monkeypatch, "match")
    out, _ = await say(ctx, "直接告诉我吧。", {"reply": "说一次就行。", "line": "最近一次和同事想法不同，是哪件事？"})
    assert out["decision"]["help"]["level"] == 1


@pytest.mark.parametrize("said", ["这个我没做过。", "这个我不想聊。", "换一题吧。"])
async def test_not_his_work_or_not_willing_gets_no_hint(monkeypatch, said):
    out, sent = await say(setup(monkeypatch), said)
    assert "help" not in out["decision"] and all(s["actions"] != ["hint"] and "hint" not in s["actions"] for s in sent)


async def test_half_an_answer_then_stuck_is_kept_and_helped(monkeypatch):
    out, sent = await say(setup(monkeypatch), "我先按单号查一遍缓存，后面就不知道怎么处理了。", {
        "reply": "剩下的先只看查不到的那一种。", "line": "缓存里查不到单号，下一步去哪儿查？", "basis_quote": "按单号查一遍缓存"})
    assert out["answer"] and not out.get("control") and out["decision"]["help"] == {"level": 1, "asked": False}
    assert len(sent) == 1 and sent[0]["actions"] == ["hint"] and "他答了一半" in sent[0]["instruction"]
    assert out["decision"]["clarity"] == "half" and out["followup_question"].startswith("剩下的先只看")


@pytest.mark.parametrize("line", ["先看第二次点击那一下，后端收到了什么？", "你说说看", "Kafka重复投递时怎么办？", ""])
async def test_a_hint_that_goes_nowhere_uses_a_prepared_one(monkeypatch, line):
    out, _ = await say(setup(monkeypatch), "还是不会。", {"reply": "", "line": line}, turns=(hinted(1),))
    assert out["followup_question"] == guide.NARROWED[2][False] and out["decision"]["help"]["level"] == 3


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_he_is_still_caught_when_the_model_is_down(monkeypatch, status):
    out, sent = await say(setup(monkeypatch), "这个我不会。", HTTPException(status, "x"))
    assert len(sent) == 1 and out["decision"]["help"]["level"] == 1 and out["followup_question"].endswith("？")


async def test_budget_errors_are_not_hidden(monkeypatch):
    with pytest.raises(HTTPException):
        await say(setup(monkeypatch), "这个我不会。", HTTPException(429, "x"))


async def test_offline_still_answers_and_helps(monkeypatch):
    ctx = setup(monkeypatch, online=False)
    for said, key in (("这个我不会。", "help"), ("你说的重复扣款是指什么？", "explain")):
        out, sent = await say(ctx, said)
        assert not sent and key in out["decision"] and out["followup_question"].endswith("？" if key == "help" else guide.UNSURE["term"][0])


@pytest.mark.parametrize("stage", ["intro", "match"])
async def test_offline_hints_link_experience_to_the_role(monkeypatch, stage):
    ctx = setup(monkeypatch, stage, online=False)
    out, sent = await say(ctx, "给点提示", question="请讲讲你和这个岗位相关的经历。")
    assert not sent and out["control"] and out["decision"]["help"] == {"level": 1, "asked": True}
    line = out["followup_question"]
    assert "做过" in line and "岗位" in line, line


@pytest.mark.parametrize(("stage", "said", "answered"), [
    ("resume", "我这样理解对吗？", False),
    ("project", "只要请求出错，它都会重试三次，我这样理解对吗？", True),
    ("knowledge", "读写两边都得拿锁。这样说对吗？", True),
])
async def test_offline_checks_ask_for_evidence_without_judging(monkeypatch, stage, said, answered):
    out, sent = await say(setup(monkeypatch, stage, online=False), said)
    line = out["followup_question"]
    assert not sent and "核对不了" in line and "依据" in line, line
    assert out["decision"]["explain"] == {"kind": "check", "source": "none"}
    assert bool(out.get("control")) != answered
    assert out["answer"] == (said if answered else "")


KEY_STEP = "提交前先生成一个单号，两次都带着它，后端认单号，就不会扣两次。"


def late(monkeypatch, elapsed=290, **kwargs):
    """这个环节到点了。elapsed是整场过了多久，后面还留着5分钟反问。"""
    plan, pace = setup(monkeypatch, spent=9_999, **kwargs)
    return plan, {**pace, "elapsed": elapsed}


@pytest.mark.parametrize("said", ["这个我不会。", "能给点提示吗？", "我先按单号查一遍缓存，后面就不知道怎么处理了。"])
async def test_when_the_part_is_up_he_still_gets_one_full_explanation(monkeypatch, said):
    out, sent = await say(late(monkeypatch), said, {"reply": KEY_STEP, "line": "换成你自己的话，这个单号是干什么用的？", "basis_quote": "按单号查一遍"})
    assert len(sent) == 1 and sent[0]["actions"] == ["hint"] and guide.LAST_BRIEF[:12] in sent[0]["instruction"]
    assert out["decision"]["help"] == {"level": 3, "asked": "提示" in said, "last": True}
    assert "move_to" not in out and out["followup_question"].startswith("提交前先生成一个单号")
    # 一个环节只多留这一次，再说不上来就往下走。
    after, _ = await say(late(monkeypatch), "还是不会。", {"action": "next", "line": "你有什么想问我的？"}, turns=(
        hinted(3, decision={"intent": "hint", "help": {"level": 3, "asked": False, "last": True}}),))
    assert after["move_to"] == "questions" and "help" not in after["decision"]


async def test_when_nothing_can_wait_the_key_step_is_told_before_moving_on(monkeypatch):
    stuck, sent = await say(late(monkeypatch, 420), "这个我不会。", {"action": "next", "reply": KEY_STEP, "line": "你有什么想问我的？"})
    assert guide.CLOSING[:12] in sent[0]["instruction"] and stuck["move_to"] == "questions" and stuck["answer"]
    assert stuck["followup_question"].startswith(KEY_STEP) and stuck["decision"]["help"] == {"level": 0, "asked": False, "told": True}
    asked, sent = await say(late(monkeypatch, 420), "能给点提示吗？", {"reply": KEY_STEP + "接下来聊聊别的。", "line": "先看哪一步？"})
    assert len(sent) == 1 and asked["control"] and asked["move_to"] == "questions" and asked["decision"]["help"]["told"]
    assert asked["followup_question"].startswith(KEY_STEP) and "接下来聊聊别的" not in asked["followup_question"]
    # 压力面里他没开口要，就不主动讲。
    quiet, sent = await say(late(monkeypatch, 420, style="pressure"), "这个我不会。", {"action": "next", "reply": KEY_STEP, "line": "你有什么想问我的？"})
    assert guide.CLOSING[:12] not in sent[0]["instruction"] and KEY_STEP not in quiet["followup_question"]


async def test_telling_the_key_step_does_not_mark_the_next_question_as_helped(monkeypatch):
    out, _ = await say(late(monkeypatch, 420), "这个我不会。", {"action": "next", "reply": KEY_STEP, "line": "你有什么想问我的？"})
    row = {**out, "turn_id": "t1", "session_id": "s", "stage_id": "resume", "question_id": "q1", "next_question_id": "t1"}
    assert guide.given([row], "s", "t1") == 0


async def test_guiding_words_are_short_enough_to_be_spoken(monkeypatch):
    out, _ = await say(setup(monkeypatch), "直接告诉我吧。", {"reply": "提交前先生成单号，两次都带着它，后端存成唯一的。" * 8, "line": "换成退款呢？"})
    assert guide.size(out["decision"]["reply"]) <= guide.SPOKEN_LIMIT


# ---------------------------------------------------------------- 快慢难易


@pytest.mark.parametrize(("said", "pace", "same"), [("慢一点。", "slower", True), ("简单一点吧。", "easier", False), ("来点难的。", "harder", False)])
async def test_asking_for_a_different_pace_is_honoured_at_once(monkeypatch, said, pace, same):
    out, sent = await say(setup(monkeypatch), said, {"line": "第二次点击过来，后端先查什么？"})
    assert len(sent) == 1 and sent[0]["actions"] == [pace] and out["control"] and out["decision"]["pace"] == pace
    assert (out["decision"]["intent"] == "pivot") is not same


async def test_the_gear_changes_what_the_interviewer_is_told(monkeypatch):
    def rows(clarity):
        return [{"turn_id": f"a{i}", "session_id": "s", "stage_id": "resume", "question": f"第{i}问怎么处理？", "question_id": f"q{i}",
                 "followup_question": ASKED, "next_question_id": "q9", "answer": "嗯，说不好。" if clarity == "stuck" else ANSWER, "next_action": "clarify",
                 "decision": {"intent": "ask", "clarity": clarity, "new_point": True}} for i in range(2)]

    said = {c: (await say(setup(monkeypatch), ANSWER, turns=rows(c)))[1][0] for c in ("clear", "half", "stuck")}
    assert tempo.guidance("deep") in said["clear"]["instruction"] and tempo.guidance("slow") in said["stuck"]["instruction"]
    assert not any(tempo.guidance(g) in said["half"]["instruction"] for g in ("slow", "deep"))
    assert "counterexample" not in said["stuck"]["actions"]


async def test_clarity_is_saved_for_pacing_only(monkeypatch):
    out, sent = await say(setup(monkeypatch), ANSWER, {"clarity": "讲得具体"})
    assert sent[0]["read_answer"] and out["decision"]["clarity"] == "clear" and "clarity" not in out


# ---------------------------------------------------------------- 九个旋钮，有它和没它给出的不一样


async def both(monkeypatch, knob, value, said, reply=None, **options):
    plain, a = await say(setup(monkeypatch, **options), said, reply or {})
    tuned, b = await say(setup(monkeypatch, knobs={knob: value}, **options), said, reply or {})
    return plain, tuned, a, b


@pytest.mark.parametrize(("value", "words"), [(1, "具体事实"), (3, "")])
async def test_knob_level_sets_where_technical_questions_start(monkeypatch, value, words):
    _, _, a, b = await both(monkeypatch, "level", value, ANSWER, stage="design")
    levels = live.interview_agenda.LEVELS
    assert f"这次以{levels[2]}为起点" in a[0]["instruction"] and f"这次以{levels[value]}为起点" in b[0]["instruction"]
    # 不只是题目的定级，这一场从哪一档起步也跟着变。
    pace = live.tempo.guidance("deep" if value == 3 else "slow")
    assert pace in b[0]["instruction"] and pace not in a[0]["instruction"]


async def test_knob_hint_starts_from_the_kind_that_works_for_him(monkeypatch):
    plain, tuned, _, b = await both(monkeypatch, "hint", "clue", "这个我不会。")
    assert plain["decision"]["help"]["level"] == 1 and tuned["decision"]["help"]["level"] == 2
    _, _, a, b = await both(monkeypatch, "hint", "example", "这个我不会。")
    assert "打比方时用「订单台」" in b[0]["instruction"] and "打比方时用" not in a[0]["instruction"]


async def test_knob_offer_ask_waits_for_him(monkeypatch):
    plain, tuned, _, _ = await both(monkeypatch, "offer", "ask", "这个我不会。")
    assert "help" in plain["decision"] and "help" not in tuned["decision"]


async def test_knob_patience_lets_him_finish(monkeypatch):
    plain, tuned, _, b = await both(monkeypatch, "patience", "long", "我先查缓存里的单号，然后……")
    assert plain["next_action"] != "wait" and tuned["next_action"] == "wait" and not b
    assert tuned["decision"]["unfinished"].startswith("我先查缓存")


@pytest.mark.parametrize("value", ["short", "scene", "plain", "whole"])
async def test_knob_form_changes_how_questions_are_worded(monkeypatch, value):
    _, _, a, b = await both(monkeypatch, "form", value, ANSWER)
    assert guide._FORM[value] in b[0]["instruction"] and guide._FORM[value] not in a[0]["instruction"]


async def test_whole_questions_may_carry_two_linked_points(monkeypatch):
    line = "支付超时以后用户又点了一次。你先查什么来认出是同一单？认出来以后给用户返回什么？"
    _, _, a, b = await both(monkeypatch, "form", "whole", ANSWER, {"line": line})
    assert "只留一个回答点" in a[0]["instruction"] and "只留一个回答点" not in b[0]["instruction"] and "每次只问一个问题" not in b[0]["instruction"]
    assert guide._FORM["whole"] in b[0]["manner"] and "manner" not in a[0]
    kept, _ = await say(setup(monkeypatch, knobs={"form": "whole"}), "这个我不会。", {"reply": "先只看第二次点击。", "line": line})
    cut, _ = await say(setup(monkeypatch), "这个我不会。", {"reply": "先只看第二次点击。", "line": line})
    assert kept["followup_question"].count("？") == 2 and cut["followup_question"].count("？") == 1


@pytest.mark.parametrize("value", ["easy", "direct"])
async def test_knob_tone_changes_how_it_sounds(monkeypatch, value):
    _, _, a, b = await both(monkeypatch, "tone", value, ANSWER)
    assert guide._TONE[value] in b[0]["instruction"] and guide._TONE[value] not in a[0]["instruction"]


async def test_knobs_focus_and_avoid_reorder_the_directions(monkeypatch):
    base = [key for key, _ in live.interview_agenda.restore({"id": "design"}, [], {"goal": "", "jd": ""}).options]

    def order(knob, value):
        known = approach.Approaches(({"knob": knob, "value": value},))
        return [key for key, _ in live.interview_agenda.restore({"id": "design"}, [], {"goal": "", "jd": ""}, known=known).options]

    assert order("focus", [base[-1]])[0] == base[-1] and order("avoid", [base[0]])[-1] == base[0]
    plain, tuned, _, _ = await both(monkeypatch, "avoid", [base[0]], "换一题吧。", stage="design")
    assert plain["decision"]["topic"] == base[0] != tuned["decision"]["topic"]


def test_knob_minutes_moves_time_without_changing_the_total():
    stages = [{"id": "intro", "minutes": 4}, {"id": "resume", "minutes": 10}, {"id": "design", "minutes": 10}, {"id": "questions", "minutes": 6}]
    tuned = tempo.adjust(stages, {"design": 4, "questions": -3})
    assert sum(s["minutes"] for s in tuned) == 30 and tuned[2]["minutes"] == 14 and tuned[-1]["minutes"] == 6
    assert tempo.adjust(stages, None) is stages and sum(s["minutes"] for s in tempo.adjust(stages, {"intro": -9, "resume": 10})) == 30
    assert interview_plan.PRACTICAL.isdisjoint({"intro"})


# ---------------------------------------------------------------- 三处旧问题


@pytest.mark.parametrize("line", ["好的，我们进入下一环节。", "那我们聊聊协作。"])
async def test_a_new_part_always_opens_with_a_question(monkeypatch, line):
    plan, pace = setup(monkeypatch, "resume", spent=9_999)
    plan["stages"][1:] = [{**plan["stages"][1], "id": "match", "title": "岗位匹配", "opening": "最近一次和同事意见不一样，是因为什么？"}]
    out, _ = await say((plan, pace), ANSWER, {"action": "next", "line": line})
    assert out["move_to"] == "match" and out["followup_question"].endswith("最近一次和同事意见不一样，是因为什么？")


@pytest.mark.parametrize(("line", "why"), [
    ("第二次提交时怎么办？", "language"), ("How did your Redis cluster handle the second request?", "unsupported_premise"),
    ("Why did 报表助手 fail?", "language"), ("Tell me more about it.", ""), ("How did the retry_queue_v2 table behave?", "unsupported_premise"),
])
async def test_english_follow_ups_are_checked_before_they_are_spoken(monkeypatch, line, why):
    said = "I check the order number in the cache before submitting."
    good = "What happens when the cache entry has expired?"
    out, sent = await say(setup(monkeypatch, language="en"), said, {"line": line}, {"action": "ask", "line": good}, question="How do you avoid double charges?")
    assert line not in out["followup_question"] and not live._HAN.search(out["followup_question"]) and "?" in out["followup_question"]
    if why:
        assert out["followup_question"] == good and live._WHY[why] in sent[1]["instruction"]


async def test_a_grounded_english_follow_up_is_left_alone(monkeypatch):
    line = "If two requests arrive together, which one writes the order number first?"
    out, sent = await say(setup(monkeypatch, language="en"), "I check the order number in the cache before submitting.", {"line": line},
                          question="How do you avoid double charges?")
    assert out["followup_question"] == line and len(sent) == 1


@pytest.mark.parametrize(("said", "duty"), [
    ("说错了，我只负责报表。不对，是订单提交页面。", "订单提交页面"),
    ("更正一下，我负责后端接口。说错了，我负责前端页面。", "前端页面"),
    ("说错了，我只负责报表调度。", "报表调度"),
    ("我负责前端页面，刚才说错了。", "前端页面"),
])
def test_the_last_correction_wins(said, duty):
    from proofpilot.domain import interview_control

    target = SimpleNamespace(ownership="confirmed", contribution="我负责支付。", corrected=False)
    assert interview_control.spoken_scope(said, None, target)["responsibility"].endswith(duty)


def test_an_unclear_second_correction_is_left_to_the_interviewer():
    from proofpilot.domain import interview_control

    target = SimpleNamespace(ownership="confirmed", contribution="我负责支付。", corrected=False)
    assert interview_control.spoken_scope("说错了，我只负责报表。不对，我再想想怎么说。", None, target) is None

async def test_company_question_with_easier_request_is_answered_before_pace_changes(monkeypatch):
    out, sent = await say(setup(monkeypatch), "你们实习生有导师吗？接下来简单一点吧。", {
        "reply": "岗位说明里写了，实习生会有一名导师带教。", "line": "支付超时那一下，你先查什么？"})
    assert sent[0]["actions"] == ["explain"]
    assert "导师" in out["followup_question"]
    assert out["decision"]["explain"]["kind"] == "employer"
    assert out["decision"]["pace"] == "easier"
    assert out["question"] == ASKED and out["control"]

async def test_empty_encouragement_is_not_counted_as_a_concrete_hint(monkeypatch):
    out, _ = await say(setup(monkeypatch), "我一点头绪也没有。", {
        "reply": "这个问题可以从多个方面考虑。", "line": "你有什么思路吗？"})
    assert "多个方面考虑" not in out["followup_question"]
    assert "你有什么思路" not in out["followup_question"]
    assert out["decision"]["help"]["level"] == 1

@pytest.mark.parametrize("reply", ["", "先看请求已经提交，但客户端没有收到响应的那一刻。"])
async def test_no_name_quiz_after_a_request_for_help(monkeypatch, reply):
    out, _ = await say(setup(monkeypatch), "能不能给点提示？我一点思路都没有。", {
        "reply": reply, "line": "你要用什么状态码？"})
    assert "什么状态码" not in out["followup_question"]
    assert out["followup_question"].endswith("？")
    assert out["decision"]["help"]["level"] == 1


async def test_keep_a_concrete_choice_when_both_alternatives_are_given(monkeypatch):
    line = "先查原订单状态，还是直接重发支付请求？"
    out, _ = await say(setup(monkeypatch), "我不知道该怎么办，能给个提示吗？", {
        "reply": "客户端超时了，后台可能已经扣款。", "line": line})
    assert line in out["followup_question"]
