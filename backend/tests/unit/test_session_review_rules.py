"""复盘结论由后端裁定：不知道要补、问错的不算、总体判断只按逐问结果计数、引文按整句。"""

import json

import pytest

from proofpilot.domain.reporting import interview_notes as notes
from proofpilot.domain.reporting.practice import attach_drills
from proofpilot.domain.reporting.session_export import session_markdown
from proofpilot.domain.reporting.studio_review import rehearsal_answers
from tests.unit.gap_replies import checking, gap_reply

PLAN = {"session_id": "s1", "profile": {"role": "后端实习生"}, "stages": [],
        "material": {"dossier": {"priority": "", "projects": [{"name": "二手书平台", "contribution": "订单扣库存"}]}}}


def turn(index, question, answer):
    return {"turn_id": f"id{index}", "session_id": "s1", "question": question, "answer": answer,
            "stage_id": "resume", "stage_title": "项目追问", "answer_position": index}


def model(marks, points):
    """按服务端返回形状回放模型的判断，原话由行号回填。"""

    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        if checking(kwargs):
            return gap_reply(evidence)
        rows = {row["ref"]: row for block in evidence for row in json.loads(block["excerpt"])}

        def located(ref):
            return {"at": ref, "quote": rows[ref]["a"], "offset": 0}

        turns = [{**located(ref), "grade": grade, "skill": "permissions-recovery", "note": "你讲了做法。",
                  "fault": fault, "premise": premise, "lacks": "" if grade == "clear" else rows[ref]["q"][-8:]}
                 for ref in rows for grade, fault, premise in [marks[int(ref[1:]) - 1]]]
        found = [{**located(ref), "kind": kind, "note": "缺依据。", "practice": "今晚跑一次。", "know": "",
                  "say": say, "variant": ""} for ref, kind, say in points if ref in rows]
        ids = [block["id"] for block in evidence]
        return {"turns": turns, "points": found, "evidence_ids": ids, "retrieval_used_ids": ids, "usage": {}}

    return generate


async def review(turns, marks, points=()):
    value = await notes.turn_feedback("m1", PLAN, turns, "背景", model(marks, points), None)
    return notes.current_feedback(value, turns)


OK = ("clear", "none", "")


def test_manual_entry_keeps_the_receipt():
    receipt = {"attempt_id": "a", "session_id": "s1", "hinted": True}
    entry = {**turn(1, "怎么处理？", ""), "control": True, "next_action": "challenge", "challenge_receipt": receipt}
    reply = {**turn(2, "还有什么没测？", "还缺并发测试。"), "parent_turn_id": "id1", "return_receipt_id": "a"}
    only, = notes.select_answers([entry, reply], "s1")
    assert only["turn_id"] == "id2" and only["challenge_receipt"] == receipt


def test_gaps_quote_the_reply():
    rows = [
        turn(1, "学生端还是觉得慢，你会去查哪一层？", "不对不对，我刚说错了，提示词是陆川调的，我那块只管派单，识别结果我是直接拿来用的。"),
        turn(2, "当时为什么选了这个做法？", "你后面是接的大模型吗，哪家的"),
        turn(3, "去重键有没有可能漏设过期？如果漏了，你怎么发现？", "上线那会儿出过一回，有个师傅请假没人改off_until，单子照样派给他，堆了一下午。后来我加了个请假入口，直接写这个字段。"),
        turn(4, "怎么防重复？", "我会用请求号防重复。对了，你们的福利怎么样？"),
        turn(5, "谁负责上线？", "更正一下，我负责上线。"),
    ]
    grades = [{"turn_id": t["turn_id"], "grade": "missing", "quote": t["answer"], "offset": 0, "note": "还有一步。"} for t in rows]
    gaps = [{**g, "kind": "gap", "checked": True} for g in grades]
    gaps[3].update(quote="你们的福利怎么样", offset=rows[3]["answer"].index("你们"))
    saved = {"session_id": "s1", "version": notes.FEEDBACK_VERSION, "turns": grades, "points": gaps}
    got = notes.current_feedback(saved, notes.review_turns(rows))
    assert [p["turn_id"] for p in got["points"]] == ["id5"]
    assert "id4" in [item["turn_id"] for item in got["turns"]]
    grades[2]["grade"] = "partial"
    gaps[2].update(quote="后来我加了个请假入口，直接写这个字段。", offset=rows[2]["answer"].index("后来"))
    assert [p["turn_id"] for p in notes.current_feedback(saved, notes.review_turns(rows))["points"]] == ["id5"]


def test_runs_cannot_borrow_quotes():
    row = turn(1, "会返回什么？", "先校验输入。")
    grade = {"turn_id": "id1", "grade": "clear", "quote": row["answer"], "offset": 0, "note": "讲到了。"}
    ran = [{"turn_id": "id1", "kind": "fails", "quote": "肯定返回零", "observed": "返回空"}]
    assert notes._against_run([grade], [], [[row]], ran) == []
    assert "肯定返回零" not in grade["note"]


def test_only_solution_help_counts():
    question = "如果这三次重试是因为师傅手机没网一直发不出去，转人工后，你打算怎么确保师傅上线时能看到这条通知？"
    turns, grades = [], []
    for i, (ask, reply) in enumerate([
        ("那双休吗？在哪儿上班？", "双休，杭州。"),
        ("你刚问的这个，我能反问一句吗，如果是你会用消息队列还是直接用数据库当队列？", "用消息队列：解耦发送与重试，数据库扛不住高频轮询和状态变更。"),
        ("你说的推送是什么意思？", "推送指主动发送消息。"),
        ("你是问哪一种通知？", "我问的是站内通知。"),
        ("你直接告诉我答案吧。", "先保存消息，上线再拉取未读记录。"),
    ]):
        given = {"help": {"level": 3}} if i == 4 else {"explain": {"kind": "usual", "source": "general"}}
        key = f"q{i}"
        turns.append({**turn(i * 2, question, ""), "control": True, "control_text": ask, "question_id": key,
                      "next_question_id": key, "decision": {**given, "reply": reply}})
        answer = {**turn(i * 2 + 1, question, "我会先把消息存下来。"), "question_id": key,
                  "assisted": {"level": 3 if i == 4 else 2}, "origin": {"question_id": key, "text": question}}
        turns.append(answer)
        grades.append({"turn_id": answer["turn_id"], "turn_ids": [answer["turn_id"]], "quote": answer["answer"],
                       "offset": 0, "assisted": answer["assisted"], "grade": "partial" if i == 4 else "clear", "note": "讲到了。"})
    shown = notes.review_turns(turns)
    got = notes.current_feedback({"session_id": "s1", "version": notes.FEEDBACK_VERSION, "turns": grades}, shown)
    assert [row["review"]["hint"] for row in shown[1::2]] == [0, 0, 0, 0, 3]
    assert [bool(row.get("assisted")) for row in got["turns"]] == [False] * 4 + [True]
    assert "其中1问是提示后答出的" in got["conclusion"]["basis"]


def test_checks_and_skips_are_ungraded():
    rows = [
        turn(1, "具体规则在任务描述里。现在能看到任务描述里的输入输出规则吗？", "看不到啊，页面上就一句话。"),
        turn(2, "题目要求处理一个列表，你能看到这些字段吗？", "还是看不到……要不这题跳过吧，咱聊下一个"),
        turn(3, "准备好了吗？", "准备好了。"),
        turn(4, "你会怎么做？", "这题先跳过吧。"),
        turn(5, "未登录的用户能看到这些字段吗？", "看不到，接口先查权限。"),
        turn(6, "重复记录怎么办？", "重复记录直接跳过，继续读下一条。"),
        turn(7, "你看到这些日志后怎么排查？", "按请求号查调用链。"),
        turn(8, "你能看到哪些风险？", "重复提交会重复扣款。"),
        turn(9, "如果去掉权限校验，你能看到这些字段吗？", "能，数据库没有行级权限。"),
    ]
    shown = notes.review_turns(rows)
    assert [t["turn_id"] for t in notes.select_answers(shown, "s1")] == ["id5", "id6", "id7", "id8", "id9"]
    old = [{"turn_id": t["turn_id"], "grade": "clear", "quote": t["answer"], "offset": 0, "note": "讲清了。"} for t in rows]
    result = notes.current_feedback({"session_id": "s1", "version": notes.FEEDBACK_VERSION, "turns": old,
                                     "points": [{**old[0], "kind": "keep"}]}, shown)
    assert result["conclusion"]["counts"]["clear"] == 5 and not result["points"]
    for index in (1, 3):
        assert notes.feedback_text(shown[index], result, online=True) == "这题跳过了。"
    assert "不计入" in notes.feedback_text(shown[0], result, online=True)


@pytest.mark.asyncio
async def test_dont_know_is_a_gap_and_never_praise():
    turns = [turn(1, "怎么防超卖？", "不知道。"), turn(2, "怎么测的？", "忘了。"), turn(3, "什么是幂等？", "这个我不太清楚。")]
    got = await review(turns, [OK, OK, OK], [("t1", "keep", ""), ("t2", "gap", "我没做过，我会先查。")])
    assert [row["grade"] for row in got["turns"]] == ["unsure"] * 3
    assert [p["kind"] for p in got["points"]] == ["gap"], "说不知道不能进答得好的地方"
    assert got["conclusion"]["level"] == "risk" and "3问没答出来" in got["conclusion"]["basis"]


def test_a_long_answer_that_mentions_forgetting_is_not_dont_know():
    assert not notes.dont_know("具体耗时我忘了，但我用两个浏览器同时下单，只有一单成功，库存没有变成负数。")


@pytest.mark.asyncio
async def test_a_question_built_on_things_never_said_does_not_count():
    turns = [turn(1, "怎么扣库存？", "用条件更新扣库存。"), turn(2, "Redis缓存怎么和数据库同步？", "这个没有。")]
    got = await review(turns, [OK, ("missing", "bad_question", "Redis缓存")], [("t2", "gap", "")])
    assert got["turns"][1]["grade"] == "void" and "Redis缓存" in got["turns"][1]["note"]
    assert got["points"] == [] and got["conclusion"]["counts"]["void"] == 1


@pytest.mark.asyncio
async def test_the_model_cannot_void_a_question_about_the_users_own_words():
    turns = [turn(1, "怎么扣库存？", "用条件更新扣库存。"), turn(2, "条件更新失败时怎么办？", "不知道。")]
    for premise in ("条件更新", "不存在于题面"):
        got = await review(turns, [OK, ("unsure", "bad_question", premise)])
        assert got["turns"][1]["grade"] == "unsure", premise


@pytest.mark.asyncio
async def test_an_answer_that_is_clear_counts_even_if_the_premise_looks_new():
    # 档案里写的是"订单扣库存"，题目换了个说法问详情页，本人照样讲清了。
    turns = [turn(1, "商品详情页的读取当时怎么处理的？", "直接查库，没加缓存，读多写少没顾上优化。")]
    got = await review(turns, [("clear", "bad_question", "商品详情页的读取")])
    assert got["turns"][0]["grade"] == "clear"


@pytest.mark.asyncio
async def test_a_question_quoting_the_user_back_counts():
    turns = [turn(1, "缓存怎么验证的？", "当时没做压测，也没验证过。"),
             turn(2, "你提到“当时没做压测”。要是现在补这一处，先做哪一步？", "先压一下下单接口。")]
    got = await review(turns, [("unsure", "none", ""), ("partial", "bad_question", "你提到“当时没做压测")])
    assert got["turns"][1]["grade"] == "partial"


@pytest.mark.asyncio
async def test_disputing_the_premise_or_only_correcting_the_role_is_not_graded():
    turns = [turn(1, "缓存你怎么设计的？", "更正一下，缓存是周宇航做的。"), turn(2, "你测过并发吗？", "我没说过测过。")]
    got = await review(turns, [("missing", "role_fix", ""), ("missing", "none", "")])
    assert [row["grade"] for row in got["turns"]] == ["void", "void"]
    assert got["conclusion"]["level"] == "none"


@pytest.mark.asyncio
async def test_overall_call_follows_the_grades():
    turns = [turn(i, "怎么做？", "我用条件更新扣库存，影响行数为零就返回已售出。") for i in range(1, 6)]
    ready = await review(turns, [OK] * 5)
    assert ready["conclusion"]["headline"] == "这场答得扎实，没有必须补的地方"
    mixed = await review(turns, [OK, OK, ("partial", "none", ""), ("partial", "none", ""), ("missing", "none", "")])
    assert mixed["conclusion"]["level"] == "close"
    assert mixed["conclusion"]["basis"] == "能评的5问里：2问讲清了，2问缺关键一步，1问没答到。"


@pytest.mark.asyncio
async def test_at_most_three_gaps_worst_first_and_quotes_are_whole_sentences():
    long = "我先用条件更新 where id=? and stock>0 扣库存，这样依靠行锁避免超卖。" * 3
    turns = [turn(i, "怎么做？", long) for i in range(1, 5)]
    marks = [("partial", "none", ""), ("partial", "none", ""), ("partial", "none", ""), ("missing", "none", "")]
    got = await review(turns, marks, [(f"t{i}", "gap", "") for i in range(1, 5)])
    assert [p["turn_id"] for p in got["points"]] == ["id4", "id1", "id2"]
    shown = got["points"][0]["excerpt"]
    assert long.startswith(shown) and shown.endswith("超卖。")


def test_drills_only_hang_on_gaps_with_a_matching_task():
    labs = {"agent-python-idempotent-deliveries": {"skill_id": "permissions-recovery", "kind": "python", "title": "原名"}}
    feedback = {"turns": [{"turn_id": "a", "skill": "permissions-recovery"}, {"turn_id": "b", "skill": "rag"}],
                "points": [{"turn_id": "a", "kind": "gap"}, {"turn_id": "b", "kind": "gap"}]}
    drills = [p["drill"] for p in attach_drills(feedback, labs)["points"]]
    assert drills == [{"id": "agent-python-idempotent-deliveries", "title": "同一个请求来两次，只处理一次"}, None]
    feedback["turns"][1]["skill"] = "permissions-recovery"
    assert attach_drills(feedback, labs)["points"][1]["drill"] is None, "同一道题只推荐一次"


def test_a_practice_answer_after_an_aside_still_counts():
    class Row:
        kind = "interview_plan"
        data = {"session_id": "s2", "material": {"rehearsal": {"turn_id": "id1", "question": "怎么扣库存？"}}}

    aside = {"turn_id": "c1", "session_id": "s2", "question": "怎么扣库存？", "control": True, "next_action": "control"}
    again = {**turn(9, "刚才问的是扣库存，你怎么做的？", "条件更新加行数判断。"), "session_id": "s2", "answer_position": 1}
    assert rehearsal_answers([Row()], [aside, again])["id1"][0]["id"] == "id9"
    moved = {**aside, "next_action": "clarify"}
    assert not rehearsal_answers([Row()], [moved, again]), "已经换了题，后面的回答不算原题的重答"


def test_export_lists_what_is_still_to_be_asked_of_the_employer():
    asked = {**turn(2, "你有什么想问的？", "实习期多久？"), "stage_id": "questions", "reply_source": "unknown"}
    text = session_markdown(profile={}, turns=[turn(1, "怎么扣库存？", "条件更新。"), asked], feedback=None, review=[],
                            corrections=[], retry_notes={}, online=False, waiting=None)
    assert "## 待向招聘方确认\n- [ ] 实习期多久？" in text


def test_a_practice_session_counts_as_a_retry_of_the_original_question():
    class Row:
        kind = "interview_plan"
        data = {"session_id": "s2", "material": {"rehearsal": {"turn_id": "id1", "question": "怎么扣库存？"}}}

    again = {**turn(9, "怎么扣库存？", "条件更新加行数判断。"), "session_id": "s2", "answer_position": 1}
    assert rehearsal_answers([Row()], [again]) == {"id1": [
        {"id": "id9", "review_turn_id": "id1", "question": "怎么扣库存？", "answer": "条件更新加行数判断。"}]}


@pytest.mark.asyncio
async def test_export_reads_like_notes_and_keeps_the_code():
    turns = [turn(1, "看下面的invoke_tool，哪里会出问题？", "不知道。")]
    got = await review(turns, [OK], [("t1", "gap", "我没看过，我会先看权限判断。")])
    text = session_markdown(
        profile={"role": "后端实习生"}, turns=turns, feedback=got, corrections=[], retry_notes={}, online=True,
        waiting=None, review=[{"turn_id": "id1", "source_diff": "def invoke_tool():\n    pass", "answers": [],
                               "attempts": []}])
    assert "def invoke_tool():" in text and "可以这样说：我没看过" in text and "## 今晚先补" in text
    assert "id1" not in text and "permissions-recovery" not in text


@pytest.mark.asyncio
async def test_a_stated_hypothetical_is_not_a_false_premise():
    turns = [turn(1, "怎么扣库存？", "用条件更新扣库存。"), turn(2, "假设有这样的情况。重启后只剩一条记录，能继续吗？", "不知道。"),
             turn(3, "如果缓存服务挂了，你怎么办？", "不知道。")]
    got = await review(turns, [OK, ("unsure", "bad_question", "重启后只剩一条记录"), ("unsure", "bad_question", "缓存服务")])
    assert [row["grade"] for row in got["turns"]] == ["clear", "unsure", "unsure"]


def test_a_fixed_bank_question_cannot_be_voided():
    question = "把团队做的部分先放下，你独立交付的东西有哪些？"
    item = {"fault": "bad_question", "premise": "把团队做的部分先放下"}
    assert notes._void_reason(item, turn(1, question, "订单模块。"), "") is None


def test_no_invented_experience_for_an_unanswered_question():
    base = {"turn_id": "id1", "kind": "gap", "say": "我在项目中对比过两个方案。"}
    answers = {"id1": turn(1, "做过什么取舍？", "忘了。")}
    for said, kept in (("我在项目中对比过两个方案。", ""), ("我会先说当时能选的两种做法。", "我会先说当时能选的两种做法。")):
        item = {"turn_id": "id1", "grade": "unsure", "note": "你忘了。", "fault": "none", "premise": ""}
        _, points = notes._rule([item], [{**base, "say": said}], answers, {"id1": ""})
        assert points[0]["say"] == kept


@pytest.mark.parametrize(("say", "made_up"), [
    ("我会说明是数据库写入瓶颈限制了并发处理方案。", True),
    ("我会讲清楚是支付接口的限流决定了用任务表。", True),
    ("我会讲清楚哪条限制最要紧。", False),
    ("我独立交付了检索和引用校验，包含完整的单元测试。", True),
    ("我会选择按时间窗口计数，因为最省事，且由我主导落地。", True),
    ("我会分享一个具体案例，比如某次多格式兼容导致的解析错误。", True),
    ("我在订单模块里放弃了部分实时性，采用了异步对账方案。", True),
    ("我做的是检索和引用校验，自测的题是一起出的。", False),
    ("我会先查任务表里那条记录的状态，再决定要不要重试。", False),
    ("我的理解是会出现重复写入，要靠唯一索引挡住。", False),
    ("我会先说当时能选的两种做法，再说为什么选了这种。", False),
    ("我会补充说明并发写入可能让两份结果互相覆盖。", False),
])
def test_a_suggested_line_never_puts_experience_in_his_mouth(say, made_up):
    said = "我做检索和引用校验，另外两个同学做页面。自测的题是一起出的。退款请求先写进任务表，失败了按次数重试。"
    assert notes.invents(say, said) is made_up


@pytest.mark.asyncio
async def test_a_made_up_suggestion_is_left_out_of_the_review():
    turns = [turn(1, "当时哪一条限制最影响你的方案？", "先把退款请求写进一张任务表，后台一条条处理，失败了按次数重试。")]
    for said, kept in (("我会说明是数据库写入瓶颈限制了并发处理方案。", ""), ("我会先说后台一条条处理，再说为什么这样选。", "我会先说后台一条条处理，再说为什么这样选。")):
        got = await review(turns, [("partial", "none", "")], [("t1", "gap", said)])
        assert [p["say"] for p in got["points"]] == [kept]


def test_dont_know_skipped_by_the_room_still_counts_as_an_answer():
    skipped = {"turn_id": "c1", "session_id": "s1", "control": True, "engine": "openjiuwen", "stage_id": "resume",
               "control_text": "不知道。", "decision": {"intent": "pivot"}}
    pressed = {**skipped, "turn_id": "c2", "engine": "control", "control_text": ""}
    asked = {**skipped, "turn_id": "c3", "control_text": "实习地点在哪里？", "decision": {"intent": "ask_employer"}}
    switch = {**skipped, "turn_id": "c4", "control_text": "换一个话题吧。"}
    seen = notes.with_declined([skipped, pressed, asked, switch])
    assert [(t["control"], t.get("answer")) for t in seen] == [(False, "不知道。"), (True, None), (True, None), (True, None)]
    assert skipped["control"] is True, "现场记录不改"


def test_interview_practicals_keep_their_label_and_follow_the_answered_handback():
    receipt = {"attempt_id": "a1", "mode": "code", "question": "去重怎么写？"}
    turns = [{**turn(1, "怎么验证？", "跑两次。"), "challenge_receipt": receipt},
             {**turn(2, "这份代码还缺什么？", "补并发。"), "return_receipt_id": "a1"}]
    review = [{"turn_id": "id1", "answers": [], "attempts": [
        {"id": "a1", "title": "去重题", "passed_count": 2, "total_count": 3},
        {"id": "a2", "title": "事后练习", "entry_source": "report", "passed_count": 1, "total_count": 1}]}]
    text = session_markdown(profile={}, turns=turns, feedback=None, review=review, corrections=[],
                            retry_notes={}, online=True, waiting=None)
    first, second = text.split("### 第")[1:]
    assert "面试实战 · 独立编程：去重题" in second and "面试实战" not in first
    assert "实战提交：事后练习" in first
