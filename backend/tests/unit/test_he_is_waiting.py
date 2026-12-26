"""他的话停在问句上，就是在等人回。要不要回由后端定，面试官只管怎么回。例子改自模拟候选人的对话，模型是替身。"""

import pytest

from proofpilot.domain import guide, tempo, turn_rules
from proofpilot.domain import live_dialogue as live
from tests.unit.test_guide_turns import ANSWER, ASKED, say, setup

LOST = "我写代码的时候没特意检查过编码，就是直接接收字符串。是需要在代码里加什么判断吗？还是说有什么工具能看？这块我确实不太清楚怎么操作。"
MISSED = "数据回来了，但是页面上那个转圈没关掉。就是代码里只写了成功的时候关，忘了失败的时候也要关？"


# ---------------------------------------------------------------- 是不是在等


@pytest.mark.parametrize(("said", "asked"), [
    (LOST, "是需要在代码里加什么判断吗？还是说有什么工具能看？"),
    (MISSED, "忘了失败的时候也要关？"),
    ("命中率涨了，但重复的片段会占位置。这块评估是不是得换个角度？比如看用户点击或者反馈？", "比如看用户点击或者反馈？"),
    ("要自动分出图和表格，是用简单的分类模型，还是靠版面分析？这块我没细想过，有点拿不准。", "是用简单的分类模型，还是靠版面分析？"),
    ("批量的话，是要一次传很多个产品名吗？然后后端循环调用接口？但是如果量很大，会不会……呃，这个我不太……", "会不会"),
    ("就是在执行之前拦？或者是不是得加个索引？建一个联合索引，查起来就快了。但要是连索引都救不了，那可能就得……嗯……", "是不是得加个索引？"),
])
def test_stopping_at_a_question_is_waiting(said, asked):
    assert asked in guide.awaits(said)


@pytest.mark.parametrize("said", [
    ANSWER, "查不到会怎么样？查不到就说明第一次没成功，直接重新提交。",
    "我就想，既然能调接口，那能不能帮他们省点事？就顺手做了个简单的界面，让他们先试试。",
    "是不是网络慢？我后来看了日志，发现是数据库的锁，就把事务拆小了。",
])
def test_going_on_after_a_question_is_not_waiting(said):
    assert not guide.awaits(said)


def test_what_he_wants_changed_is_not_the_question():
    waiting = guide.awaits("代码里怎么让它只跑五个呢？要是循环的话，不就一下子全发出去了吗？咱们聊得轻松一点行吗？")
    assert "只跑五个" in waiting and "轻松" not in waiting


@pytest.mark.parametrize(("asking", "question", "sorts"), [
    (guide.awaits(LOST), ASKED, ["对不对", "做法"]), (guide.awaits(MISSED), ASKED, ["对不对"]),
    ("您是想听怎么切的，还是想听怎么排序？", ASKED, ["题意"]), ("一般是怎么设计报表的？", ASKED, ["做法"]),
    ("批量的话，是要一次传很多个产品名吗？", "要做一个批量生成文案的工具，你会怎么设计？", ["题意", "对不对"]),
])
def test_what_he_may_be_asking_is_narrowed_down(asking, question, sorts):
    assert guide.sorts(asking, question) == sorts


@pytest.mark.parametrize(("said", "asks"), [
    ("我刚才说错了，应该是先写日志，再改状态。", ""), ("可能是我理解错了，我以为问的是前端。", ""), ("先写日志再改状态，我是不是理解错了？", "check"),
    ("这五十个请求怎么进来，我不太确定您想听哪方面。这种题……一般是怎么答的？", "which"),
])
def test_correcting_himself_is_not_asking_to_be_checked(said, asks):
    assert guide.read(said, ASKED).asks == asks


WHICH_ONE = "嗯，这个……我想先确认下场景。您说的‘查不到’，是指库没连上报错返回空，还是说单号对不上被过滤掉了？"
WHICH_CHANGE = "最关键的一步……是指贡献最大的那个单一改动吗？还是说包含了一系列配套的调整？因为切分和检索当时是联动调的，我想确认一下您想听的是哪个层面的。"


@pytest.mark.parametrize(("said", "only"), [
    (WHICH_ONE, True), (WHICH_CHANGE, True), ("Do you mean the timeout or the retry? I just want to make sure.", True), (ANSWER, False),
    ("断电是指整个服务器直接挂掉吗？因为如果是正常重启，我好像有做持久化到MySQL的。", False), ("我平时主要扫一眼有没有红色的报错。是看Time那一列吗？", False),
])
def test_a_turn_that_only_asks_back(said, only):
    assert guide.only_asking(said) is only


@pytest.mark.parametrize(("said", "told"), [(WHICH_ONE, "我问的是单号对不上的那种。"), (WHICH_CHANGE, "我问的是贡献最大的那一处改动。")])
async def test_asking_what_is_meant_is_not_an_answer(monkeypatch, said, told):
    """整段都在问这题指哪一种，就算说得很长、面试官听成讲得具体，也不算一次作答，更不拿来加深。"""
    out, _ = await say(setup(monkeypatch), said, {"asks": "题意", "reply": told, "line": "那种情况你怎么处理？", "clarity": "讲得具体"})
    assert out["control"] and not out["answer"] and out["followup_question"].startswith(told)
    assert out["decision"]["explain"]["kind"] == "which"


def test_asking_for_an_example_from_his_own_work_is_asking_to_be_shown():
    assert guide.read("我没管过这个。能不能拿我做的那个文案工具举个例子讲讲？", ASKED).help == "show"


# ---------------------------------------------------------------- 一定回


async def test_he_is_answered_before_anything_else(monkeypatch):
    """后端说清他在等哪一句、可能在问什么，回应放在前面说。"""
    out, sent = await say(setup(monkeypatch), LOST, {"asks": "做法", "reply": "不用特意检查，两边默认都是UTF-8，不手动转码就不会乱。",
                                                     "line": "要是导进来的文件不是这个编码，你先看哪里？", "basis_quote": "直接接收字符串"})
    assert sent[0]["listen"] and sent[0]["awaiting"] == ["对不对", "做法"] and "在等你回：“是需要在代码里加什么判断吗" in sent[0]["instruction"]
    assert out["followup_question"].startswith("不用特意检查") and out["answer"] == LOST and out["decision"]["explain"]["kind"] == "usual"


async def test_with_one_thing_it_could_be_he_need_not_say_which(monkeypatch):
    async def second(*_):
        return {"verdict": "right"}

    monkeypatch.setattr(live, "_second_look", second)
    out, sent = await say(setup(monkeypatch), MISSED, {"reply": "对，失败的分支漏了关掉转圈。", "line": "接口超时的时候，页面该显示什么？", "basis_quote": "只写了成功的时候关"})
    assert sent[0]["awaiting"] == ["对不对"]
    assert out["followup_question"].startswith("对，失败的分支漏了关掉转圈。") and out["decision"]["explain"]["kind"] == "check"


async def test_when_he_goes_on_talking_nobody_is_said_to_be_waiting(monkeypatch):
    _, sent = await say(setup(monkeypatch), "我先查单号。查不到会怎么样？查不到就说明第一次没成功，直接重新提交。", {"asks": "没有在问"})
    assert sent[0]["listen"] and "awaiting" not in sent[0]


# ---------------------------------------------------------------- 回得对，不多说


@pytest.mark.parametrize(("reply", "kept"), [
    ("对，异常分支漏了状态重置。", True), ("对，你的代码漏了状态重置。", False), ("方向对，但漏了重试这一步。", False),
])
def test_what_the_code_missed_is_not_a_fault_in_his_answer(reply, kept):
    assert (guide.without_faults(reply) == reply) is kept


@pytest.mark.parametrize(("reply", "kept"), [
    ("我问的是在代码里写个数字。比如同一时间最多五个在处理。", "我问的是在代码里写个数字。比如同一时间最多五个在处理。"),
    ("我问的是在代码里写个数字。比如先建一个容量为五的池子，再从里面取名额。", "我问的是在代码里写个数字。"),
])
def test_what_was_meant_may_come_with_an_example_but_not_the_steps(reply, kept):
    assert guide.only_which(reply) == kept


NAMED = "日志格式里要用什么变量，我真没写过。能不能直接告诉我那个变量名叫什么？"


async def test_a_name_nobody_can_check_is_not_given(monkeypatch):
    """变量名差一个字就用不了，又没法当场核对，说错不如不说。"""
    out, sent = await say(setup(monkeypatch), NAMED, {"asks": "做法", "reply": "要用读取响应头的那类变量。比如$http_sent_x_flag。这样就能记下来。", "line": "", "basis_quote": "没写过"})
    assert guide.NAME_BRIEF in sent[0]["instruction"]
    assert "$" not in out["followup_question"] and "这样就能记下来" not in out["followup_question"] and guide.NO_NAME[0] in out["followup_question"]


@pytest.mark.parametrize(("reply", "known", "same"), [
    ("用$request_id就行。", "日志里已经有$request_id了", True), ("用$request_id就行。", "日志里没有编号", False),
    ("加上--dry-run先看一遍。", "", False), ("用asyncio.Semaphore(5)控制个数。", "", True),
])
def test_only_names_he_or_the_material_gave_are_repeated(reply, known, same):
    assert (guide.without_made_up_names(reply, known) == reply) is same


async def test_whatever_he_lists_about_himself_counts(monkeypatch):
    """问他为什么想来，他列了几个方向：都算，不替他挑，也不把题换掉。"""
    said = "您是想听我结合项目里的技术难点来谈，还是更想听我对这个行业的理解？"
    out, _ = await say(setup(monkeypatch, "match"), said, {"reply": "我想听你结合技术难点来谈。说说你遇到的最大挑战是什么。", "line": ""}, question="为什么想往这边走？")
    assert out["followup_question"] == guide.ANY_OF_THEM[0] and out["control"]


@pytest.mark.parametrize(("reply", "spoken"), [
    ("都算。你先讲那次分歧是怎么来的，再讲你后来怎么想。", "都算。你先讲那次分歧是怎么来的，再讲你后来怎么想。"),
    ("岗位说明里指的是给多个业务共用的那种。", "岗位说明里指的是给多个业务共用的那种。"),
])
async def test_where_to_start_is_said_and_a_word_in_the_question_gets_a_straight_answer(monkeypatch, reply, spoken):
    said = ("您是想听冲突怎么解决的，还是更看重我后来的反思呀？" if reply.startswith("都算")
            else "您提到的‘客服平台’，是指只管售后工单的那种，还是给多个业务共用的那种？")
    out, _ = await say(setup(monkeypatch, "match"), said, {"reply": reply, "line": ""}, question="为什么想往客服平台这边走？")
    assert out["followup_question"].startswith(spoken)


async def test_he_is_invited_to_go_on_only_once(monkeypatch):
    said = "当时主要是试出来的，先设个大概的值，再压测。您是想问有没有更科学的估算方法吗？"
    out, _ = await say(setup(monkeypatch), said, {"reply": "我问的是你当时实际怎么定的。按你刚才说的调整过程讲就行。", "line": "", "basis_quote": "试出来的"})
    assert out["followup_question"] == "我问的是你当时实际怎么定的。按你刚才说的调整过程讲就行。" and out["decision"]["explain"]["back"]


def test_the_condition_is_named_plainly():
    for because, left in (("需确认是否用了多线程", "是否用了多线程"), ("需结合具体架构与幂等性判断", "具体架构与幂等性"), ("要看具体场景和幂等性要求才能定", "具体场景和幂等性要求"),
                          ("要看这个请求本身稳不稳定", "这个请求本身稳不稳定"), ("看重试次数由谁决定", "重试次数由谁决定")):
        assert guide.depends({"verdict": "unclear", "because": because}) == f"这要看条件：{left}。"


# ---------------------------------------------------------------- 只是设想的，不当成做过


@pytest.mark.parametrize(("line", "said", "plain"), [
    ("你当时是怎么定义哪些算“热点问题”的？", "并发可以通过工程手段优化，比如加缓存存下热点问题的结果。", "你会怎么定义哪些算“热点问题”？"),
    ("你当时是怎么定义哪些算“热点问题”的？", "我们把热点问题的结果存进了缓存，按前一天的次数选的，选了前一百个。", "你当时是怎么定义哪些算“热点问题”的？"),
    ("既然展示层可能重复，你当时怎么评估这对用户查工单的影响？", "我没做去重，就是直接取前几条，可能会让人觉得重复。", "既然展示层可能重复，你会怎么评估这对用户查工单的影响？"),
    ("当时你具体是怎么说服队友接受先不上监控的？", "最后也没吵起来，就是各退一步。", "当时你具体是怎么跟队友商量先不上监控的？"),
    ("你是怎么说服组长的？", "我拿两组数据说服了组长。", "你是怎么说服组长的？"),
    ("你和队友发生过哪次具体的分歧？", "限流是我写的，部署是队友弄的。", "你和队友有没有过具体的分歧？"),
    ("当时是决定先补索引还是直接改查询？", "页面慢，用户等不及。", "你会先补索引还是直接改查询？"),
    ("当时是决定先补索引还是直接改查询？", "页面慢，我们先补索引，再看效果。", "当时是决定先补索引还是直接改查询？"),
    ("如果导出到一半断了，你当时靠什么记录来判断要不要重来？", "导出是我写的，一次写完再改状态。", "如果导出到一半断了，你会靠什么记录来判断要不要重来？"),
    ("既然没加过索引，那当时发现查询变慢时，你手头能看到的具体记录是什么？", "应该是表太大了。索引没有加。", "既然没加过索引，那如果发现查询变慢，你手头能看到的具体记录是什么？"),
    ("当时发现查询变慢以后，你先看了什么？", "上线第二天我发现查询变慢，就去翻了日志。", "当时发现查询变慢以后，你先看了什么？"),
    ("你在页面上是怎么验证这个顺序是对的？", "我存完就去页面上看。", "你在页面上是怎么验证这个顺序是对的？"),
    ("脚本里是怎么自动标出这些坏行的？", "我是肉眼看的，看到不对就记下来。", "脚本里会怎么自动标出这些坏行？"),
    ("脚本里是怎么自动标出这些坏行的？", "脚本会自动标出坏行，我再复查。", "脚本里是怎么自动标出这些坏行的？"),
    ("明白了，用结果反推步骤。那当时你否掉过什么方案？", "我就把这一整段操作对应的结果当成问答对的目标。", "明白了，用结果反推步骤。那当时你有没有考虑过别的方案？"),
    ("做订单台的时候，你否掉过哪种方案？", "一开始想用分布式锁，后来放弃了。", "做订单台的时候，你否掉过哪种方案？"),
])
def test_what_he_only_meant_to_do_is_not_taken_as_done(line, said, plain):
    assert turn_rules.as_supposed(line, said) == plain


@pytest.mark.parametrize(("said", "line", "plain"), [
    ("我没太深想，当时就是想着，能不能多存几个字段，比如用户的IP地址？", "当时存这个IP主要是为了解决什么问题？", "如果存这个IP，你想解决什么问题？"),
    ("当时就是想着，能不能把提示词改得更复杂点，或者……多存几个字段，比如用户的IP地址？", "当时存这个IP主要是为了解决什么问题？", "如果存这个IP，你想解决什么问题？"),
    ("我们存了用户的IP，后来发现有人刷接口。", "当时存这个IP主要是为了解决什么问题？", "当时存这个IP主要是为了解决什么问题？"),
    ("主要靠人工核对那五十条。", "这五十条里，有没有哪道题是裁判打错了的？当时是怎么处理的？", "这五十条里，有没有哪道题是裁判打错了的？有的话，怎么处理的？"),
])
def test_an_idea_is_not_asked_about_as_if_he_had_done_it(said, line, plain):
    """“能不能存IP”只是想到，“有没有”还没答，都不能接着问当时怎么做的。"""
    assert turn_rules.as_supposed(line, said) == plain


@pytest.mark.parametrize(("said", "basis", "line", "plain"), [
    ("看有没有结束标志。如果没有的话，我就手动抛出一个异常？", "手动抛出一个异常", "在你那个小工具里，后端是怎么判断内容完不完整的？", "在你那个小工具里，后端会怎么判断内容完不完整？"),
    ("速度可以靠工程手段，比如加Redis缓存热点问题。", "加Redis缓存热点问题", "你当时是怎么定义哪些算热点的？", "你会怎么定义哪些算热点？"),
    ("我当时加了Redis缓存热点问题。", "加了Redis缓存热点问题", "你当时是怎么定义哪些算热点的？", "你当时是怎么定义哪些算热点的？"),
    ("就是统计最近几秒的请求量，如果超过阈值，就先拒绝。", "统计最近几秒的请求量", "这个窗口，你是怎么滑动的？", "这个窗口，你是怎么滑动的？"),
    ("可能需要更细的规则，比如先用正则把型号挑出来过滤？", "", "你当时怎么确定正则不会误杀别的型号？", "你会怎么确定正则不会误杀别的型号？"),
    ("我用正则过滤了一遍型号。", "", "你当时怎么确定正则不会误杀别的型号？", "你当时怎么确定正则不会误杀别的型号？"),
    ("我们参考了文档里建议的上限，然后稍微打了个折。", "", "这个折扣当时是怎么定的？", "这个折扣当时是怎么定的？"),
    ("我换了一次顺序，发现裁判偏爱前面的。", "", "发现偏差后，你当时是怎么跟同事沟通这个结论的？", "发现偏差后，有没有跟同事沟通过这个结论？有的话，你是怎么说的？"),
    ("我把对比表发给他们，跟同事讲了两遍。", "", "你当时是怎么跟同事沟通这个结论的？", "你当时是怎么跟同事沟通这个结论的？"),
])
def test_a_question_built_on_an_idea_asks_what_he_would_do(said, basis, line, plain):
    assert turn_rules.as_supposed(line, said, basis, said) == plain


@pytest.mark.parametrize(("said", "line", "plain"), [
    ("我没做过对比。", "看到这两份输出不一样，你接着怎么判断？", "假如看到这两份输出不一样，你接着怎么判断？"),
    ("我看到这两份输出不一样。", "看到这两份输出不一样，你接着怎么判断？", "看到这两份输出不一样，你接着怎么判断？"),
    ("我没做过对比。", "如果看到这两份输出不一样，你会怎么判断？", "如果看到这两份输出不一样，你会怎么判断？"),
])
def test_a_scene_the_interviewer_sets_up_is_said_to_be_supposed(said, line, plain):
    """情形是面试官现摆的，开头说一声假如，他就不会以为在讲他那个系统真出过的事。"""
    assert turn_rules.as_supposed(line, said) == plain


@pytest.mark.parametrize(("said", "line", "why"), [
    ("之前帮课题组选模型，后来做了人工核对，发现裁判有偏差。", "当时发现裁判有偏差后，你向课题组汇报时重点强调了什么？", "unsupported_premise"),
    ("我向课题组汇报过一次，讲了裁判的偏差。", "你向课题组汇报时重点强调了什么？", ""),
    ("我跑一遍历史订单，对不上的挑出来看。", "你跑历史订单时，是怎么比的？", ""),
    ("我先查单号。", "如果你向组长汇报时他不同意，你会怎么说？", ""),
    ("我先查单号。", "你调接口时，是怎么处理超时的？", "unsupported_premise"),
    ("可能需要更细的规则，比如检索前先用正则提取型号做预过滤？", "你当时离线评测时，有没有遇到因为正则没覆盖到，导致好文档被误杀的情况？", "unsupported_premise"),
    ("重排我只试过没上线，具体怎么保证……可能需要更细的规则，比如先用正则提取型号做预过滤？", "你当时离线评测时，有没有遇到因为正则没覆盖到，导致好文档被误杀的情况？", "unsupported_premise"),
    ("我当时用正则提取过型号。", "你当时离线评测时，有没有遇到因为正则没覆盖到，导致好文档被误杀的情况？", ""),
])
def test_what_the_first_half_takes_as_done_has_to_be_said_by_him(said, line, why):
    """问“你汇报时强调了什么”，前半句已经替他认定汇报过。没说过就不能这么问。"""
    assert turn_rules.unfounded(line, said, (), said) == why


# ---------------------------------------------------------------- 自我介绍里顺着说一遍，不算讲得深


@pytest.mark.parametrize(("opening", "gear"), [
    ("前端有个文本框，填好提示词发给后端，后端再传给模型的接口，返回的文字存进数据库再显示出来。", "steady"),
    ("按标题切，太长的再按句子切，前后重叠一句，不然检索出来的片段读着断掉。", "deep"),
])
def test_reciting_the_project_does_not_raise_the_level(opening, gear):
    def turn(n, stage, answer):
        return {"turn_id": f"t{n}", "session_id": "s", "stage_id": stage, "answer": answer, "next_action": "clarify", "decision": {"intent": "ask", "clarity": "clear"}}

    turns = [turn(1, "intro", "我叫小周，做过一个问答工具。"), turn(2, "intro", opening), turn(3, "knowledge", ANSWER)]
    assert tempo.state(turns, "s").gear == gear
