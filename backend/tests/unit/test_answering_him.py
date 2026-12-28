"""他话里带着问题时，先答他，再往下问。例子取自模拟候选人的对话。模型是替身，只看听出了什么、放行了什么。"""

import pytest

from proofpilot.domain import approach_rules, guide, interview_topics, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, hinted, late, say, setup

CONTENT = "现在的脚本只输出整体的命中率，单条查询要去翻结果文件。"


# ---------------------------------------------------------------- 听出他在问什么


@pytest.mark.parametrize("said", [
    "您说的“高价值客户的关键查询”，是指业务上有硬要求，还是说在数据集里权重更高？",
    "我想先确认一下，这里的“任务”具体是指什么？是用户发来的消息，还是调用工具的请求？",
    "这个问题您是想听评测指标怎么设计，还是工程上怎么自动回归？因为我现在主要做离线评估。",
    "您说的‘分发’是指什么呀？是我推给他们，还是他们来我这里拉？",
    "我不太确定您指的“反馈”是什么形式。是格式不整齐，还是内容有错？",
])
def test_asking_which_one_you_mean_is_heard(said):
    heard = guide.read(said, ASKED)
    assert heard.asks == "which" and heard.pure and "还是" in heard.question


@pytest.mark.parametrize(("said", "asks"), [
    (CONTENT + "这块做得比较粗糙，您觉得这种场景下，一般是怎么设计报表的？", "usual"),
    (CONTENT + "这块是不是有什么通用的计算方法呀？", "usual"),
    (CONTENT + "还是说您想听那种更偏技术的方案选择？", "which"),
    (CONTENT + "我这样理解对吗？", "check"),
])
def test_what_he_said_is_kept_and_his_question_is_heard(said, asks):
    heard = guide.read(said, ASKED)
    assert heard.asks == asks and heard.answered and heard.aside and "命中率" in heard.said


@pytest.mark.parametrize("said", [
    ANSWER, "用户问我为什么扣了两次，我就去查单号。", "为什么会重复？因为超时以后又发了一次，我就在提交前先查单号。",
    "我得先搞清楚是缓存的问题还是数据库的问题，所以先看日志。", "同事问我用哪种锁更好，我说先用唯一索引挡住。",
])
def test_telling_a_story_is_not_asking_you(said):
    assert not guide.read(said, ASKED).asks


@pytest.mark.parametrize("said", [
    "您是说接口已经返回了，但页面还在转？我当时没处理过这种。",
    "这个慢是指后端慢，或者是网络慢？还是说两种都算？",
    "您说的没法对应，是指目录里搜不到关键词吗？还是说搜得到，但讲的不是一回事，这种也算？",
])
def test_a_guess_at_what_you_mean_is_heard(said):
    assert guide.read(said, ASKED).asks == "which"


def test_a_guess_in_the_middle_still_gets_an_answer():
    """问完“是指……吗”，没等回话就接着往下讲：讲的算回答，问的也要回。"""
    heard = guide.read("官方文档建议？是指厂商网站上有没有写超时设多少秒吗？我当时主要是看教程，自己试出来的。", ASKED)
    assert heard.asks == "which" and heard.answered and heard.question.startswith("是指厂商网站") and "教程" in heard.said


@pytest.mark.parametrize(("said", "stuck"), [
    ("这个我还真没想过怎么验证。当时就是凭感觉。要确认的话，是不是得写个脚本算一下平均响应时间？但我那时候没做，也不太确定怎么操作才严谨。", True),
    ("滑动窗口我没做过特别精细的。大概是用一个队列把每个请求的时间戳存进去？每次来新请求，就把五秒以前的从队头删掉，剩下几个就是当前窗口里的请求数，超过上限直接拒掉。不过我也不是很确定。", False),
])
def test_only_a_guess_between_two_disclaimers_is_being_stuck(said, stuck):
    assert guide.read(said, ASKED).stuck is stuck


@pytest.mark.parametrize(("said", "guess"), [
    ("要给每个请求做什么……是生成一个唯一的编号吗？还是说要把它们排队？这个我真没接触过。", "是生成一个唯一的编号吗？还是说要把它们排队？"),
    ("想确认的话，是不是得写个脚本算一下平均响应时间？但我那时候没做这一步。", "是不是得写个脚本算一下平均响应时间？"),
    ("这块我没概念，能不能再给点提示？", ""), ("这种场景一般是怎么处理的？", ""), ("您说的唯一编号是什么意思？", ""), (ANSWER, ""),
])
def test_what_he_guessed_is_picked_out(said, guess):
    assert guess in guide.guess(said) and bool(guide.guess(said)) is bool(guess)


@pytest.mark.parametrize(("said", "heard"), [
    ("我没怎么做过这个。您能不能先从简单具体的问起？", ("pace", "easier")),
    ("您能不能拿我这个小工具的例子，具体讲讲这种防重复的代码大概怎么写？", ("help", "show")),
    ("咱们能聊得轻松一点吗？我有点紧张。", ("style", "easy")), ("别这么严肃，我慢慢说。", ("style", "easy")),
    ("这种实时系统我没接触过。怎么把识别和报告接起来，我没什么概念。第一步做什么，我也不知道。", ("stuck", True)),
])
def test_what_he_wants_changed_is_heard(said, heard):
    assert getattr(guide.read(said, ASKED), heard[0]) == heard[1]


@pytest.mark.parametrize("said", [
    "先冻结下面几层，然后逐步加深学习率。", "我拿线上的例子讲过一次，大家都听懂了。", "这个接口我没做过压测，不过我先查单号，查到就返回旧结果。",
])
def test_ordinary_answers_are_not_taken_for_requests(said):
    heard = guide.read(said, ASKED)
    assert not (heard.pace or heard.help or heard.style or heard.stuck)


# ---------------------------------------------------------------- 当场回他


async def test_he_is_told_which_one_and_the_question_stays(monkeypatch):
    said = "您说的重复扣款，是指用户点了两次，还是说后端重试了两次？"
    out, sent = await say(setup(monkeypatch), said, {"heard": "只在提问", "reply": "我问的是后端重试那种，用户没有再点。", "line": "后端重试时你怎么认出是同一单？"})
    assert sent[0]["actions"] == ["explain"] and guide.ask_brief("which")[:14] in sent[0]["instruction"]
    assert out["control"] and out["decision"]["explain"] == {"kind": "which", "source": "general"}
    assert out["followup_question"].startswith("我问的是后端重试那种") and "认出是同一单" not in out["followup_question"]


@pytest.mark.parametrize(("said", "answered"), [
    ("我就是外面包一层try，报错了弹个提示。但具体怎么分辨是超时还是别的错，我不太确定，能给点提示吗？", True),
    ("这块我真没接触过，能给点提示吗？", False),
])
async def test_at_the_last_minute_he_is_told_the_key_step(monkeypatch, said, answered):
    """时间到了还开口要提示：把关键一步告诉他再往下走。讲了一半的照常算回答，只要提示的不算。"""
    out, sent = await say(late(monkeypatch, 560), said, {"action": "hint", "heard": "作答后又问", "reply": "超时会抛出单独的异常类型，按类型分别接住，就分得清是哪一种。", "line": "你会先接哪一种？"})
    assert out["move_to"] and "超时会抛出单独的异常类型" in out["lead_in"] and "你会先接哪一种" not in out["followup_question"]
    assert out["decision"]["help"] == {"level": 0, "asked": True, "told": True}
    assert bool(out.get("control")) is not answered and out["answer"] == (said if answered else "")
    assert len(sent) == 1 and "没法再带他一步步想" in sent[0]["instruction"]


async def test_when_he_asks_which_he_gets_to_finish_the_question(monkeypatch):
    """说清了想听哪一种，就请他接着说。后面那句不能用，也不另起一题。"""
    said = "我主要看语义对不对得上，对不上就删了。您是想听匹配的规则，还是想听拿不准的时候怎么办？"
    reply = "我问的是拿不准的时候怎么办。这种情况通常先标出来，再找人复核。"
    out, _ = await say(setup(monkeypatch), said, {"reply": reply, "line": "", "basis_quote": "对不上就删了"})
    assert out["followup_question"].startswith("我问的是拿不准的时候怎么办。") and "复核" not in out["followup_question"]
    assert out["answer"] == said and not out["decision"].get("topic") and out["decision"]["explain"]["kind"] == "which"


@pytest.mark.parametrize(("reply", "kept"), [
    ("我问的是后一种。没句号时优先找分号或顿号做边界。", "我问的是后一种。"),
    ("两种都可以。你先说调接口那一段。", "两种都可以。你先说调接口那一段。"),
    ("算的，这正是我想听的取舍。", "算的，这正是我想听的取舍。"),
])
def test_saying_which_one_gives_nothing_away(reply, kept):
    assert guide.only_which(reply) == kept


@pytest.mark.parametrize(("reply", "spoken"), [
    ("好呀，那咱们就放松点聊。刚才那题，你接着说。", "好呀，那咱们就放松点聊。"), ("我问的是第二种，你接着说。", "我问的是第二种。"),
    ("两种都可以，挑你最熟的那种说。", "两种都可以，挑你最熟的那种说。"), ("接着写库就会重复，因为两次请求各写一条。", "接着写库就会重复，因为两次请求各写一条。"),
])
def test_go_on_is_said_once(reply, spoken):
    """“你接着说”由后端来接。面试官自己又写一遍，听起来就重了，换环节时还会说错。"""
    assert guide.spoken_reply(reply) == spoken


def test_out_of_time_he_is_not_invited_to_go_on():
    assert guide.without_invite("我问的是工程里的通用原则，你可以直接按这个方向讲。") == "我问的是工程里的通用原则。"
    assert guide.without_invite("你先说调接口那一段。") == "你先说调接口那一段。"


def test_a_hint_does_not_assume_he_did_it():
    assert turn_rules.as_tried("你当时把这个数字设成了多少？") == "你会把这个数字设成多少？"
    assert turn_rules.as_tried("你当时把它包在哪几行外面？") == "你当时把它包在哪几行外面？"


async def test_when_the_model_says_nothing_he_still_gets_a_plain_reply(monkeypatch):
    out, _ = await say(setup(monkeypatch), "您说的重复扣款，是指用户点了两次，还是说后端重试了两次？", {"reply": ""})
    assert out["followup_question"].startswith(guide.UNSURE["which"][0]) and out["decision"]["explain"]["source"] == "none"


@pytest.mark.parametrize(("reply", "verdict", "spoken"), [
    ("嗯，靠前那一路的优势确实被削弱了。", "right", "靠前那一路"), ("这个我拿不准。", "right", guide.STANDS[0]), ("", "right", guide.STANDS[0]),
    ("嗯，靠前那一路的优势确实被削弱了。", "unclear", guide.UNSURE["check"][0]), ("嗯，靠前那一路的优势确实被削弱了。", "wrong", guide.UNSURE["check"][0]),
    ("这里说反了，靠前那一路受影响更小。", "wrong", "说反了"), ("这里说反了，靠前那一路受影响更小。", "right", guide.UNSURE["check"][0]),
])
async def test_a_nod_is_given_only_when_two_looks_agree(monkeypatch, reply, verdict, spoken):
    """他等着回话。两边说法对不上，又说不出要看什么，就当面说拿不准，不能当没听见。"""
    async def second(*_):
        return {"verdict": verdict}

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch), "分母变大以后差距就被压缩了。所以是把靠前那一路的优势削弱了？", {
        "asks": "对不对", "waiting": "所以是把靠前那一路的优势削弱了？", "reply": reply, "basis_quote": "差距就被压缩了"})
    assert out["answer"] and sent[0]["listen"] and "aside" not in sent[0]
    assert spoken in out["followup_question"] and "这个我拿不准" not in out["followup_question"]
    assert out["decision"]["explain"] == {"kind": "check", "source": "none" if spoken == guide.UNSURE["check"][0] else "general"}


@pytest.mark.parametrize(("verdict", "because", "style", "said"), [
    ("unclear", "要看数据库的隔离级别", "formal", "这要看条件：数据库的隔离级别。"),
    ("short", "没说重试几次以后停", "coaching", "大体站得住，还差一处：没说重试几次以后停。"),
    ("short", "没说重试几次以后停", "formal", "大体站得住，还差一处没说到。"),
    ("wrong", "超时不等于后端没执行", "formal", "这一句我有个疑问：超时不等于后端没执行。"),
])
async def test_when_it_depends_he_is_told_on_what(monkeypatch, verdict, because, style, said):
    """两次判断对不上，或者面试官自己说不死：说出要看哪一处，不只丢一句拿不准。"""
    async def second(*_):
        return {"verdict": verdict, "because": because}

    monkeypatch.setattr(live, "_second_look", second)
    out, _ = await say(setup(monkeypatch, style=style), "超时以后直接重新提交，后端那边应该没执行过。我这样理解对吗？", {
        "reply": "这个我拿不准。", "basis_quote": "超时以后直接重新提交"})
    assert out["followup_question"].startswith(said) and out["decision"]["explain"]["kind"] == "check"
    if verdict == "unclear":
        assert "后端那边应该没执行过" in out["followup_question"]


@pytest.mark.parametrize(("verdict", "because", "opens", "asks"), [
    ("right", "同一条多算几次会把平均分带偏", "你说的这一点通常站得住：同一条多算几次会把平均分带偏。", ""),
    ("short", "没说重试几次以后停", "大体站得住，还差一处没说到。", "重试几次以后停，这一处你会怎么处理？"),
    ("short", "重试几次以后停", "大体站得住，还差一处没说到。", "重试几次以后停，这一处你会怎么处理？"),
    ("short", "", guide.UNSURE["check"][0], "确认这句对不对"),
    ("right", "通常重试一次就够了", "你说的这一点站得住：通常重试一次就够了。", ""),
])
async def test_when_the_two_looks_disagree_he_hears_why_and_what_to_add(monkeypatch, verdict, because, opens, asks):
    """面试官随口说他错了，专门核对的那次不这么看：把核对的理由告诉他，不丢一句拿不准。还差哪一件，就问那一件。"""
    async def second(*_):
        return {"verdict": verdict, "because": because}

    monkeypatch.setattr(live, "_second_look", second)
    out, _ = await say(setup(monkeypatch, style="formal"), "超时以后直接重新提交，后端那边应该没执行过。我这样理解对吗？", {
        "reply": "不对，这个说法不成立。", "line": "那后端执行过的那一单怎么办？", "basis_quote": "超时以后直接重新提交"})
    assert out["followup_question"].startswith(opens) and asks in out["followup_question"] and "执行过的那一单" not in out["followup_question"]
    assert out["decision"]["explain"] == {"kind": "check", "source": "general" if because else "none"}


async def test_other_ways_he_thought_of_have_no_right_or_wrong(monkeypatch):
    """问的是有没有想过别的做法，他想过什么都算，不去判对错，也不说他还差一处。"""
    async def second(*_):
        raise AssertionError("没有对错的事不用核对")

    monkeypatch.setattr(live, "_second_look", second)
    out, _ = await say(setup(monkeypatch), "当时就是想着多存几个字段，或者换一种数据库。我这样理解对吗？", {
        "reply": "你漏了性能。", "line": "哪一种你更想试？", "basis_quote": "多存几个字段"}, question="回到当时做项目的过程，有没有想过别的做法？")
    assert out["followup_question"].startswith(guide.NO_ANSWER[0]) and "漏" not in out["followup_question"]


# ---------------------------------------------------------------- 话里夹着问句，先请面试官听清他在等哪一句

DOCS = "官方文档建议，就是厂商网站上写的那种？那种我没去翻。我当时主要是看教程，自己试出来的十秒，没太注意去看文档。"
MEANT = {"asks": "题意", "waiting": "官方文档建议，就是厂商网站上写的那种？", "reply": "我问的是厂商网站上写的超时建议。", "line": ""}


async def test_a_question_inside_his_answer_is_answered_and_the_question_stays(monkeypatch):
    out, sent = await say(setup(monkeypatch), DOCS, MEANT)
    assert sent[0]["listen"] and "aside" not in sent[0]
    assert out["answer"] == DOCS and not out["decision"].get("topic") and out["decision"]["explain"] == {"kind": "which", "source": "general", "back": True}
    assert out["followup_question"].startswith("我问的是厂商网站上写的超时建议。") and any(g[0] in out["followup_question"] for g in guide.GO_ON)


async def test_after_he_is_told_what_was_meant_it_is_still_the_same_question(monkeypatch):
    """说清题意以后，前面给到第几级提示接着算，不从头再来。"""
    first = hinted(1, next_question_id="h1")
    second = {"turn_id": "t2", "session_id": "s", "stage_id": "resume", "question": first["followup_question"], "question_id": "h1", "answer": DOCS,
              "next_question_id": "t2", "followup_question": "我问的是厂商网站上写的超时建议。刚才那题，你接着说。", "next_action": "clarify",
              "decision": {"intent": "ask", "explain": {"kind": "which", "source": "general", "back": True}}}
    standing = guide.standing([first, second], "s", "resume")
    assert "opening:resume" in standing.ids and guide.given([first, second], "s", {*standing.ids, "t2"}) == 1


@pytest.mark.parametrize("asks", ["", "没有在问", "别的什么"])
async def test_thinking_aloud_gets_no_reply(monkeypatch, asks):
    said = "我先查单号。查不到会怎么样？查不到就说明第一次没成功，直接重新提交。"
    out, sent = await say(setup(monkeypatch), said, {"asks": asks, "line": "重新提交还是失败，怎么办？", "basis_quote": "直接重新提交"})
    assert sent[0]["listen"] and "explain" not in out["decision"] and out["followup_question"] == "重新提交还是失败，怎么办？"


async def test_a_question_written_where_the_reply_goes_is_the_question(monkeypatch):
    """没有谁等着回，面试官却把想问的写在了回应里，后面又起了一问。问前面那句，不问只剩半截的。"""
    said = "我先查单号。查不到会怎么样？查不到就说明第一次没成功，直接重新提交。"
    out, _ = await say(setup(monkeypatch), said, {"asks": "没有在问", "reply": "既然是重新提交，那得防着重复。你会拿什么认出是同一单？", "line": "那当时你是直接删了，还是补全了？", "basis_quote": "直接重新提交"})
    assert out["followup_question"] == "既然是重新提交，那得防着重复。你会拿什么认出是同一单？" and "explain" not in out["decision"]


@pytest.mark.parametrize(("said", "heard"), [
    (DOCS, "listen"), ("我直接设的十秒。您是指建立连接的超时吗，还是说读数据的？这两个我当时没分开设，都是十秒。", "aside"),
])
async def test_when_he_asks_the_way_out_is_to_answer_him(monkeypatch, said, heard):
    """他在问，就先回他，不摆出换说法、换环节、再等等这几条路让面试官绕过去。"""
    _, sent = await say(setup(monkeypatch), said, {**MEANT, "asks": "题意", "waiting": guide.sentences(said)[0], "line": "十秒是照什么定的？", "basis_quote": "十秒"})
    assert heard in sent[0] and not {"rephrase", "suggest_next", "wait"} & set(sent[0]["actions"])
    assert "suggest_next" not in sent[0]["instruction"]


async def test_what_he_skipped_back_then_he_may_make_up_now(monkeypatch):
    """他承认当时没往那上头想：不岔到旁边去，问他现在补会先做哪一步。"""
    said = "这个我当时没太考虑。我就是把每一步都写进库里，保证那一步是对的就行，因为原来就是按顺序写的，拼起来应该也对得上。"
    out, sent = await say(setup(monkeypatch), said, {"line": "现在要补的话，你会先核对哪一步？", "basis_quote": "没太考虑"})
    assert guide.MAKE_UP in sent[0]["instruction"] and out["answer"] == said
    assert guide.MAKE_UP not in (await say(setup(monkeypatch), ANSWER))[1][0]["instruction"]


async def test_without_a_question_nothing_extra_is_asked(monkeypatch):
    _, sent = await say(setup(monkeypatch), ANSWER)
    assert "listen" not in sent[0]


async def test_he_asked_how_it_is_usually_done_in_passing(monkeypatch):
    """顺口问了一句通行做法，答了他，接下来的回答就不算独立答出。"""
    said = "我直接又调了一次接口，确实可能存重复的。这个是要怎么弄啊？平时都是来一个处理一个。"
    out, _ = await say(setup(monkeypatch), said, {"asks": "做法", "waiting": "这个是要怎么弄啊？", "reply": "一般给每个请求一个编号，存之前先查有没有。",
                                                  "line": "放到你这儿，编号由谁来生成？", "basis_quote": "可能存重复的"})
    assert out["answer"] == said and out["decision"]["explain"]["kind"] == "usual" and out["followup_question"].startswith("一般给每个请求一个编号")


async def test_a_worn_out_question_waits_when_he_is_still_asking_what_it_means(monkeypatch):
    """这个考点已经问了三次，本来该换题。他还在问题意，就先说清，等他答完。"""
    rows = [{"turn_id": f"t{n}", "session_id": "s", "stage_id": "resume", "question": f"第{n}个追问？", "question_id": f"q{n}", "answer": ANSWER,
             "followup_question": f"第{n + 1}个追问？", "next_action": "clarify", "decision": {"intent": "ask", "clarity": "half"}} for n in (1, 2, 3)]
    out, sent = await say(setup(monkeypatch), DOCS, MEANT, turns=rows)
    assert "ask" not in sent[0]["actions"] and not out.get("move_to") and not out["decision"].get("topic")
    assert out["followup_question"].startswith("我问的是厂商网站上写的超时建议。")


async def test_when_the_part_is_up_he_may_finish_what_he_asked_about(monkeypatch):
    out, _ = await say(late(monkeypatch), DOCS, MEANT)
    assert not out.get("move_to") and out["answer"] == DOCS and out["decision"]["explain"]["last"]
    assert out["followup_question"].startswith("我问的是厂商网站上写的超时建议。")
    kept = {**out, "turn_id": "t1", "session_id": "s", "question_id": "opening:resume", "next_question_id": "t1"}
    again, _ = await say(late(monkeypatch), "教程里写的十秒，就是这个数吗？我当时照着填的，后来也没改过。", {**MEANT, "waiting": "教程里写的十秒，就是这个数吗？"}, turns=[kept])
    assert again["move_to"]


# ---------------------------------------------------------------- 要提示的时候，先回他猜的那一句

GUESSED = "是生成一个唯一的编号吗？还是说要把它们排队？这个我真没接触过，能给点提示吗？"


@pytest.mark.parametrize(("reply", "verdict", "spoken", "gone"), [
    ("对，先给每个请求一个唯一编号。", "right", "对，先给每个请求一个唯一编号", ""),
    ("对，先给每个请求一个唯一编号。", "wrong", "", "对，先给"),
    ("不对，不是这个方向。先看请求进来带了什么。", "right", "先看请求进来带了什么", "不对"),
    ("不对，不是这个方向。先看请求进来带了什么。", "wrong", "不对，不是这个方向", ""),
])
async def test_his_guess_is_answered_before_the_hint(monkeypatch, reply, verdict, spoken, gone):
    seen = []

    async def second(question, said, evidence):
        seen.append(said)
        return {"verdict": verdict}

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch), GUESSED, {"action": "hint", "heard": "说不上来", "reply": reply, "line": "这个编号，前端生成还是后端生成？"})
    assert "他话里猜了一句" in sent[0]["instruction"] and "唯一的编号" in sent[0]["instruction"] and seen == [GUESSED]
    assert spoken in out["followup_question"] and (not gone or gone not in out["followup_question"]) and out["decision"]["help"]["level"]


async def test_when_the_hints_run_out_his_last_guess_is_still_answered(monkeypatch):
    async def second(*_):
        return {"verdict": "right"}

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch), "是不是写个脚本算一下平均响应时间？别的我就不知道了，再给点提示吧。",
                          {"action": "hint", "reply": "对，算平均响应时间就能看出慢没慢。", "line": "脚本多久跑一次？"}, turns=[hinted(1), hinted(2), hinted(3)])
    assert "提示都给过了" in sent[0]["instruction"] and len(sent) == 1
    assert out["followup_question"].startswith("对，算平均响应时间就能看出慢没慢。" + guide.DONE[0]) and "多久跑一次" not in out["followup_question"]
    assert out["decision"]["help"]["let_go"] and "没关系" not in out["followup_question"]


# ---------------------------------------------------------------- 问他本人的题，没有对错


@pytest.mark.parametrize("reply", ["", "这个我拿不准。", "你漏了团队氛围这一点。"])
async def test_questions_about_himself_have_no_wrong_answer(monkeypatch, reply):
    async def second(*_):
        raise AssertionError("问他自己的想法，不该另判对错")

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch, "match"), "我最看重能不能学到东西，加班多一点也能接受。我这样想对吗？", {"reply": reply, "basis_quote": "能不能学到东西"},
                          question="选实习你最看重什么？")
    assert "没有对错" in sent[0]["instruction"] and out["followup_question"].startswith(guide.NO_ANSWER[0])


async def test_he_wants_it_relaxed_and_it_stays_so(monkeypatch):
    said = "我提交前先查单号，查到就直接返回。咱们能聊得轻松一点吗？"
    out, sent = await say(setup(monkeypatch), said, {"line": "查不到的时候呢？", "basis_quote": "先查单号"})
    assert out["answer"] == said and out["followup_question"].startswith(guide.STYLED["easy"][0]) and "同事闲聊" in sent[0]["instruction"]
    row = {**out, "turn_id": "t1", "session_id": "s"}
    _, later = await say(setup(monkeypatch), ANSWER, turns=[row])
    assert "同事闲聊" in later[0]["instruction"] and guide.style([row], "s") == ""


async def test_after_hearing_how_it_is_usually_done_the_answer_is_not_independent(monkeypatch):
    out, _ = await say(setup(monkeypatch), CONTENT + "这种场景一般是怎么设计报表的？", {
        "reply": "一般把重点查询单独列一张表，掉出前十就报警。", "line": "放到你这儿，先列哪几条？", "basis_quote": "整体的命中率"})
    assert out["answer"] and out["decision"]["explain"]["kind"] == "usual"
    row = {**out, "turn_id": "t1", "session_id": "s", "stage_id": "resume", "question_id": "q1", "next_question_id": "t1"}
    assert guide.told([row], "s", {"t1"}, "usual") and not guide.told([row], "s", {"t1"}, "method")
    assert not guide.told([{**row, "move_to": "questions"}], "s", {"t1"}, "usual")


def test_hints_add_up_while_he_works_through_the_same_question():
    half = {"session_id": "s", "stage_id": "resume", "question": ASKED, "answer": ANSWER}
    first = {**half, "turn_id": "a", "question_id": "q1", "next_question_id": "a", "decision": {"intent": "ask", "clarity": "half", "help": {"level": 1}}}
    second = {**half, "turn_id": "b", "question_id": "a", "next_question_id": "b", "decision": {"intent": "ask", "clarity": "half", "help": {"level": 2}}}
    chain = guide.standing([first, second], "s", "resume").ids
    assert set(chain) == {"q1", "a", "b"} and guide.given([first, second], "s", chain) == 2


@pytest.mark.parametrize(("said", "first", "later"), [
    ("这块我没接触过，是跟数据量有关吗？", guide.CLUE, guide.EXAMPLE), ("我想不起来具体的数了。", guide.NARROW, guide.CLUE)])
def test_someone_new_to_it_starts_from_a_clue(said, first, later):
    new = guide.blank(said)
    assert guide.next_level(0, "knowledge", new_to_him=new) == first
    assert guide.next_level(first, "knowledge", new_to_him=new) == later


# ---------------------------------------------------------------- 讲完又说没把握


@pytest.mark.parametrize("said", [
    "我按文档建议设了每秒五到十个请求。这块我当时没深究，就是直接配了一个固定值。",
    "主要是看重复，意思一样的只留一条。至于答案对不对，这块我其实没太深入搞。",
    "直接算总分再取平均。具体这个系数定多少，我不太确定。",
])
def test_a_fluent_answer_that_ends_unsure_is_not_solid(said):
    assert guide.wavers(said)


@pytest.mark.parametrize("said", [ANSWER, "如果查不到就说明第一次没成功，直接重新提交。", "前端不知道后端成没成功，我就让它先查单号。"])
def test_describing_the_program_is_not_wavering(said):
    assert not guide.wavers(said)


# ---------------------------------------------------------------- 没发生过的事不能当成发生过


@pytest.mark.parametrize(("line", "said", "plain"), [
    ("既然没做自动监控，当时你是怎么从日志里算出这个“变慢”的具体数值的？", "我没搞监控，就是看日志刷得快。", "既然没做自动监控，你会怎么从日志里算出这个“变慢”的具体数值？"),
    ("遇到同一个型号前后拼写不一致的情况，你当时是怎么判断该信哪一版的？", "型号本来就挺固定的，我照着原文抄。", "遇到同一个型号前后拼写不一致的情况，你会怎么判断该信哪一版？"),
    ("后端收到重复请求时，是怎么避免把同一条文案存两遍的？", "他们一般直接点重新生成。", "后端收到重复请求时，你会怎么避免把同一条文案存两遍？"),
    ("遇到步骤特别长、你当时觉得很难下手的段落，最后是怎么处理的？", "我看步骤是不是很长。", "遇到步骤特别长的段落，最后是怎么处理的？"),
    ("后端收到重复请求时，是怎么避免存两遍的？", "收到重复请求，我先查编号，避免存两遍。", "后端收到重复请求时，是怎么避免存两遍的？"),
    ("这个十秒当时是怎么定下来的？", "我设了十秒。", "这个十秒当时是怎么定下来的？"),
])
def test_what_he_never_did_is_asked_as_a_supposition(line, said, plain):
    assert turn_rules.as_supposed(line, said) == plain


def test_the_same_question_in_another_part_is_a_repeat():
    before = ["别急着找后端配置，先看前端页面。这时候页面上可以先展示什么内容？", "你当时怎么定夺？", "这时候会发生什么？"]
    assert turn_rules.same_core("除了让用户干等，在数据回来之前，页面上可以先展示什么内容来缓解焦虑？", before)
    assert not turn_rules.same_core("两段步骤都完整，你当时怎么取舍？", before)
    assert not turn_rules.same_core("连接池只有10个连接，并发请求数超过10时会发生什么？", before)


def test_saying_the_model_may_miss_a_step_is_not_blaming_him():
    line = "把等指示灯闪烁当成同一步是对的，拆开以后模型可能漏掉等待。"
    assert guide.without_faults(line) == line
    assert "漏" not in guide.without_faults("后果你说对了，但漏了怎么防止。")


def test_a_supposed_case_is_asked_as_one():
    line = "如果五家里有一家返回的哈希对不上，你当时是怎么处理的？"
    assert turn_rules.as_supposed(line, "我发之前都校验过。") == "如果五家里有一家返回的哈希对不上，你会怎么处理？"
    assert turn_rules.as_supposed(line, "有一次五家里有一家返回的哈希对不上，我就重发了。") == line


@pytest.mark.parametrize(("line", "said", "reason"), [
    ("最初的打分规则里，哪一条后来被你删掉了？", "让裁判模型直接给一到五分。", "unsupported_premise"),
    ("最初的打分规则里，哪一条后来被你删掉了？", "我后来删掉了一条打分规则。", ""),
    ("哪次反馈让你决定只调参数而不改数据？", "同学看回答的格式整不整齐。", "unsupported_premise"),
    ("哪次协作让你觉得最费劲？", "同学看回答的格式整不整齐。", ""), ("哪次数据让你有这个判断？", "同学看回答的格式整不整齐。", ""),
])
def test_asking_which_time_needs_it_to_have_happened(line, said, reason):
    assert turn_rules.unfounded(line, said, said=said) == reason


# ---------------------------------------------------------------- 换环节的接话、换方向的先后


@pytest.mark.parametrize(("bridge", "spoken"), [
    ("三次重试加抖动控制在3.5秒内，这个节奏我听懂了。", "好，三次重试加抖动控制在3.5秒内，我听明白了。"),
    ("好，去标题留问答对，这个思路。", "好，去标题留问答对，我听明白了。"),
    ("好，你刚讲了用三次重试加抖动控制时间，我记下了。", "好，用三次重试加抖动控制时间，我听明白了。"), ("好，你提到希望三次重试控制住时间，我清楚了。", "好，你希望三次重试控制住时间，我听明白了。"),
    # 下面聊什么由后端说。夹着的那半句去掉，“刚才聊了”也不报。
    ("你刚算出三次重试加抖动的时间，现在聊网关监控。", "好，你刚算出三次重试加抖动的时间，我听明白了。"), ("好，用三次重试加抖动控制时间，现在聊聊项目里的实际落地，我记下了。", "好，用三次重试加抖动控制时间，我听明白了。"),
    ("好，刚才聊了用三次重试来控制时间，我清楚了。", "好，用三次重试来控制时间，我听明白了。"),
    # “说服”“提高”里的说和提不是在报幕。
    ("好，你说服了同事只留问答对，我清楚了。", "好，你说服了同事只留问答对，我听明白了。"), ("你提高了重试次数来控制时间。", "好，你提高了重试次数来控制时间，我听明白了。"),
])
def test_the_line_between_parts_is_a_whole_sentence(bridge, spoken):
    told = "三次重试加抖动控制在3.5秒内，算过网关监控的时间，去标题留问答对，说服了同事，还提高了重试次数"
    assert live._picked_up(bridge, told, set(), told, 2, False, ASKED) == spoken


def test_what_he_has_not_done_is_not_read_back_to_him():
    said = "我发请求前先查单号，不过二选一的标准我没经验。"
    assert "没经验" not in live._picked_up("行，二选一的标准确实没经验，我记下了。", said, set(), said, 3, False, ASKED)


def test_new_directions_follow_the_posting():
    def first(jd):
        return interview_topics.ranked("knowledge", {"jd": jd})[0][0]

    assert first("负责大模型评测，设计指标，分析标注样本") == "sample"
    assert first("负责高并发交易系统，处理事务和互斥") == "concurrency"
    assert interview_topics.ranked("knowledge", {})[0][0] != "concurrency"


# ---------------------------------------------------------------- 教练提的调整


@pytest.mark.parametrize(("knob", "value", "known"), [
    ("level", "1：技术题从具体例子问起，答稳了再加深", 1), ("level", "2", 2), ("hint", "narrow（把问题缩小）", "narrow"),
    ("focus", "并发下的行为差异", "concurrency"), ("level", 3, 3),
])
def test_a_value_written_with_its_meaning_is_understood(knob, value, known):
    assert approach_rules.value_of(knob, value) == known and approach_rules.known(knob, known)


@pytest.mark.parametrize(("knob", "value"), [("level", "难一点"), ("level", "9"), ("tone", "凶一点"), ("level", True)])
def test_a_value_that_is_not_on_the_list_is_still_refused(knob, value):
    assert not approach_rules.known(knob, approach_rules.value_of(knob, value))


def test_pauses_in_his_own_words_are_not_cuts():
    said = "嗯……这个让我想一下啊。我先查缓存……查不到再去翻数据库。"
    assert approach_rules._verbatim("我先查缓存……查不到再去翻数据库", said)
    assert not approach_rules._verbatim("这个让我想一下啊……再去翻数据库", said)


@pytest.mark.parametrize("said, stuck", [
    ("最后还是看分数。差距不大的话，我也会尊重大家的看法，不过两边都得兼顾。我不太确定哈，大概就是这种平衡吧。", False),
    ("我会先把两次的结果导出来比一比，看高分的是不是都在前面。不过说实话没有人工复核，不太确定哈。", False),
    ("再给推理题加个权重，比如乘一点五。不过具体定多少合适，我不太确定，可能得看业务那边能接受多大误差。", False),
    ("请求超时就弹个提示，让用户再点一次。不过具体怎么捕获那个异常，我不太清楚。", True),
    ("先查有没有这个单号，有就直接返回。但是再往后，我不知道了。", True),
])
def test_a_modest_ending_is_not_being_stuck(said, stuck):
    assert guide.read(said, "同一笔退款来了两次，你怎么处理？").stuck is stuck


def test_a_long_answer_that_ends_with_no_idea_is_not_proof_he_can_go_deeper():
    said = "我把题目分成事实、推理和格式三类，再让裁判模型按一到五分来打，最后取平均。不过这个场景我没怎么接触过，能不能给点提示？"
    signs = approach_rules.signs_of({"turn_id": "t", "answer": said, "question": ASKED})
    assert "solid" not in signs
    assert "stuck" in approach_rules.signs_of({"turn_id": "t", "answer": "这个场景我好像没怎么接触过。" + said, "question": ASKED})
