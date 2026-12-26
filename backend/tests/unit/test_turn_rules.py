"""面试间一轮问答：实答不被吞、追问有出处、问够了就换、要换就换。"""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from proofpilot.domain import live_dialogue as live
from proofpilot.domain import turn_rules
from proofpilot.domain.reporting.session_export import session_markdown

LOCK = ("扣库存我用的是乐观锁。商品表里加了一个版本号字段，下单时先读库存和版本号，更新的时候带上版本号做条件，"
        "影响行数是0就说明别人先改过了，这时重试。库存以MySQL为准，不缓存库存。")
RAG = "我先把课程资料按章节切块，每块大概500字，用向量模型转成向量存进Chroma，提问时召回前5块。评测是我自己挑了30个问题人工看。"
ANSWERS = [
    LOCK,
    RAG,
    "是的，只有人工看。",
    "召回不对的时候我会打印出召回的5块看一下，多数是切块把一个定义从中间切开了，我就改成按标题切。",
    "首页列表一次渲染两千条会卡，我改成了虚拟列表，只渲染可视区域上下各十条，图片用懒加载。",
    "消费者处理完才提交位点，所以宕机重启会重复消费，我在落库时用业务主键做唯一约束，重复的直接忽略。",
    "训练分类模型时正负样本大概一比二十，我看的是召回和精确率，对少数类做了加权。",
    "灰度发布时我先切一台机器，盯五分钟错误率和接口耗时，没问题再全量，数据库只加字段不删字段。",
    "两端都改过同一条记录时我按字段比较更新时间，同一字段冲突就保留两份让用户自己选。",
    "我们团队用的是MySQL，我负责的表加了联合索引，慢查询从两秒降到一百毫秒。",
    "评测是我自己挑了30个问题人工看。",
    "后来发现一个问题，重试会重复扣减。",
    "我把定长切块换成按标题切。",
]


@pytest.mark.parametrize("answer", ANSWERS)
def test_substantive_answer_has_no_control_reading(answer):
    assert turn_rules.exchanges(answer) == frozenset()


@pytest.mark.parametrize("text,kind", [
    ("这题我已经答过三遍了，能换一题吗？", "topic"),
    ("换个方向吧", "topic"),
    ("I'm not sure what you're asking there. Could you rephrase the question?", "rephrase"),
    ("Sorry about that. Could we move to another topic?", "topic"),
    ("你问的是哪个项目？", "scope"),
    ("我没听懂，能换个说法吗？", "rephrase"),
    ("想问一下，你们团队平时会做线上的检索效果评测吗？", "ask_employer"),
    ("让我想一下", "wait"),
    ("这个我要更正一下，库存扣减不是我做的，是队友周宇航负责的，我只做了订单状态流转。", "role"),
    ("我没说测过，你为什么默认？", "amend"),
    ("能不能再说一遍题目？", "repeat"),
])
def test_explicit_controls_are_still_recognised(text, kind):
    assert kind in turn_rules.exchanges(text)


@pytest.mark.parametrize("text,only", [
    ("换一题", True), ("这题我已经答过三遍了，能换一题吗？", True), ("这个我不太熟，换一个吧。", True), ("嗯，聊点别的吧。", True),
    ("Can we go to another topic?", True), ("Next question, please.", True),
    ("用的唯一键，下一题吧。", False), ("我们用了Redis，换一个问题吧。", False), ("学生答完一题，进入下一题。", False),
    ("If it fails, move to another topic.", False), ("We publish it to a different topic.", False),
])
def test_only_a_bare_request_switches_without_asking_the_model(text, only):
    assert turn_rules.only_wants_change(text) is only


@pytest.mark.parametrize("line,spoken,reason", [
    ("Redis里的库存缓存怎么跟数据库保持同步？", LOCK, "unsupported_premise"),
    ("让你觉得需要把库存从Redis移回数据库？", LOCK, "unsupported_premise"),
    ("你的库存缓存多久刷新一次？", LOCK, "reversed_premise"),
    ("你为什么不缓存库存？", LOCK, ""),
    ("如果加一层Redis缓存，库存以谁为准？", LOCK, ""),
    ("版本号冲突后重试几次？", LOCK, ""),
    ("你做过压测吗？有没有做过压测？", LOCK, ""),
    ("你提到“分库分表”，为什么？", LOCK, "invented_quote"),
])
def test_stated_facts_need_a_source(line, spoken, reason):
    assert turn_rules.unfounded(line, spoken) == reason


@pytest.mark.parametrize("line,said,heard_wrong", [
    ("既然钱没退成，你拿什么依据去改这个状态？", "那就改成“已退款”，告诉用户钱退了，不再发第二次退款。", True),
    ("既然消息没发出去，用户看到什么？", "消息已经发了，只是确认没回来。", True),
    ("既然没有中间状态，那扣库存和写订单怎么保证同时成功？", "其实我没做“待确认”这种中间状态，下单要么成功落库，要么直接失败。", False),
    ("既然没看分值分布，调权重时怎么判断？", "能看到。不过当时主要看排序结果有没有变对，没太深究分值。", False),
    ("既然第一次没写进去，重试时怎么办？", "第一次没写成，第二次写进去了。", False),
    ("钱没退成的时候，用户会看到什么？", "钱退了就改成“已退款”。", False),
])
def test_what_he_said_was_done_is_not_heard_as_undone(line, said, heard_wrong):
    """只拦“既然没做成”和他刚说的“做成了”正好相反的。问没做成时会怎样，是在问另一种情形。"""
    assert (turn_rules.unfounded(line, said, said=said) == "turned_around") is heard_wrong


@pytest.mark.parametrize("line,exchange,known", [
    ("你是怎么保证重复点击退款时只退一笔的？", ("岗位很看重防止重复操作，你做的退款工具是怎么保证两个人同时点也只退一次钱的？", "给退款单号加了唯一索引。第二个人点，写不进去，就直接看第一笔的结果。"), True),
    ("说到智能客服订单助手，当时哪一条限制最影响你的方案？", ("在智能客服订单助手里，你做过哪项重要取舍？", "重复点击只退一笔，我连着点了两次，数据库里只有一条。"), False),
    ("如果退款接口超时了，你怎么知道钱退没退出去？", ("你做的退款工具是怎么保证两个人同时点也只退一次钱的？", "给退款单号加了唯一索引。"), False),
    ("为什么？", ("为什么用唯一索引？", "因为数据库能保证只写进去一条。"), False),
    ("How do you keep a refund from being issued twice?", ("How do you keep a refund from going out twice?", "A unique index on the refund id."), False),
])
def test_a_reworded_question_he_has_answered_counts_as_covered(line, exchange, known):
    """两句话字面不太像，但问的那几样他都讲过了。英文先不这样判。"""
    assert turn_rules.covered(line, [exchange]) is known


def test_other_project_facts_are_rejected():
    assert turn_rules.unfounded("你看的是最终库存数吗？", RAG, {"库存"}) == "other_project"


PROJECTS = [
    {"name": "校园二手书交易平台", "contribution": "我负责后端订单模块：下单、库存扣减和订单状态流转接口。", "stack": "Python、MySQL",
     "result": "", "quote": ""},
    {"name": "课程资料问答助手", "contribution": "个人项目。我做了文档切块、向量检索和问答接口，并人工评测过30个问题。",
     "stack": "Python、RAG、Chroma", "result": "", "quote": ""},
]


def room(monkeypatch, stage_id="resume"):
    monkeypatch.setattr(live, "get_settings", lambda: SimpleNamespace(jiuwen_configured=True))
    stages = [{"id": stage_id, "title": "项目经历", "minutes": 20, "host": "技术面试官", "project_id": "", "opening": "做过哪项取舍？"},
              {"id": "questions", "title": "反问", "minutes": 5, "host": "面试官", "opening": "你有什么想问我的？"}]
    plan = {"session_id": "s", "stages": stages, "live": {"kind": "full"}, "interaction_policy": "host-v4",
            "profile": {"role": "开发", "company": "", "jd": "做检索评测", "goal": ""},
            "material": {"claim": "", "dossier": {"projects": PROJECTS, "jd": "", "company": "", "skills": [], "education": ""}}}
    catalog = live.interview_catalog.catalog_for(plan, (), "s")
    stages[0]["project_id"] = catalog.projects[0].project_id
    pace = dict(index=0, elapsed=60, budget_seconds=1200, spent_seconds=60)
    return plan, stages[0], pace, catalog


async def say(ctx, answer, rows=(), reply=None, question="做过哪项取舍？"):
    plan, stage, pace, _ = ctx
    seen = {}

    async def generate(purpose, mission, instruction, evidence, **kwargs):
        seen.update(kwargs, instruction=instruction)
        actions = [c["action"] for c in kwargs["candidates"]]
        base = {"action": "observe" if "observe" in actions else actions[0], "line": "版本号冲突后重试几次？",
                "basis_quote": "版本号", "evidence_ids": ["reply"], "engine": "test"}
        return {**base, **(reply or {})}

    body = SimpleNamespace(answer=answer, oral_only=False, correction_of=None, interaction_mode="text")
    out = await live.respond("m", plan, stage, list(rows), question, body, pace, rows[-1] if rows else None, generate)
    return out, seen


@pytest.mark.parametrize("claimed", ["ask_employer", "topic", "rephrase", "amend", "decline"])
async def test_model_cannot_turn_an_answer_into_a_control(monkeypatch, claimed):
    out, seen = await say(room(monkeypatch), LOCK, reply={"interaction": claimed, "line": "这项安排需要核实。"})
    assert out["answer"] == LOCK and not out.get("control")
    assert "allowed_exchanges" not in seen and "interpret_exchange" not in seen
    assert "这项安排" not in out["followup_question"]


@pytest.mark.parametrize("line,quote,reason", [
    ("Redis里的库存缓存怎么跟数据库同步？", "版本号", "unsupported_premise"),
    ("版本号冲突后重试几次？", "", "unverified_quote"),
    ("版本号冲突后重试几次？", "我压测过一万次", "unverified_quote"),
])
async def test_unverified_follow_up_is_replaced_by_one_built_on_the_answer(monkeypatch, line, quote, reason):
    out, _ = await say(room(monkeypatch), LOCK, reply={"line": line, "basis_quote": quote})
    assert out["decision"]["wording_reason"] == reason
    asked = out["followup_question"]
    assert asked != line and "Redis" not in asked
    # 接着他讲的那件事问，不把原话念回去。依据留在记录里，复盘时查得到。
    basis = out["decision"]["basis_quote"]
    assert basis in LOCK and basis not in asked and not re.search("[“”「」]", asked)


def answered(ctx, count):
    project = ctx[3].projects[0].project_id
    return [dict(turn_id=str(i), session_id="s", stage_id="resume", question=f"第{i}问怎么处理？", answer="我会重试。",
                 next_action="clarify", decision={"intent": "ask", "wording": "stage_prompt", "project_id": project})
            for i in range(count)]


@pytest.mark.parametrize("count,answer", [(3, LOCK), (1, "这块没有别的补充了。")])
async def test_point_is_closed_after_enough_follow_ups(monkeypatch, count, answer):
    ctx = room(monkeypatch)
    out, seen = await say(ctx, answer, rows=answered(ctx, count), reply={"action": "pivot", "line": "版本号冲突后重试几次？"})
    assert [c["action"] for c in seen["candidates"] if c["action"] in {"observe", "counterexample", "tradeoff"}] == []
    assert out["decision"]["new_point"]


@pytest.mark.parametrize("text", ["这题我已经答过三遍了，能换一题吗？", "换一题", "换个方向吧"])
async def test_requested_change_is_done_without_the_model(monkeypatch, text):
    out, seen = await say(room(monkeypatch), text, question="版本号冲突后重试几次？")
    assert not seen and out["control"] and out["control_text"] == text
    assert out["decision"]["intent"] == "pivot" and "版本号" not in out["followup_question"]


async def test_naming_another_project_switches_to_it(monkeypatch):
    ctx = room(monkeypatch)
    out, seen = await say(ctx, "能不能问问我的课程资料问答助手？岗位要求里写了检索效果评测")
    assert not seen and "课程资料问答助手" in out["followup_question"]
    assert out["decision"]["project_switch"]["project_id"] == ctx[3].projects[1].project_id


async def test_answer_about_another_project_moves_the_follow_up_there(monkeypatch):
    ctx = room(monkeypatch)
    out, seen = await say(ctx, RAG, reply={"line": "你看的是最终库存数吗？", "basis_quote": "人工看"})
    assert "课程资料问答助手" in seen["instruction"]
    assert out["decision"]["project_id"] == ctx[3].projects[1].project_id
    assert out["decision"]["wording_reason"] == "other_project" and "库存" not in out["followup_question"]


async def test_chitchat_is_pulled_back_without_counting(monkeypatch):
    out, seen = await say(room(monkeypatch), "说起来我最近迷上打羽毛球了，杀球特别爽。")
    assert not seen and out["control"] and "关系" not in out["followup_question"] and "回到刚才的问题：" in out["followup_question"]


async def test_premise_challenge_voids_the_question(monkeypatch):
    ctx = room(monkeypatch)
    out, _ = await say(ctx, "我没说测过，你为什么默认？", rows=answered(ctx, 1),
                       reply={"interaction": "amend", "line": "那你测出了什么？"})
    assert out["control"] and "不算数" in out["followup_question"] and "测" not in out["followup_question"]


async def test_closing_remark_without_a_question_is_replaced(monkeypatch):
    ctx = room(monkeypatch)
    out, _ = await say(ctx, "这块没有别的补充了。", reply={"action": "pivot", "line": "好，那这部分先到这。"})
    assert out["decision"]["wording_reason"] == "no_question" and out["followup_question"].endswith("？")


def test_asking_how_it_was_found_presupposes_it_happened():
    said = "任务重复跑的话可能加两遍，我还没处理。"
    assert turn_rules.unfounded("你当时是怎么发现它会加两遍的？", said, said=said) == "unsupported_premise"
    seen = "我看日志发现它加了两遍。"
    assert turn_rules.unfounded("你是怎么发现的？", seen, said=seen) == ""


@pytest.mark.parametrize("line", ["刚才问的是下单接口，你讲的是版本号。是想先聊这个吗？",
                                  "这部分清楚了。要接着聊订单模块，还是换个方向？"])
async def test_steering_is_not_handed_back_to_the_candidate(monkeypatch, line):
    out, _ = await say(room(monkeypatch), LOCK, reply={"line": line, "basis_quote": "版本号"})
    assert out["decision"]["wording_reason"] == "handback" and "想先聊" not in out["followup_question"]


@pytest.mark.parametrize(("line", "kept"), [
    ("刚才问的是取舍，你介绍的是流程。当时有没有考虑过别的方案？", "当时有没有考虑过别的方案？"),
    ("好，那换个场景。这时候你会用什么数据来跑通整个流程？", "你会用什么数据来跑通整个流程？"),
    ("换个场景，要是两个人同时点了提交，你怎么处理？", "要是两个人同时点了提交，你怎么处理？"),
    ("刚才问的是取舍，比如为什么选五段？", "为什么选五段？"),
])
async def test_pointing_out_he_strayed_is_dropped_without_asking_again(monkeypatch, line, kept):
    out, calls = await say(room(monkeypatch), LOCK, reply={"line": line, "basis_quote": "版本号"})
    assert out["followup_question"].endswith(kept) and "刚才问的是" not in out["followup_question"]
    assert out["decision"].get("wording_reason") != "handback"


def test_a_shortened_quote_is_not_an_invented_one():
    said = "提问的时候取最像的五段交给大模型，还没验证过效果。"
    assert turn_rules.unfounded("定“取五段”时，想过别的数量吗？", said, said=said) == ""
    assert turn_rules.unfounded("你说“验证效果”，看的是什么？", said, said=said) == "invented_quote"
    assert turn_rules.unfounded("你说“取十段”，为什么？", said, said=said) == "invented_quote"


def test_a_name_made_up_for_a_scene_is_not_a_quote():
    said = "写成功了才算完成，写到一半的当没做过。"
    assert turn_rules.unfounded("假设程序在保存“步骤三”的结果时断电了，重启后你先查什么？", said, said=said) == ""
    assert turn_rules.unfounded("如果你说的“步骤三”没存上，怎么办？", said, said=said) == "invented_quote"
    assert turn_rules.unfounded("代码里的“步骤三”，如果没存上怎么办？", said, said=said) == "invented_quote"


async def test_saying_it_is_finished_forces_a_new_point(monkeypatch):
    ctx = room(monkeypatch)
    out, _ = await say(ctx, "版本号那块我说完了。", reply={"action": "pivot", "line": "当时读到的库存数是多少？"})
    assert out["decision"]["wording_reason"] == "closed_point" and "库存数" not in out["followup_question"]


async def test_reverse_question_is_not_a_project_request(monkeypatch):
    out, _ = await say(room(monkeypatch), "想问一下，你们团队平时会做线上的检索效果评测吗？",
                       reply={"interaction": "ask_employer", "line": "这项安排需要核实。"})
    assert not out["decision"].get("project_switch") and out["control"]


async def test_short_premise_challenge_is_never_scored_as_an_answer(monkeypatch):
    ctx = room(monkeypatch)
    out, _ = await say(ctx, "我没说测过，你为什么默认？", rows=answered(ctx, 1), reply={"interaction": "answer"})
    assert out["control"] and "不算数" in out["followup_question"]


async def test_stated_reassignment_updates_ownership(monkeypatch):
    text = "这个我要更正一下，库存扣减不是我做的，是队友周宇航负责的，我只做了订单状态流转。"
    out, _ = await say(room(monkeypatch), text, reply={"interaction": "answer"})
    assert out["control"] and out["decision"]["project_switch"]["responsibility"] == text


async def test_reverse_question_is_not_scored(monkeypatch):
    out, _ = await say(room(monkeypatch), "想问一下，你们团队平时会做线上的检索效果评测吗？", reply={"interaction": "answer"})
    assert out["control"] and out["decision"]["intent"] == "ask_employer"


async def test_voided_question_is_replaced_for_the_next_answer(monkeypatch):
    ctx = room(monkeypatch)
    out, _ = await say(ctx, "我没说测过，你为什么默认？", rows=answered(ctx, 1), reply={"interaction": "answer"})
    row = dict(out, session_id="s", turn_id="9")
    assert live.active_records([row], "s") == [row]
    again, _ = await say(ctx, "换一题", rows=[row], question=out["followup_question"])
    assert again["followup_question"].split("。")[-1] != out["followup_question"].split("。")[-1]


# 复盘走查的几场对话里被记成“向招聘方提问”“澄清题意”“指哪个项目”的原话。
SWALLOWED = json.loads((Path(__file__).parents[1] / "fixtures" / "swallowed_answers.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("answer", SWALLOWED["answers"])
async def test_recorded_misread_answers_stay_answers(monkeypatch, answer):
    for claimed in ("ask_employer", "rephrase", "scope", "repeat", "decline", "topic"):
        out, _ = await say(room(monkeypatch), answer, reply={"interaction": claimed, "line": "版本号冲突后重试几次？"})
        assert out["answer"] == answer and not out.get("control"), claimed


@pytest.mark.parametrize("question", SWALLOWED["asked_back"])
async def test_recorded_reverse_questions_are_still_recognised(monkeypatch, question):
    out, _ = await say(room(monkeypatch), question, reply={"interaction": "answer"})
    assert out["control"] and out["decision"]["intent"] == "ask_employer"


async def test_requested_change_also_works_during_self_introduction(monkeypatch):
    out, seen = await say(room(monkeypatch, "intro"), "换一题", question="做个自我介绍吧。")
    assert not seen and out["control"] and out["decision"]["intent"] == "pivot"


async def test_requested_change_leaves_a_source_code_question(monkeypatch):
    # 源码题只有一段代码，换题就得离开这一环节。
    ctx = room(monkeypatch)
    ctx[1]["probe"] = {"probe_id": "p", "path": "a.py", "unified_diff": "+x"}
    out, seen = await say(ctx, "这题我已经答过三遍了，能换一题吗？", question="传0会抛什么？")
    assert not seen and out["move_to"] == "questions" and out["followup_question"] == "好，那往下聊。你有什么想问我的？"


MQ = "消息消费这块，消费者处理完才提交位点，所以宕机重启会重复消费，我在落库时用业务主键做唯一约束，重复的直接忽略。"


async def test_project_nouns_are_not_attached_to_another_piece_of_work(monkeypatch):
    out, _ = await say(room(monkeypatch), MQ, reply={"line": "被忽略的那次，订单状态当时是什么？", "basis_quote": "重复的直接忽略"})
    assert out["decision"]["wording_reason"] == "carried_term" and "订单" not in out["followup_question"]


def test_fallback_wording_does_not_repeat_within_a_session():
    asked = []
    for answer in (LOCK, RAG, MQ, ANSWERS[4], ANSWERS[6]):
        line, clause = turn_rules.grounded_question(answer, asked)
        assert clause in answer and clause not in line
        asked.append(line)
    assert len(set(asked)) == 5


@pytest.mark.parametrize("claimed", ["answer", "rephrase", "scope", "topic"])
async def test_reverse_question_wins_over_any_other_reading(monkeypatch, claimed):
    out, _ = await say(room(monkeypatch), SWALLOWED["asked_back"][1], reply={"interaction": claimed})
    assert out["decision"]["intent"] == "ask_employer"


async def test_interviewer_does_not_claim_to_have_misheard(monkeypatch):
    out, _ = await say(room(monkeypatch), LOCK, reply={"line": "抱歉没听清，版本号是做什么的？", "basis_quote": "版本号"})
    assert out["decision"]["wording_reason"] == "misheard" and "没听清" not in out["followup_question"]


def test_a_risk_not_yet_seen_is_not_asked_as_an_incident():
    said = "用户连点两次可能生成两个订单，现在只靠前端置灰。"
    assert turn_rules.unfounded("当时真遇到重复下单时，你查的是哪张表？", said, said=said) == "unsupported_premise"


async def test_rejected_line_does_not_end_a_source_question_early(monkeypatch):
    ctx = room(monkeypatch)
    ctx[1]["probe"] = {"probe_id": "p", "path": "a.py", "unified_diff": "+x"}
    ctx[0]["stages"].pop()
    ctx[0]["material"] = {**(ctx[0].get("material") or {}), "scan_id": "s"}
    out, _ = await say(ctx, LOCK, reply={"action": "pivot", "line": "好，那这部分先到这。"})
    assert out["next_action"] != "finish" and "版本号" in out["followup_question"] + LOCK and out["followup_question"].endswith("？")


def test_a_failure_already_handled_is_not_a_gap():
    assert not turn_rules.exposed_gaps(MQ)
    assert turn_rules.exposed_gaps("下单接口没做幂等，连点两次可能会重复下单。")


@pytest.mark.parametrize("said", [
    "我负责缺陷检测的后处理，把相邻的框合并成一个。", "漏检率从百分之五降到了百分之二，主要靠补难例样本。",
    "我写了手动标注的快捷键，标一张图省两秒。", "风险评分用逻辑回归，特征是我挑的。", "限流用的漏桶算法，桶的大小按压测结果定。",
    "排序放在临时表里做，数据量大的时候也能跑完。", "表单缺省值由后端下发，我这边只负责渲染。", "我手动触发一次重试，确认幂等键生效。",
    "偶尔点击的用户我单独建了一个分桶，不混进活跃用户。", "前一条消息还没处理完，后一条就先在队列里排着。",
    "重复的请求会丢掉，只留第一次的结果。", "一开始没考虑并发扣减，后来加了行锁才对上。", "没加锁是因为写库的只有一个进程。",
    "上线两个月没有问题，对账每天都是平的。",
])
def test_names_and_solved_problems_are_not_called_a_gap(said):
    """“你自己也说到那儿还有个缺口”是在替他认错，他没认过就不能这么说。"""
    assert not turn_rules.exposed_gaps(said)
    line, _ = turn_rules.grounded_question(said, [])
    assert line and "缺口" not in line


@pytest.mark.parametrize("said", [
    "失败的消息我们还没处理，先放着。", "重试只靠前端按钮，后端没有做兜底。", "这个方案有个问题，断电的时候会丢数据。",
    "目前只能靠人工对账，第二天才知道。", "监控这块还缺一个延迟告警。", "网络抖动的时候偶尔会超时，原因没查到。",
])
def test_what_he_admits_is_still_followed_up(said):
    assert turn_rules.exposed_gaps(said)
    assert "缺口" in turn_rules.grounded_question(said, [])[0]


PAUSES = ["我先讲一下架构，等等。", "这个方案我再想想。", "先说第一步，再想一下。", "嗯，等会。", "等等，我还没想好。",
          "扣库存我用的是乐观锁，更新时带版本号做条件，影响行数是0就说明别人先改过了。等等。"]
NOT_PAUSES = ["我们等会儿会重试", "再想想它的缺点，主要有两个", "等一下游服务返回再写库", "日志里记了请求号、耗时等等。",
              "超时以后让请求等会儿。"]


@pytest.mark.parametrize("answer", PAUSES)
async def test_trailing_pause_holds_the_question(monkeypatch, answer):
    out, seen = await say(room(monkeypatch), answer, reply={"interaction": "answer"})
    assert not seen and out["next_action"] == "wait" and out["control_text"] == answer


@pytest.mark.parametrize(("answer", "said"), [
    ("我先讲一下架构，等等。", "我先讲一下架构，"), ("先说第一步，再想一下。", "先说第一步，"), (PAUSES[-1], PAUSES[-1][:-3]),
    ("召回用的是BM25加向量检索让我想一下", "召回用的是BM25加向量检索"), ("这个方案我再想想。", ""), ("嗯，等会。", ""), ("等等，我还没想好。", ""),
])
async def test_the_half_already_said_is_kept_for_the_rest(monkeypatch, answer, said):
    """真人面试官会记得前半句。放回去接着说，合起来才是一段回答。"""
    out, _ = await say(room(monkeypatch), answer, reply={"interaction": "answer"})
    assert out["next_action"] == "wait" and out["decision"].get("unfinished", "") == said


@pytest.mark.parametrize("answer", ["等等。", "等会儿再说。", "再想想。", "我还没想好。"])
def test_bare_thinking_words_allow_waiting(answer):
    assert "wait" in turn_rules.exchanges(answer)


@pytest.mark.parametrize("answer", NOT_PAUSES)
def test_thinking_words_inside_an_answer_are_not_a_pause(answer):
    assert "wait" not in turn_rules.exchanges(answer) and not turn_rules.trailing_pause(answer)


REPEATS = ["能不能再描述一下刚才的题目。", "再说一遍问题", "不好意思，我没听清，能再说一下题目吗？", "麻烦您重复一下问题。",
           "刚才的题目可以再说一遍吗？", "请再读一遍原题"]
NOT_REPEATS = ["我再描述一下刚才的方案", "我再说一下问题出在哪，是版本号没带上。", "超时以后让客户端再说一遍请求号。",
               "再描述一下题目里的场景：两个请求同时扣库存，我会先比版本号。"]


@pytest.mark.parametrize("answer", REPEATS)
async def test_asking_for_the_question_again_does_not_move_on(monkeypatch, answer):
    out, seen = await say(room(monkeypatch), answer, reply={"interaction": "answer"})
    assert not seen and out["control"] and out["followup_question"] == "做过哪项取舍？"
    assert out["decision"]["intent"] == "repeat" and "repeat" in turn_rules.exchanges(answer)


@pytest.mark.parametrize("answer", NOT_REPEATS)
def test_retelling_your_own_work_is_still_an_answer(answer):
    assert not turn_rules.asks_repeat(answer)


SUPPLEMENTS = ["上一问我补充一下。如果第一个请求在算分类的途中进程挂了，重启后会重新算。", "刚才那题再补一点，索引我后来改成了联合索引。",
               "嗯，上一个问题我想补充两句：超时时间我设的是三秒。", "对了，我补充一下上一题，重试上限是三次。"]
NOT_SUPPLEMENTS = ["上一题我们补充了唯一索引，所以不会重复。", "上一问里补充索引那部分，其实是队友做的。", "我补充一下，重试时要校验内容。",
                   "刚才那题我补充过了，这题我的做法是先比版本号。", "上一问我补充一下。", "先查缓存。上一问我补充一下，超时是三秒。"]


@pytest.mark.parametrize("answer", SUPPLEMENTS)
async def test_supplement_goes_to_the_previous_question(monkeypatch, answer):
    ctx = room(monkeypatch)
    rows = answered(ctx, 1)
    out, seen = await say(ctx, answer, rows=rows, reply={"interaction": "answer"}, question="两个请求同时扣库存会怎样？")
    assert not seen and out["control"] and out["next_action"] == "control"
    assert out["decision"]["supplement_of"] == rows[-1]["turn_id"] and out["control_text"] == answer
    assert out["answer"] == "" and out["followup_question"].endswith("现在这题：两个请求同时扣库存会怎样？")


@pytest.mark.parametrize("answer", NOT_SUPPLEMENTS)
def test_unclear_supplements_stay_ordinary_answers(answer):
    assert not turn_rules.supplements_previous(answer)


async def test_first_question_has_nothing_to_supplement(monkeypatch):
    out, _ = await say(room(monkeypatch), SUPPLEMENTS[0])
    assert "supplement_of" not in out["decision"]


def test_exported_notes_show_the_supplement_under_its_question():
    turns = [
        {"turn_id": "a", "question": "怎么去重？", "answer": "用请求号。", "answer_position": 1, "stage_id": "knowledge"},
        {"turn_id": "b", "control": True, "control_text": "上一问我补充一下，请求号存三天。", "next_action": "control",
         "decision": {"supplement_of": "a"}, "stage_id": "knowledge"},
        {"turn_id": "c", "question": "怎么回滚？", "answer": "切回旧版本。", "answer_position": 2, "stage_id": "knowledge"},
    ]
    text = session_markdown(profile={}, turns=turns, feedback=None, review=[], corrections=[], retry_notes={},
                            online=False, waiting=False)
    first, second = text.split("### 第2问")
    assert "后来补充：" in first and "请求号存三天" in first and "请求号存三天" not in second
