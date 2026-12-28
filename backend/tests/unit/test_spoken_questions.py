"""用本场的材料和原话核对最后要说的每一句。"""

import pytest

from proofpilot.domain import guide, interview_dialogue, premises, tempo, turn_rules
from tests.unit.test_guide_turns import ANSWER, ASKED, hinted, say, setup
from tests.unit.test_premises import checked


@pytest.mark.parametrize(("line", "said"), [
    ("这个key里除了单号还放什么？", "我按单号生成去重键。"),
    ("这个key怎么跟订单对应？", "我直接把单号当键。"),
    ("这类case怎么分组？", "先把失败的用例挑出来。"),
    ("你会在哪一步加日志？", "我会先定位出错的那一步。"),
    ("你拿什么证明当时收到的是同一笔请求？", "我先核对两次收到的单号。"),
    ("这条SQL怎么查？", "我先看是不是哪条SQL慢了。"),
    ("如果你让接口返回“部分成功”，前端显示什么？", "有的内容可能还没加载好。"),
])
def test_aliases_need_context(line, said):
    assert not turn_rules.unfounded(line, said, said=said)


@pytest.mark.parametrize(("line", "said"), [
    ("你的key怎么存？", "我只管页面。"),
    ("你的key怎么存？", "关键是把页面画好。"),
    ("这条SQL你怎么改的？", "我没写SQL。"),
    ("如果你说的“部分成功”需要重试呢？", "我只管页面。"),
    ("你会在你上线的那套系统里加日志吗？", "我没上线过。"),
    ("你会在刚才说过的缓存里写什么？", "我没说过。"),
    ("如果你让接口返回“成功”，那你之前用的“成功码”是什么？", "没有。"),
    ("你向客户汇报时看了什么？", "我整理了表格。"),
])
def test_reject_unknown_facts(line, said):
    assert turn_rules.unfounded(line, said, said=said) or premises.doubtful(line)


@pytest.mark.parametrize("line", [
    "你是怎么发现这条坏数据没被纠正的？",
    "在你之前的项目里，哪一步会先触发这个等待？",
    "当时是怎么判断这个风险大小的？",
    "你当时是怎么确认这个边界突刺真的会影响你们服务的？",
    "你当时怎么保证这个裁判模型自己没有偏见？",
    "你当时把提示词存在哪里了？",
    "你最近一次跟队友看法不同，你当时怎么说的？",
    "你当时怎么向客户解释这次延期的？",
    "你们之前删掉的那批记录后来找回来了吗？",
    "你把服务迁到新机房后，怎么核对账目？",
    "你们已经做过的那次演练，哪一步出了错？",
    "既然你调低了阈值，有没有收到投诉？",
    "你建了副本以后，有没有考虑过读写延迟？",
    "在你之前的项目里，发现过的坏数据都修好了吗？",
    "查到这条记录，你当时做过哪些检查？",
])
async def test_block_invented_history(monkeypatch, line):
    for check in (None, {"premise": "他亲手处理过这件事", "ask": line},
                  {"premise": "他亲手处理过这件事", "ask": "如果碰到这种事，你会先做什么？"}):
        checked(monkeypatch, check)
        out = {"followup_question": line, "next_step": line, "decision": {}}
        await premises.settle(out, [(ASKED, ANSWER)], "负责订单提交。")
        assert line not in out["followup_question"] and out["next_step"] == out["followup_question"]
        assert out["decision"]["held_back"][0]["line"] == line


@pytest.mark.parametrize("line", [
    "你之前的项目里有没有等待环节？",
    "你当时有遇到过请求重复的情况吗？",
    "你上次有碰到过这种情况没有？",
    "你们的项目里有过重复提交没有？",
    "查到这条记录，接着你会怎么做？",
    "查到这条记录，接着怎么判断？",
    "查到了同一笔订单，接着该查哪里？",
])
async def test_allow_open_questions(monkeypatch, line):
    checked(monkeypatch, {"premise": "他处理过这件事"})
    out = {"followup_question": line, "decision": {}}
    await premises.settle(out, [(ASKED, ANSWER)], "订单项目。")
    assert out["followup_question"] == line and "held_back" not in out["decision"]


async def test_verify_leading_claims(monkeypatch):
    line = "你说过提交前先查缓存里的单号，有没有碰到单号过期的情况？"
    checked(monkeypatch, {"premise": "他碰到过单号过期"})
    for answer in (ANSWER, "我只负责页面。", "我没有提交前先查缓存里的单号。"):
        out = {"followup_question": line, "decision": {}}
        await premises.settle(out, [(ASKED, answer)], "")
        assert (out["followup_question"] == line) == (answer == ANSWER)


@pytest.mark.parametrize("line", [
    "如果看板加载失败，你会先查什么？",
    "假设师傅已经满负荷了，你会怎么分配？",
    "要是两位师傅一起接单，谁能拿到这笔单？",
])
def test_allow_project_scenarios(line):
    answer = "我先统计目前手上的任务数量，然后用一个固定上限来做判断。"
    assert not turn_rules.carried(line, {"看板", "师傅"}, answer)
    assert turn_rules.carried("你当时怎么给师傅分配的？", {"师傅"}, answer)
    assert turn_rules.unfounded(line, answer, {"看板", "师傅"}) == "other_project"


async def test_recheck_swapped_actions(monkeypatch):
    line = "如果短信发送超时，你会先查什么？"
    out, sent = await say(setup(monkeypatch), ANSWER, {"interaction": "wait", "line": line, "basis_quote": "这句话没说过"})
    assert out["answer"] == ANSWER and out["followup_question"] == line
    assert len(sent) == 1 and not out["decision"].get("basis_quote")


@pytest.mark.parametrize(("before", "after"), [
    ("如果支付超时，你会继续等还是转人工？", "如果退款失败，你会继续等还是转人工？"),
    ("给订单编号，你会怎么设计这套规则？", "给发票编号，你会怎么设计这套规则？"),
    ("如果请求超时3秒，你会继续等还是转人工？", "如果请求超时30秒，你会继续等还是转人工？"),
    ("如果查到记录，接下来怎么处理这笔订单？", "如果没查到记录，接下来怎么处理这笔订单？"),
    ("如果缓存失效，你会怎么恢复这笔交易？", "如果数据库失效，你会怎么恢复这笔交易？"),
    ("如果超时3秒。你会继续等还是转人工？", "如果超时5秒。你会继续等还是转人工？"),
])
def test_allow_new_conditions(before, after):
    assert not turn_rules.same_core(after, [before])
    assert turn_rules.same_core("换个角度说，" + before, [before])


SLOW = "接口突然变慢，只能加一处记录，你会加在哪儿？"
OLD = "发现一批错题，你怎么分清是数据的问题，还是模型的问题？"


def test_count_seventy_percent():
    old = "甲乙丙丁戊己庚辛壬癸子？"
    assert turn_rules.same_core("甲乙丙丁戊己庚辛丑寅卯？还有别的问题吗？", [old])
    assert not turn_rules.same_core("甲乙丙丁戊己庚辰丑寅卯？", [old])
    assert turn_rules.same_core("刚才那题，" + OLD, ["先说一个例子。" + OLD + "再说一个呢？"])
    assert turn_rules.same_core("真要重试吗？", ["真要重试吗？"])
    assert turn_rules.same_core("你会先看看哪里？", ["你会先看哪里？"])
    assert turn_rules.same_core("那如果只能加一处记录，你把它放在哪一步？", ["只能加一处记录，你把它放在哪一步？"])
    assert not turn_rules.same_core("条件从大于改成大于等于，你会先检查哪些边界值？", ["条件从大于改成小于，你会先检查哪些边界值？"])
    assert not turn_rules.same_core("退款结果还没回来，你会继续等还是转人工？", ["支付结果还没回来，你会继续等还是转人工？"])
    assert turn_rules.same_core("订单的接口突然变慢，只能加一处记录，你会加在哪儿？", [SLOW])


async def test_pace_keeps_the_unanswered_probe(monkeypatch):
    plan, pace = setup(monkeypatch)
    pace["probes"] = {"pending": {"board_id": "b", "type": "slip"}}
    out, sent = await say((plan, pace), "来点难的", question=OLD + SLOW)
    assert not sent and out["decision"]["pace"] == "harder"
    assert out["next_step"] == out["followup_question"] == OLD + SLOW


async def test_check_the_final_wording(monkeypatch):
    old = "如果请求超时3秒，你会继续等还是转人工？"
    new = old.replace("3秒", "30秒")
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": new}, question=old)
    assert len(sent) == 1 and out["followup_question"] == new
    old = "只加一处记录，你会加在哪个环节？"
    full = "先把请求的路径梳理一遍。我们已经聊过返回时间。" + old
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": full}, question=old)
    assert len(sent) == 1 and old not in out["followup_question"]
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": SLOW + SLOW})
    assert out["followup_question"] == SLOW and len(sent) == 1


@pytest.mark.parametrize("line", [
    "先看一个别的细节。你会核对哪两个数？" + SLOW,
    "先说清原因。" + SLOW + "然后怎么验证？",
    "好，那换一个话题。发现一批错题，你怎么分清是数据的问题还是模型的问题呢？",
])
async def test_compare_each_question(monkeypatch, line):
    turns = [hinted(1, "我们先聊聊别的。" + SLOW + OLD, stage_id="intro", next_action="control")]
    turns += [hinted(i, "先歇一下。", stage_id="intro", next_action="control") for i in range(2, 13)]
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": line}, turns=turns)
    assert "加一处记录" not in out["followup_question"] and "一批错题" not in out["followup_question"]
    assert out["followup_question"] == out["next_step"] and len(sent) == 1


async def test_skip_used_fallbacks(monkeypatch):
    turns = []
    for i in range(4):
        out, _ = await say(setup(monkeypatch), "呃……", {"line": ""}, turns=turns)
        line = out["followup_question"]
        assert "？" in line and not turn_rules.same_core(line, [row["followup_question"] for row in turns])
        assert out["decision"]["help"]["level"] and not out.get("answer")
        turns.append(hinted(i + 1, line, next_action="control"))


async def test_allow_changed_handbacks(monkeypatch):
    old = "如果请求超时3秒，你会继续等还是转人工？"
    new = old.replace("3秒", "30秒")
    past = hinted(1, old)
    for line in (old, new):
        out, _ = await say(setup(monkeypatch), "超时一般怎么处理？", {"reply": "请求超时后，可以按时间上限决定是否继续等。", "line": line},
                           turns=[past], question=old)
        assert (line in out["followup_question"]) is (line == new)
        assert out["decision"]["explain"]["kind"] == "usual"


@pytest.mark.parametrize(("stage", "answer", "draft"), [
    ("resume", ANSWER, {"line": "你生产环境中那次故障怎么恢复的？"}),
    ("knowledge", ANSWER, {"line": "先听听你的想法。"}),
    ("resume", "来点提示。", {"line": "", "reply": "先看订单有没有扣款记录。"}),
    ("resume", "嗯……", {"line": ""}),
])
async def test_rotate_by_session(monkeypatch, stage, answer, draft):
    lines = []
    for sid in ("s1", "s2"):
        ctx = setup(monkeypatch, stage)
        ctx[0]["session_id"] = sid
        out, _ = await say(ctx, answer, draft, draft)
        lines.append(out["followup_question"])
    assert lines[0] != lines[1]


async def test_vary_rewrites(monkeypatch):
    asked = []
    for thing in ("他保证过运营会去点请假入口", "他核对过单号", "他联系过供应商", "他写过单元测试"):
        checked(monkeypatch, {"premise": thing})
        out = {"followup_question": "你当时是怎么做的？", "decision": {}}
        await premises.settle(out, [], "", asked)
        line = out["followup_question"]
        assert "没有的话" not in line and "你保证过" not in line
        assert not turn_rules.same_core(line, asked)
        asked.append(line)
    assert len({s[:4] for s in asked}) == 4


@pytest.mark.parametrize("empty", ["提示是让你假设查到记录，或者现在会怎么做。", "两种都可以，挑你最熟的那种说。", "你先想想看。"])
async def test_narrow_vague_hints(monkeypatch, empty):
    out, sent = await say(setup(monkeypatch), "能给点提示吗？", {"reply": empty, "line": "只看这一步，你会怎么做？"})
    assert out["followup_question"] == guide.NARROWED[0][0]
    assert len(sent) == 1 and out["decision"]["help"]["level"] == guide.NARROW
    out, sent = await say(setup(monkeypatch), "你说说该咋办", {"reply": empty, "line": ""})
    assert len(sent) == 1 and out["followup_question"] == guide.NARROWED[0][0]
    assert out["decision"]["help"]["level"] == guide.NARROW


async def test_remove_script_notes(monkeypatch):
    assert guide.honest("reply=先看时间。line接着他说的往下问。line=要是要是超时呢？") == "先看时间。要是超时呢？"
    assert guide.honest("先看一下pipeline的输出。") == "先看一下pipeline的输出。"
    assert guide.honest("但还差一处line就问那处。line留空。reply只回他的原话。") == ""
    line = "如果回调丢了，轮询怎么保证状态是最新的？"
    out, sent = await say(setup(monkeypatch), ANSWER, {"line": "line=" + line})
    assert out["followup_question"] == line and len(sent) == 1
    out, _ = await say(setup(monkeypatch), "给点提示。", {
        "reply": "先看订单号。但还差一处，line就问那处。line接着他说的插入数据那步，问前端怎么传。",
        "line": "line=如果如果查到同一个订单号，你会直接返回吗？"})
    assert out["followup_question"] == out["next_step"] == "先看订单号。如果查到同一个订单号，你会直接返回吗？"
    assert out["decision"]["reply"] == "先看订单号。"
    out, _ = await say(setup(monkeypatch), ANSWER + "咱们聊得随意一点。", {"line": "行，那咱们就轻松点聊。缓存清空以后，单号还在吗？"})
    assert out["followup_question"] == guide.STYLED["easy"][0] + "缓存清空以后，单号还在吗？"


async def test_keep_concrete_clues(monkeypatch):
    reply = "两种都可以。先看订单号有没有变。"
    out, _ = await say(setup(monkeypatch), "给点提示。", {"reply": reply, "line": "第二次请求的单号不变，能不能直接扣款？"})
    assert out["followup_question"].startswith("先看订单号有没有变。")
    assert out["decision"]["help"]["level"] == guide.NARROW
    out, _ = await say(setup(monkeypatch), "给点提示。", {"reply": "先想想，看看你会怎么做。", "line": "你有什么想法吗？"})
    assert out["followup_question"] == guide.NARROWED[0][0]


@pytest.mark.parametrize(("question", "jd", "company", "facts", "missing"), [
    ("双休吗？有五险一金吗？", "周末双休。", "", ["周末双休"], ["五险一金"]),
    ("加班多吗？年假几天？", "加班可调休。", "年假有十天。", ["加班可调休", "年假有十天"], []),
    ("薪资和福利怎么样？", "薪资面议。", "", ["薪资面议"], ["福利"]),
    ("双休吗？在哪儿上班？", "负责订单系统。", "办公地点在杭州。", ["杭州"], ["双休"]),
    ("上班地点在哪？有五险一金吗？", "负责订单系统。", "", [], ["上班地点", "五险一金"]),
    ("一般是双休还是单休？", "负责订单系统。", "", [], ["双休"]),
    ("加班和年假呢？", "负责订单系统。", "带薪年假五天。", ["带薪年假五天"], ["加班"]),
    ("有导师带吗？有没有双休？", "入职安排导师带教。", "", ["导师带教"], ["双休"]),
    ("你们团队多大？有五险一金吗？", "五险一金。", "", ["五险一金"], ["团队"]),
    ("团队有多少人？实习生有导师带吗？", "入职有导师带教。", "", ["导师带教"], ["团队"]),
    ("这个岗位有转正机会吗？加班多不多？", "表现优秀可转正。", "", ["表现优秀可转正"], ["加班"]),
    ("一般在哪儿上班，薪资多少？", "月薪8000元。", "工作地点：长沙。", ["长沙", "8000"], []),
    ("薪资多少？有五险一金吗？", "熟悉五险一金政策，负责薪资核算系统开发。", "", [], ["薪资", "五险一金"]),
])
async def test_verify_each_benefit(monkeypatch, question, jd, company, facts, missing):
    assert guide.read(question).asks == "employer" and "ask_employer" in turn_rules.exchanges(question)
    ctx = setup(monkeypatch)
    ctx[0]["profile"]["jd"] = jd
    ctx[0]["material"]["dossier"]["company_context"] = company
    reply = "岗位说明里写了，周末双休，有五险一金和免费午餐。"
    out, _ = await say(ctx, question, {"reply": reply, "line": "", "asks": "一般怎么做"})
    assert out["control"] and out["decision"]["explain"] == {"kind": "employer", "source": "material" if facts else "none"}
    assert "help" not in out["decision"]
    result = {"next_action": "answer", "employer_quote": jd, "employer_reply": reply, "evidence_ids": ["role"]}
    interview_dialogue._employer_answer(result, jd, False, question, company)
    for text in (out["followup_question"], result["next_step"]):
        assert all(fact in text for fact in facts) and "免费午餐" not in text
        assert all(key in text and "没写" in text for key in missing)


async def test_keep_answers_before_asides(monkeypatch):
    answer = ANSWER + "对了，双休和五险一金有吗？"
    out, _ = await say(setup(monkeypatch), answer, {"asks": "一般怎么做", "reply": "岗位说明写了五险一金和双休。"})
    assert out["answer"] == answer and out["decision"]["explain"] == {"kind": "employer", "source": "none"}
    assert "双休" in out["followup_question"] and "五险一金" in out["followup_question"] and "没写" in out["followup_question"]
    assert guide.read("我做了加班审批流程，难点是年假折算。").asks == ""
    assert not guide.read("我调慢了同步频率，慢一点，但是结果更准。").pace
    assert guide.read("上班地点在哪儿").asks == "employer"
    assert guide.read("福利一般有哪些").asks == "employer"
    assert guide.read("双休和五险一金都有吗").asks == "employer"
    out, _ = await say(setup(monkeypatch), "你们实习生有人带吗？", {
        "reply": "岗位说明里写了，实习生会有一名导师带教，五险一金和双休在岗位说明里也写了。"})
    assert "导师带教" in out["followup_question"] and "五险一金" not in out["followup_question"]


@pytest.mark.parametrize(("request_text", "pace", "gear"), [
    ("来点难的", "harder", "deep"), ("太简单了", "harder", "deep"),
    ("慢一点", "slower", "slow"), ("一个一个来", "slower", "slow"),
])
async def test_change_pace_at_once(monkeypatch, request_text, pace, gear):
    answer = f"我会先查缓存里的单号，{request_text}，查到就返回上次的结果。"
    out, sent = await say(setup(monkeypatch), answer, {"line": "如果缓存没有命中，你会先做什么？接下来又怎么办？"})
    assert out["answer"] == answer and not out.get("control") and out["decision"]["pace"] == pace
    assert len(sent) == 1 and tempo.guidance(gear) in sent[0]["instruction"]
    assert request_text not in guide.read(answer).said and guide.read(request_text).pace == pace
    if pace == "slower":
        assert out["followup_question"].count("？") == 1
    assert not guide.read("我把流程简化了，难点是去掉重复操作。").pace
