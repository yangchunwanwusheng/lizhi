"""复盘讲公道话：按原题评、不拿假代码说事、放到最前面的缺口先复核。问答取自一场模拟面试，材料是虚构的。"""

import json

import pytest

from proofpilot.domain.interview_timeline import answer_positions
from proofpilot.domain.reporting import interview_notes as notes
from proofpilot.domain.reporting.code_words import Sources, invented, keep_real
from proofpilot.domain.reporting.questions import bare_question
from proofpilot.domain.reporting.session_export import session_markdown
from proofpilot.domain.reporting.studio_review import practice_prompt
from tests.unit.gap_replies import checking, gap_reply

LEAD = "好，异常类型由调用方指定，我清楚了。接下来看一段代码，边看边聊。"
ORIGINAL = "看下面的`__retry_internal`。如果把判断 `not _tries` 反过来，你能举一个结果会不一样的情况吗？"
CODE = "def __retry_internal(f, tries=-1):\n    _tries = tries\n    while _tries:\n        try:\n            return f()\n        except Exception:\n            _tries -= 1\n            if not _tries:\n                raise"
DIFF = "@@ -7,2 +7,2 @@\n             _tries -= 1\n-            if not _tries:\n+            if _tries:\n                 raise"
SOLVED = "嗯，那应该是函数一直报错的时候吧，原来会重试到次数用完才抛，反过来以后第一次失败就直接抛出去了，后面的重试都不会发生。"
PLAN = {"session_id": "s", "profile": {"role": "AI应用开发工程师"}, "material": {"dossier": {}},
        "stages": [{"id": "project", "title": "源码推演",
                    "probe": {"probe_id": "p1", "path": "retry/api.py", "symbol": "__retry_internal", "before_code": CODE, "unified_diff": DIFF}},
                   {"id": "resume", "title": "项目追问"}]}


def turn(key, question, answer, asked_by, **extra):
    return {"turn_id": key, "session_id": "s", "stage_id": "project", "stage_title": "源码推演", "probe_id": "p1", "question": question,
            "answer": answer, "question_id": asked_by, "decision": {}, **extra}


def session():
    """原题问出来，他先反问一个词，给过提示后面试官换了个小问题，他没理小问题，把原题答对了。"""
    origin = {"question_id": "opening:project", "text": LEAD + ORIGINAL}
    return [
        turn("a1", LEAD + ORIGINAL, "", "opening:project", control=True, asked_only=True, control_text="jitter是什么意思？",
             decision={"intent": "clarify_question", "reply": "就是多等一点随机秒数。"}),
        turn("a2", "就是多等一点随机秒数。" + ORIGINAL, "", "a1", control=True, origin=origin,
             decision={"intent": "hint", "help": {"level": 1}, "reply": "先只看循环刚开始。"}),
        turn("a3", "先只看循环刚开始。tries传什么值时，一次都不执行？", SOLVED, "a2", origin=origin, assisted={"level": 1}),
        turn("a4", "先不看报错，tries传几不进循环？", "传0。", "a3", origin=origin),
        turn("a5", "代码里哪一行做了减一？", "except里面那句。", "a4"),
    ]


def model(seen, grades, *, notes_for=None, gaps=(), check=None):
    """回放模型：按题号给评价；gaps里的题各给一条缺口；check决定复核怎么说。"""

    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        if checking(kwargs):
            seen.append(("check", instruction, evidence))
            return check(instruction, evidence) if check else gap_reply(evidence)
        seen.append(("review", instruction, evidence))
        rows = {row["ref"]: row for block in evidence if block["source_type"] == "self_declared" for row in json.loads(block["excerpt"])}
        grade, ref = grades(rows)
        text = (notes_for or (lambda *_: {}))(ref, instruction)
        place = {"at": ref, "quote": rows[ref]["a"], "offset": 0}
        ids = [block["id"] for block in evidence]
        gap = {**place, "kind": "gap", "note": "你没说到这一步。", "practice": "把这一步写下来。", "know": "", "say": "", "variant": ""}
        return {"turns": [{**place, "grade": grade, "skill": "programming-api", "note": text.get("turn", "你讲了做法。"), "fault": "none", "premise": "",
                           "lacks": "" if grade == "clear" else text.get("lacks", rows[ref]["q"][-8:])}],
                "points": [{**gap, **text.get("gap", {})}] if ref.partition("v")[0] in gaps else [],
                "evidence_ids": ids[-1:], "retrieval_used_ids": ids, "usage": {"input_tokens": 10, "output_tokens": 5}}

    return generate


async def review(turns, generate, plan=PLAN, **extra):
    shown = notes.review_turns(turns)
    places = answer_positions(shown)
    rows = [{**t, "display_position": places[t["turn_id"]]} for t in notes.select_answers(shown, "s")]
    value = await notes.turn_feedback("m", plan, rows, "背景", generate, None, **extra)
    return value, notes.current_feedback(value, shown)


def last(rows):
    return "clear", list(rows)[0]


@pytest.mark.asyncio
async def test_answers_after_a_hint_are_graded_once_against_the_original_question():
    seen = []
    _, got = await review(session(), model(seen, last))
    # 反问那段不送审，提示前后的两次回答一起对着原题评，后面的普通追问另算一题。
    assert len(seen) == 2
    rows = [row for block in seen[0][2] if block["source_type"] == "self_declared" for row in json.loads(block["excerpt"])]
    assert [(row["ref"], row["q"], row.get("hint")) for row in rows] == [("t1v1", ORIGINAL, 1), ("t1v2", ORIGINAL, 1)]
    assert rows[0]["asked"] == "tries传什么值时，一次都不执行？" and rows[0]["a"] == SOLVED

    first, second = got["turns"]
    assert first["question"] == ORIGINAL and first["turn_ids"] == ["a3", "a4"] and first["label"] == "第1、2问"
    assert [(a["turn_id"], a["hint"]) for a in first["answers"]] == [("a3", 1), ("a4", 1)]
    assert first["assisted"]["level"] == 1 and "assisted" not in second
    assert got["conclusion"]["counts"]["clear"] == 2
    assert "其中1问是提示后答出的，不算独立答对" in got["conclusion"]["basis"]
    assert [o["hinted"] for o in notes.oral_observations(got)] == [True, False]


@pytest.mark.asyncio
async def test_old_records_and_plain_follow_ups_are_still_graded_one_by_one():
    turns = [{k: v for k, v in t.items() if k not in {"origin", "asked_only"}} for t in session()]
    _, got = await review(turns, model([], last))
    assert [row["turn_ids"] for row in got["turns"]] == [["a3"], ["a4"], ["a5"]]


@pytest.mark.asyncio
async def test_a_merged_review_is_dropped_when_one_of_its_answers_changes():
    turns = session()
    value, _ = await review(turns, model([], last))
    fixed = {**turns[3], "turn_id": "a9", "correction_of": "a4", "answer": "更正，传负数也会进。"}
    got = notes.current_feedback(value, notes.review_turns([*turns, fixed]))
    assert [row["turn_id"] for row in got["turns"]] == ["a5"]


@pytest.mark.asyncio
async def test_a_turn_that_only_asks_back_is_not_an_answer():
    asked = [turn("b1", ORIGINAL, "是随机多等一会儿吗？还是每次都固定？", "opening:project")]

    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], lambda rows: ("missing", list(rows)[0]), gaps={"t1"})(purpose, mission_id, instruction, evidence, **kwargs)
        for row in result.get("turns", ()):
            row["fault"] = "only_asked"
        return result

    _, got = await review(asked, generate)
    assert got["turns"][0]["grade"] == "void" and got["points"] == []
    # 明着问题目里的词，不用等模型指认，根本不送审。
    assert notes.select_answers(notes.review_turns([turn("b1", ORIGINAL, "jitter那个是什么意思？是随机多等一会儿吗？", "opening:project")]), "s") == []
    # 模型说他只是在问，可他明明答了，就照常评。
    _, real = await review([{**asked[0], "answer": SOLVED}], generate)
    assert real["turns"][0]["grade"] == "missing"


@pytest.mark.parametrize(("said", "reply"), [
    (LEAD + ORIGINAL, ""),
    ("就是多等一点随机秒数。" + ORIGINAL, "就是多等一点随机秒数。"),
    ("好，那往下聊。我是技术负责人，接下来聊聊你做过的项目。" + ORIGINAL, ""),
    ("好，这部分我听明白了。" + ORIGINAL, ""),
])
def test_the_title_keeps_only_the_question(said, reply):
    assert bare_question(said, reply) == ORIGINAL


@pytest.mark.parametrize("question", ["假设有这样的情况。重启后只剩一条记录，能继续吗？", "好的缓存策略应该满足哪几点？", ORIGINAL, "好，那往下聊。"])
def test_conditions_belong_to_the_question(question):
    assert bare_question(question) == question


@pytest.mark.asyncio
async def test_notes_and_practice_show_the_clean_original_question():
    turns = [{**t, "answer_position": i} for i, t in enumerate(notes.review_turns(session()), -1)]
    _, got = await review(session(), model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}))
    text = session_markdown(profile={}, turns=turns, feedback=got, review=[], corrections=[], retry_notes={}, online=True, waiting=None)
    assert f"### 1. {ORIGINAL}" in text and "提示后答出。讲了一部分" in text
    assert "这次和第1问答的是同一道题" in text
    assert practice_prompt(session()[2]).startswith(f"原题：{ORIGINAL}\n")


REAL = Sources(CODE, DIFF, ORIGINAL)


@pytest.mark.parametrize(("text", "fake"), [
    ("写下while not _tries在tries为0和1时的布尔值结果。", ["while not _tries"]),
    ("当not tries为真时退出。", ["not tries"]),
    ("想想_tries > 1时会怎样。", ["_tries > 1"]),
    ("先查retry_count再说。", ["retry_count"]),
    ("看`while _tries`和if not _tries这两句。", []),
    ("把if not _tries换成if _tries，令tries=1走一遍。", []),
    ("_tries-=1写在except里。", []),
    ("说清O(n)和P99<200ms，用Redis的SET NX。", []),
])
def test_code_must_exist_in_the_source_or_his_words(text, fake):
    assert invented(text, REAL) == fake


def test_only_the_sentence_with_made_up_code_is_removed():
    assert keep_real("先写出循环条件。再算while not _tries的结果。最后说谁抛异常。", REAL) == "先写出循环条件。最后说谁抛异常。"


FAKE = "写下while not _tries在tries为0和1时的布尔值结果。"


@pytest.mark.asyncio
@pytest.mark.parametrize("fixed", [True, False])
async def test_made_up_code_is_rewritten_once_and_never_shown(fixed):
    seen = []

    def words(ref, instruction):
        bad = "上一稿" not in instruction or not fixed
        return {"gap": {"practice": FAKE if bad else "写下while _tries在tries为0和1时的结果。", "know": "先减一。再看while not _tries。" if bad else ""}}

    _, got = await review(session()[-1:], model(seen, lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, notes_for=words))
    reviews = [row for row in seen if row[0] == "review"]
    assert len(reviews) == 2 and "while not _tries" in reviews[1][1], "只重写一次，并说清哪个写法不存在"
    point = got["points"][0]
    assert "while not" not in json.dumps(got, ensure_ascii=False)
    assert point["practice"] == ("写下while _tries在tries为0和1时的结果。" if fixed else "把这道题重新讲一遍，先直接回答题目问的，再说依据。")
    assert point["know"] == ("" if fixed else "先减一。")
    assert got["usage"]["calls"] == 3


@pytest.mark.asyncio
async def test_source_change_and_run_results_reach_the_reviewer():
    seen = []
    ran = [{"turn_id": "a3", "quote": "第一次失败就直接抛出去了", "kind": "holds", "altered": True},
           {"turn_id": "zz", "quote": "别的场的话", "kind": "holds"}]
    await review(session(), model(seen, last), ran=ran)
    given = {block["id"]: block for block in seen[0][2]}
    assert given["code"]["excerpt"] == CODE and "+            if _tries:" in given["diff"]["excerpt"]
    assert "第一次失败就直接抛出去了" in given["ran"]["excerpt"] and "别的场" not in given["ran"]["excerpt"]
    assert {given[key]["source_type"] for key in ("code", "diff", "ran")} == {"repository"}
    assert "ran" not in {block["id"] for block in seen[1][2]}, "没跑过的题不带结果"


@pytest.mark.asyncio
async def test_a_gap_he_already_covered_is_withdrawn_and_the_next_one_moves_up():
    turns = [turn(f"q{i}", f"第{i}件事你怎么做？", f"第{i}件事我先核对再重试。", f"x{i}", stage_id="resume", probe_id=None) for i in range(1, 7)]

    def check(instruction, evidence):
        rows = [row["ref"] for block in evidence for row in json.loads(block["excerpt"])]
        if "t1" in rows:
            return gap_reply(evidence, verdict="said", grade="clear", at="c2", reason="你在后面说过先核对再重试。")
        if "t2" in rows:
            return gap_reply(evidence, verdict="unfair", grade="partial", reason="题目没有问这一点。")
        return gap_reply(evidence)

    seen = []
    value, got = await review(turns, model(seen, lambda rows: ("missing", list(rows)[0]), gaps={f"t{i}" for i in range(1, 7)}, check=check))
    assert [p["turn_id"] for p in got["points"]] == ["q3", "q4", "q5"]
    assert sum(kind == "check" for kind, *_ in seen) == 5 and value["usage"]["calls"] == 6 + 5
    marks = {row["turn_id"]: row for row in got["turns"]}
    assert (marks["q1"]["grade"], marks["q1"]["note"]) == ("clear", "你在后面说过先核对再重试。")
    assert marks["q2"]["grade"] == "partial" and "你没说到" not in marks["q2"]["note"]


@pytest.mark.asyncio
async def test_a_session_never_spends_more_than_five_checks_and_says_what_is_left():
    turns = [turn(f"q{i}", f"第{i}件事你怎么做？", f"第{i}件事我先核对再重试。", f"x{i}", stage_id="resume", probe_id=None) for i in range(1, 9)]
    seen = []
    _, got = await review(turns, model(seen, lambda rows: ("partial", list(rows)[0]), gaps={f"t{i}" for i in range(1, 9)},
                                       check=lambda _, evidence: gap_reply(evidence, verdict="unfair", reason="题目没有问这一点。")))
    assert sum(kind == "check" for kind, *_ in seen) == 5
    assert got["points"] == [] and "另有3处可能要补的还没核对完，先没有列出来" in got["conclusion"]["basis"]
    assert got["conclusion"]["headline"] != "这场答得扎实，没有必须补的地方"


@pytest.mark.asyncio
async def test_a_failed_check_keeps_the_review_and_can_be_retried_alone():
    from fastapi import HTTPException

    def broken(_, evidence):
        raise HTTPException(502, "复核没有返回结果。")

    turns, partial = session()[-1:], lambda rows: ("partial", list(rows)[0])
    value, got = await review(turns, model([], partial, gaps={"t1"}, check=broken))
    assert got["points"] == [] and got["turns"][0]["grade"] == "partial"
    assert value["failures"] == [{"turns": ["a5"], "reason": "复核没有返回结果。", "check": True}]
    seen = []
    again, shown = await review(turns, model(seen, partial, gaps={"t1"}), previous=value)
    assert [kind for kind, *_ in seen] == ["check"], "讲评还在，只补查那一条"
    assert again["failures"] == [] and [p["turn_id"] for p in shown["points"]] == ["a5"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("lacks", "shown", "grade"), [("怎么调整", True, "partial"), ("上游响应变长时令牌桶调整什么", True, "partial"), ("自动计算新速率的算法", False, "clear"), ("", False, "clear")])
async def test_a_gap_must_point_at_words_in_the_question(lacks, shown, grade):
    """他答了“不会跟着变”。要列缺口，得说得出题面里哪几个字没回应，不能拿题目没问的来凑。"""
    turns = [turn("q1", "如果上游接口响应时间突然变长，你的令牌桶会怎么调整？", "放行速度不会变，它不看上游快慢。", "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, check=lambda _, evidence: gap_reply(evidence, grade="partial", lacks=lacks))
    _, got = await review(turns, generate)
    assert bool(got["points"]) is shown and got["turns"][0]["grade"] == grade


@pytest.mark.parametrize(("text", "unsure"), [
    ("放行速度不会变，它不看上游快慢。", False), ("传0一次都不会执行。", False), ("当时没做过滤。", False),
    ("这个我不会。", True), ("不会，下一题吧。", True), ("这块不太会。", True), ("不会啊", True), ("没学过。", True),
])
def test_saying_it_wont_happen_is_an_answer(text, unsure):
    assert notes.dont_know(text) is unsure


@pytest.mark.asyncio
async def test_partial_without_any_unanswered_words_counts_as_clear():
    _, got = await review(session()[-1:], model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: {"lacks": ""}))
    assert got["turns"][0]["grade"] == "clear" and got["points"] == []


# 以下问答取自第二场模拟面试，人和公司是虚构的，代码是公开仓库inflection里的函数。
IRREGULAR = "def _irregular(singular, plural):\n    if singular[0].upper() == plural[0].upper():\n        PLURALS.insert(0, (singular, plural))\n    else:\n        SINGULARS.insert(0, (plural, singular))"
FLIPPED = "看下面的`_irregular`。如果把判断 `singular[0].upper() == plural[0].upper()` 反过来，你能举一个结果会不一样的情况吗？"
STEP = "没关系，我们拆解一下。如果把这个判断反过来，对于像 'person' 和 'people' 这样首字母相同的词，代码会进入哪个分支？"
SECOND = {**PLAN, "stages": [{"id": "project", "title": "源码推演", "probe": {"probe_id": "p1", "path": "inflection.py", "symbol": "_irregular", "before_code": IRREGULAR, "unified_diff": ""}},
                             {"id": "resume", "title": "项目追问"}]}


def second():
    return [
        turn("b1", FLIPPED, "嗯……我一下子想不出来具体例子。", "opening:project"),
        turn("b2", STEP, "会走到else那边。真正会出问题的是首字母不同的词，比如cow和kine，反过来以后cow就变成cine了。", "b1"),
        turn("b3", "那如果输入是 Cow，输出会变成 Cine 还是 CINE？", "会是Cine。", "b2"),
    ]


@pytest.mark.asyncio
async def test_old_record_joins_the_easier_step_after_he_was_stuck():
    """旧记录没有记下台阶。先说想不出来、拆小之后答对，合起来算提示后答出，不能列成没答出来。"""
    seen = []
    _, got = await review(second(), model(seen, lambda rows: ("clear", list(rows)[-1]), gaps={"t1"}), plan=SECOND)
    first, after = got["turns"]
    assert first["turn_ids"] == ["b1", "b2"] and first["question"] == FLIPPED
    assert (first["grade"], first["assisted"]["level"]) == ("clear", 1) and "assisted" not in after
    assert got["points"] == [] and "其中1问是提示后答出的" in got["conclusion"]["basis"]


@pytest.mark.parametrize("question", ["没关系，这题先放下，复盘里还能接着看。你否掉过什么方案？", "那当时只去掉了标点和空格，对吗？"])
def test_moving_on_after_being_stuck_is_a_new_question(question):
    shown = notes.review_turns([second()[0], turn("b2", question, "否掉过用锁的方案。", "b1")])
    assert [row["review"]["question_id"] for row in shown] == ["b1", "b2"]


@pytest.mark.parametrize(("answer", "asked"), [
    ("你说的“这项工作”是指哪一项？是inflection这个库，还是刚才说的优化？", True),
    ("呃……微调几个字？这个“微调”具体是指什么情况呀？我不太确定您说的场景。", True),
    ("你说的随机抖动是指什么？我想先确认一下我们说的是一回事。", True),
    ("呃，“体验”具体是指哪方面啊？是速度，还是准确度？因为我不太确定在算力固定的情况下，主要是在权衡哪些东西。", True),
    ("我想确认一下，您是想听我看哪些字段？还是说更偏向于排查流程？因为这两块我看的地方不太一样。", True),
    ("这个是指并发吗？我不太清楚怎么处理。", False),
    ("是不是拿时间戳对总格子数取模？", False),
    ("可以看测试。你说的是单复数那组吗？", False),
    ("完全不一样，是指分数互不相同吗？因为当时主要看一致性，差异大可能说明题目区分度好。", False),
])
def test_old_record_recognizes_a_turn_that_only_asks(answer, asked):
    row = turn("c1", "如果让我核对这项工作的结果，你能给我看什么？", answer, "x", stage_id="resume", probe_id=None)
    assert ([t["turn_id"] for t in notes.select_answers(notes.review_turns([row]), "s")] == []) is asked


@pytest.mark.parametrize(("text", "clean"), [
    ("你说得对，这处是我说错了。我实际跑过：singular是''，并且plural是'plural1'时，结果是抛出IndexError。如果让我核对这项工作的结果，你能给我看什么？", "如果让我核对这项工作的结果，你能给我看什么？"),
    ("这两件事没关系，我先重述一下问题：如果用户提交的姓名字段是空字符串，你的接口会直接报错，还是允许写入数据库？", "如果用户提交的姓名字段是空字符串，你的接口会直接报错，还是允许写入数据库？"),
    ("不直接给指标。除了算平均分，还看过哪些统计量？", "除了算平均分，还看过哪些统计量？"),
    ("没问题。假设推理耗时2秒，会发生什么？", "假设推理耗时2秒，会发生什么？"),
    ("没关系，假设连接池只有10个连接。并发超过10时会发生什么？", "没关系，假设连接池只有10个连接。并发超过10时会发生什么？"),
])
def test_only_the_question_is_left_of_a_hand_over(text, clean):
    assert bare_question(text) == clean


@pytest.mark.asyncio
@pytest.mark.parametrize("advice", ["wrong", "ok"])
async def test_advice_that_the_code_does_not_bear_out_is_not_shown(advice):
    """拿Apple和apple当例子是错的：两边都转成大写再比，结果相等。凭空举的词去掉，推不出来的教法换掉。"""
    made_up = {"gap": {"practice": "写下singular为Apple plural为apple时正反比较的布尔值结果。", "know": "判断反过来，两个分支对调。",
                       "say": "我会举首字母不同的词，比如Apple和apple。"}}
    seen = []
    _, got = await review(second()[2:], model(seen, lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: made_up,
                                              check=lambda _, evidence: gap_reply(evidence, grade="partial", advice=advice)), plan=SECOND)
    [gap] = got["points"]
    assert "pple" not in json.dumps(gap, ensure_ascii=False) and gap["practice"].startswith("把这道题重新讲一遍")
    assert gap["know"] == ("" if advice == "wrong" else made_up["gap"]["know"])
    assert "要点：判断反过来" in next(text for kind, text, _ in seen if kind == "check")


@pytest.mark.asyncio
@pytest.mark.parametrize(("said", "left"), [
    ("你明确了校验层级和返回码，逻辑闭环。", "你明确了校验层级和返回码。"),
    ("你准确还原了正则捕获组与字符串拼接的逻辑。", "你还原了正则捕获组与字符串拼接的逻辑。"),
    ("你说得完全正确。", "这道题你讲清了。"),
    ("你给出了准确率约束下的取舍理由。", "你给出了准确率约束下的取舍理由。"),
])
async def test_praise_does_not_vouch_for_what_nobody_checked(said, left):
    async def praise(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], last, notes_for=lambda *_: {"turn": said})(purpose, mission_id, instruction, evidence, **kwargs)
        place = {key: result["turns"][0][key] for key in ("at", "quote", "offset")}
        result["points"] = [{**place, "kind": "keep", "note": said, "practice": "沿用这种讲法。", "know": "", "say": "", "variant": ""}]
        return result

    _, got = await review(second()[2:], praise, plan=SECOND)
    assert got["turns"][0]["note"] == left
    assert [p["note"] for p in got["points"]] == ([] if "完全正确" in said else [left])


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "seen", "note", "kept", "passed"), [
    ("fails", "返回blorps", "跑出来不是这样：word是'blorp'时，返回blorps。", 0, False),
    ("partial", "返回blorps", "大体是这样，不过有一种情形不一样：word是'blorp'时，返回blorps。", 1, True),
    ("fails", "PLURALS变成" + "('m[eE][nN]$', 'men')，" * 12, "", 1, True),
])
async def test_a_live_check_outranks_the_praise(kind, seen, note, kept, passed):
    """跑出来和他说的不一样就照实写，也不再夸。结果长到他没法对照的，不拿来说他错。"""
    async def praise(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], last)(purpose, mission_id, instruction, evidence, **kwargs)
        place = {key: result["turns"][0][key] for key in ("at", "quote", "offset")}
        result["points"] = [{**place, "kind": "keep", "note": "你举了例子。", "practice": "沿用。", "know": "", "say": "", "variant": ""}]
        return result

    ran = [{"turn_id": "b9", "quote": "全都没对上也是原样返回", "kind": kind, "when": ["word是'blorp'"], "observed": seen}]
    answer = "全都没对上也是原样返回，比如blorp出来还是blorp。"
    _, got = await review([turn("b9", "来了个新词不在表里，代码是怎么处理的？", answer, "x", stage_id="intro", probe_id=None)], praise, plan=SECOND, ran=ran)
    assert got["turns"][0]["note"].endswith(note or "你讲了做法。") and ("当场核对" in got["turns"][0]["note"]) is bool(note)
    assert len(got["points"]) == kept and [o["passed"] for o in notes.oral_observations(got)] == [passed]


@pytest.mark.parametrize(("text", "words"), [
    ("把singular为cow时走一遍，比如kine会变成什么。", []),
    ("写下tries为0和1时的结果。", []),
    ("写下singular为Apple时的结果。", ["singular为Apple"]),
    ("比如Apple就不行。", ["Apple"]),
])
def test_example_inputs_must_come_from_the_code_or_his_words(text, words):
    sources = Sources(IRREGULAR, "比如cow和kine，tries传多少都行。", code=True)
    assert invented(text, sources) == words and invented(text, Sources(IRREGULAR, "tries")) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("reason", "note"), [
    ("你已在c1和t3说明引用对不上就拒答，缺口不成立。", "你已在第1问和第3问说明引用对不上就拒答。"),
    ("缺口所指内容你已覆盖。", "这道题你讲清了。"),
])
async def test_withdrawal_is_explained_in_his_terms(reason, note):
    """说给本人听的话里不出现行号和内部说法。"""
    turns = [turn("d1", "你怎么防止编出处？", "拿引用回原文逐字找，找不到就拒答。", "x", stage_id="resume", probe_id=None),
             turn("d2", "谁来核对？", "我和同学。", "x", stage_id="resume", probe_id=None),
             turn("d3", "引用段落不匹配，算通过还是失败？", "主要看回答。", "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("missing" if "t3" in rows else "clear", list(rows)[0]), gaps={"t3"},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="clear", at="c1", reason=reason, lacks=""))
    _, got = await review(turns, generate)
    assert got["points"] == [] and got["turns"][-1]["note"] == note


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "shown"), [("具体数字我记不清了。", True), ("大概一半一半，推理题多些。", False)])
async def test_not_knowing_leaves_the_whole_question_open(answer, shown):
    """他明说记不清，缺的就是整道题，缺口换了说法也站得住。讲了一部分的才要对得上题面的字眼。"""
    turns = [turn("e1", "那三百道题里，事实类和推理类各占多少？", answer, "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, check=lambda _, evidence: gap_reply(evidence, grade="partial", lacks="确切数量或分布"))
    _, got = await review(turns, generate)
    assert bool(got["points"]) is shown


def test_evidence_names_are_not_shown_to_him():
    assert notes._display_text("你未从code或diff中找出这一处，status code也没说。", {}) == "你未从源码或改动中找出这一处，status code也没说。"
