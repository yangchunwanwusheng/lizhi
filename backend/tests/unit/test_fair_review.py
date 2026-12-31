"""复盘讲公道话：按原题评、不拿假代码说事、放到最前面的缺口先复核。问答取自一场模拟面试，材料是虚构的。"""

import json

import pytest

from proofpilot.domain.interview_timeline import answer_positions
from proofpilot.domain.reporting import interview_notes as notes
from proofpilot.domain.reporting import questions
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
    # 没跑过的结果不当成会了，也不当成不会；另一题照旧。
    assert first["unrun"] and [o["hinted"] for o in notes.oral_observations(got)] == [False]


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


def test_export_titles_keep_the_question_before_a_hint():
    turns = [{**t, "answer_position": i} for i, t in enumerate(questions.with_questions(session()), -1)]
    text = session_markdown(profile={}, turns=turns, feedback=None, review=[], corrections=[], retry_notes={}, online=False, waiting=None)
    titles = [line for line in text.splitlines() if line.startswith("### 第")]
    assert titles[:2] == [f"### 第{i}问 · {ORIGINAL}" for i in (1, 2)]
    assert "提示" in text and "tries传什么值时，一次都不执行？" in text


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
            return gap_reply(evidence, verdict="said", grade="clear", at="t1", by="先核对再重试")
        if "t2" in rows:
            return gap_reply(evidence, verdict="unfair", grade="partial", reason="题目没有问这一点。")
        return gap_reply(evidence)

    seen = []
    value, got = await review(turns, model(seen, lambda rows: ("missing", list(rows)[0]), gaps={f"t{i}" for i in range(1, 7)}, check=check))
    assert [p["turn_id"] for p in got["points"]] == ["q3", "q4", "q5"]
    assert sum(kind == "check" for kind, *_ in seen) == 5 and value["usage"]["calls"] == 6 + 5
    marks = {row["turn_id"]: row for row in got["turns"]}
    assert (marks["q1"]["grade"], marks["q1"]["note"], marks["q1"]["withdrawn"]) == ("clear", "你说到了：“先核对再重试”。", True)
    # 说题目没问、却引不出他回应的哪一句：不许撤，降成还可以补一句，评级照旧。
    assert marks["q2"]["grade"] == "missing" and "withdrawn" not in marks["q2"] and marks["q2"]["more"].startswith("题目问的是“")


@pytest.mark.asyncio
async def test_one_go_has_a_limit_says_what_is_left_and_the_rest_can_be_picked_up():
    turns = [turn(f"q{i}", f"第{i}件事你怎么做？", f"第{i}件事我先核对再重试。", f"x{i}", stage_id="resume", probe_id=None) for i in range(1, 12)]
    seen, partial, every = [], lambda rows: ("partial", list(rows)[0]), {f"t{i}" for i in range(1, 12)}
    value, got = await review(turns, model(seen, partial, gaps=every, check=lambda _, evidence: gap_reply(evidence, verdict="unfair", reason="题目没有问这一点。")))
    assert sum(kind == "check" for kind, *_ in seen) == 8
    assert got["points"] == [] and "另有3处可能要补的还没核对完，先没有列出来" in got["conclusion"]["basis"]
    assert got["conclusion"]["headline"] != "这场答得扎实，没有必须补的地方"
    assert got["failures"] == [{"turns": ["q9", "q10", "q11"], "reason": "一次只核对最要紧的几处", "check": True}] and value["failures"] == []
    assert "另有几处可能要补的还没核对完，先没有列出来：一次只核对最要紧的几处" in notes.feedback_markdown(got, []) and "没有生成讲评" not in "".join(notes.feedback_markdown(got, []))
    seen.clear()
    _, more = await review(turns, model(seen, partial, gaps=every), previous=value)
    assert [kind for kind, *_ in seen] == ["check"] * 3, "补做只接着核对剩下的，不重评"
    assert [p["turn_id"] for p in more["points"]] == ["q9", "q10", "q11"] and more["failures"] == []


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
@pytest.mark.parametrize(("first", "need", "shown", "grade", "more"), [
    ("怎么调整", "怎么调整", True, "partial", False),
    ("怎么调整", "上游响应变长时令牌桶调整什么", True, "partial", False),
    ("怎么调整", "自动计算新速率的算法", False, "partial", True),
    ("动态反馈机制", "自动计算新速率的算法", False, "clear", False),
])
async def test_a_gap_must_point_at_words_in_the_question(first, need, shown, grade, more):
    """他答了“不会跟着变”。要列缺口，得说得出题面里哪几个字没回应，不能拿题目没问的来凑。"""
    turns = [turn("q1", "如果上游接口响应时间突然变长，你的令牌桶会怎么调整？", "放行速度不会变，它不看上游快慢。", "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: {"lacks": first},
                     check=lambda _, evidence: gap_reply(evidence, grade="partial", need=need))
    _, got = await review(turns, generate)
    assert bool(got["points"]) is shown and got["turns"][0]["grade"] == grade
    assert got["turns"][0].get("more") == ("题目还问到“怎么调整”，再补一句就更完整了。" if more else None)


@pytest.mark.parametrize(("text", "unsure"), [
    ("放行速度不会变，它不看上游快慢。", False), ("传0一次都不会执行。", False), ("当时没做过滤。", False),
    ("这个我不会。", True), ("不会，下一题吧。", True), ("这块不太会。", True), ("不会啊", True), ("没学过。", True),
])
def test_saying_it_wont_happen_is_an_answer(text, unsure):
    assert notes.dont_know(text) is unsure


@pytest.mark.asyncio
@pytest.mark.parametrize("gaps", [set(), {"t1"}])
async def test_partial_without_any_unanswered_words_counts_as_clear(gaps):
    """讲评和复核都说不出题面里哪几个字没回应，就不能说他只讲了一部分。"""
    _, got = await review(session()[-1:], model([], lambda rows: ("partial", list(rows)[0]), gaps=gaps, notes_for=lambda *_: {"lacks": ""},
                                                check=lambda _, evidence: gap_reply(evidence, grade="partial", need="")))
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


def test_a_hinted_question_does_not_swallow_the_answer_before_it():
    """题号就是问出它的那一轮。要过提示的题，不能把上一题的回答算成它的第一次回答。"""
    asked, here = "退款工具靠什么拦住重复点击？", {"stage_id": "resume", "probe_id": None}
    rows = [
        turn("d1", "先请你做个自我介绍。", "我写了退款工具的重试。", "opening:resume", **here),
        turn("d2", asked, "", "d1", control=True, decision={"intent": "hint", "help": {"level": 1}}, **here),
        turn("d3", "这两次请求里，什么一定一样？", "退款单号一样，先查它。", "d2", origin={"question_id": "d1", "text": asked}, assisted={"level": 1}, **here),
        turn("d4", "单号要是换了呢？", "那就拦不住，还要再比金额和时间。", "d3", **here),
    ]
    groups = questions.by_question(notes.select_answers(notes.review_turns(rows), "s"))
    assert [([row["turn_id"] for row in group], questions.of(group[0])["question"], questions.of(group[-1])["hint"]) for group in groups] == [
        (["d1"], "先请你做个自我介绍。", 0), (["d3"], asked, 1), (["d4"], "单号要是换了呢？", 0)]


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
    ("fails", "返回blorps", "当场跑过，结果不是这样：word是'blorp'时，返回blorps。", 0, False),
    ("partial", "返回blorps", "当场跑过，结果大体是这样，有一种情形不一样：word是'blorp'时，返回blorps。", 1, True),
    ("fails", "PLURALS变成" + "('m[eE][nN]$', 'men')，" * 12, "当场跑过，结果和说的不一样，见当场核对。", 0, False),
    ("unsure", "", "这句没能用代码核对。", 0, True),
    ("holds", "", "当场跑过，结果在试过的输入上与这句话相符。", 1, True),
])
async def test_a_live_check_outranks_the_praise(kind, seen, note, kept, passed):
    """真说错了才照实写、不再夸；特殊情形不算错；没核对出来的不夸也不判。结果太长就指路，不整段贴。"""
    async def praise(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], last)(purpose, mission_id, instruction, evidence, **kwargs)
        place = {key: result["turns"][0][key] for key in ("at", "quote", "offset")}
        result["points"] = [{**place, "kind": "keep", "note": "你举了例子。", "practice": "沿用。", "know": "", "say": "", "variant": ""}]
        return result

    ran = [{"turn_id": "b9", "quote": "全都没对上也是原样返回", "kind": kind, "when": ["word是'blorp'"], "observed": seen}]
    answer = "全都没对上也是原样返回，比如blorp出来还是blorp。"
    _, got = await review([turn("b9", "来了个新词不在表里，代码是怎么处理的？", answer, "x", stage_id="intro", probe_id=None)], praise, plan=SECOND, ran=ran)
    assert got["turns"][0]["note"] == f"你讲了做法。你说的“全都没对上也是原样返回”，{note}"
    assert "m[eE]" not in got["turns"][0]["note"] and got["turns"][0]["grade"] == "clear"
    assert sum(p["kind"] == "keep" for p in got["points"]) == kept and [o["passed"] for o in notes.oral_observations(got)] == [passed]


@pytest.mark.parametrize(("text", "words"), [
    ("把singular为cow时走一遍，比如kine会变成什么。", []),
    ("写下tries为0和1时的结果。", []),
    ("写下singular为Apple时的结果。", ["singular为Apple"]),
    ("比如Apple就不行。", ["Apple"]),
])
def test_example_inputs_must_come_from_the_code_or_his_words(text, words):
    sources = Sources(IRREGULAR, "比如cow和kine，tries传多少都行。", code=True)
    assert invented(text, sources) == words and invented(text, Sources(IRREGULAR, "tries")) == []


LONG_REPLY = "算失败，因为引用是给人核对用的，段落对不上，回答看着再对也没法证明它是从资料里来的，我们核对那两百条的时候只要引用的段落不对，这一条就整条记成没通过"


@pytest.mark.asyncio
@pytest.mark.parametrize(("reason", "note"), [
    ("你已在c1和t3说明怎么算通过，缺口不成立。", "你已在第1问和第3问说明怎么算通过。"),
    ("缺口所指内容你已覆盖。", "这道题你讲清了。"),
])
async def test_withdrawal_is_explained_in_his_terms(reason, note):
    """说给本人听的话里不出现行号和内部说法。引的那句太长时才用理由，不然直接摆出他的原话。"""
    turns = [turn("d1", "你怎么防止编出处？", "拿引用回原文逐字找，找不到就拒答。", "x", stage_id="resume", probe_id=None),
             turn("d2", "谁来核对？", "我和同学。", "x", stage_id="resume", probe_id=None),
             turn("d3", "引用段落不匹配，算通过还是失败？", LONG_REPLY, "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("missing" if "t3" in rows else "clear", list(rows)[0]), gaps={"t3"},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="clear", at="t3", reason=reason))
    _, got = await review(turns, generate)
    assert got["points"] == [] and got["turns"][-1]["note"] == note


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "shown"), [("具体数字我记不清了。", True), ("大概一半一半，推理题多些。", False)])
async def test_not_knowing_leaves_the_whole_question_open(answer, shown):
    """他明说记不清，缺的就是整道题，缺口换了说法也站得住。讲了一部分的才要对得上题面的字眼。"""
    turns = [turn("e1", "那三百道题里，事实类和推理类各占多少？", answer, "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, check=lambda _, evidence: gap_reply(evidence, grade="partial", need="确切数量或分布"))
    _, got = await review(turns, generate)
    assert bool(got["points"]) is shown


def test_evidence_names_are_not_shown_to_him():
    assert notes._display_text("你未从code或diff中找出这一处，status code也没说。", {}) == "你未从源码或改动中找出这一处，status code也没说。"


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "answer", "by", "at", "fate"), [
    # 问的是有没有，说没有就是回答。
    ("当时有做过这种动态调整吗？", "没做过，速率是写死的。", "没做过", "t2", "withdrawn"),
    # 问怎么做，只承认没做过，不能拿来当他回应过。
    ("你是怎么构造测试集来覆盖这些边界情况的？", "离线评测只看准确率。这类边界我没特意去构造。", "这类边界我没特意去构造", "t2", "more"),
    # 引的话原文里没有。
    ("当时哪一条限制最影响你的方案？", "我分四层，接入层做限流。", "限流和幂等约束最影响方案", "t2", "more"),
    # 说过，但是在另一道题上。
    ("引用段落不匹配，算通过还是失败？", "题目偏简单，我又补了30条。", "找不到就整条拒答", "c1", "elsewhere"),
])
async def test_taking_a_gap_back_needs_his_own_words(question, answer, by, at, fate):
    turns = [turn("g1", "你怎么防止编出处？", "拿引用回原文逐字找，找不到就整条拒答。", "x", stage_id="resume", probe_id=None),
             turn("g2", question, answer, "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("missing" if "t2" in rows else "clear", list(rows)[0]), gaps={"t2"},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="clear", at=at, by=by))
    _, got = await review(turns, generate)
    mark = got["turns"][1]
    assert got["points"] == [] and mark["grade"] == ("clear" if fate == "withdrawn" else "missing")
    assert bool(mark.get("withdrawn")) is (fate == "withdrawn") and bool(mark.get("more")) is (fate != "withdrawn")
    if fate == "elsewhere":
        assert mark["more"] == "你在第1问说过“找不到就整条拒答”，这一问也直接说出来就更完整了。"
    assert ("还可以补一句" in notes.feedback_text(turns[1], got, online=True)) is (fate != "withdrawn")


@pytest.mark.asyncio
async def test_a_claim_nobody_ran_is_neither_praised_nor_judged():
    """他说了某个调用会得到什么，没人拿去跑过：只说没能核对，不夸这句，也不动评级。"""
    said = "要是全都没对上，也是原样返回，比如pluralize(\"blorp\")出来还是blorp。"

    async def praise(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], last)(purpose, mission_id, instruction, evidence, **kwargs)
        place = {key: result["turns"][0][key] for key in ("at", "quote", "offset")}
        result["points"] = [{**place, "kind": "keep", "note": "你讲了兜底。", "practice": "沿用。", "know": "", "say": "", "variant": ""}]
        return result

    turns = [turn("h1", "来了个新词不在表里，代码是怎么处理的？", said, "x", stage_id="intro", probe_id=None)]
    _, got = await review(turns, praise, plan=SECOND)
    assert got["turns"][0]["note"].endswith("你说的“比如pluralize(\"blorp\")出来还是blorp”，这句没能用代码核对。")
    assert got["turns"][0]["grade"] == "clear" and got["points"] == []
    ran = [{"turn_id": "h1", "quote": "pluralize(\"blorp\")出来还是blorp", "kind": "holds"}]
    _, got = await review(turns, praise, plan=SECOND, ran=ran)
    assert "没能用代码核对" not in got["turns"][0]["note"] and len(got["points"]) == 1


@pytest.mark.asyncio
async def test_checks_without_a_verdict_are_reported_as_unchecked():
    from types import SimpleNamespace as Row

    from proofpilot.core.datetime import utc_now
    from proofpilot.domain.reporting import grounds

    rows = []
    for i, (quote, fair, state, kind) in enumerate([
        ("真说错的", "wrong", "done", "fails"), ("大意一致的", "same", "done", "ask"), ("看不准的", "unsure", "done", "unclear"),
        ("没跑出结论的", "", "failed", ""), ("还在跑的", "", "running", ""),
    ], 1):
        check = Row(id=f"k{i}", mission_id="m", turn_id="a", quote=quote, fair=fair, claim=quote, entry="retry",
                    altered=False, scene="", outcome="", told_turn="", answer_turn="")
        part = {"kind": kind, "text": quote, "fits": 2 if kind == "ask" else 0,
                "proof": [{"conditions": ["只试一次"], "text": "直接返回"}]}
        rows.append((check, Row(id=f"d{i}", board_id=f"b{i}", state=state, updated_at=utc_now(), log={"results": {"p": part}})))

    async def execute(_):
        return rows

    async def scalar(_):
        return None

    found = await grounds.heard(Row(execute=execute, scalar=scalar), "s", [turn("a", "会怎样？", "真说错的，大意一致的，看不准的，没跑出结论的。", "x")])
    assert [(row["quote"], row["kind"]) for row in found] == [("真说错的", "fails"), ("大意一致的", "holds"), ("看不准的", "unsure"), ("没跑出结论的", "unsure")]


@pytest.mark.parametrize(("question", "answer", "unsure"), [
    ("当时有做过这种动态调整吗？", "没做过，速率是写死的。", False), ("你是怎么做动态调整的？", "没做过。", True), ("你了解动态调整吗？", "不了解。", True),
])
def test_never_done_it_answers_only_a_yes_or_no_question(question, answer, unsure):
    assert notes.dont_know(answer, question) is unsure


@pytest.mark.parametrize(("note", "shown"), [
    ("你回避了布尔条件反转的影响。", "你没有回应布尔条件反转的影响。"), ("你讲了怎么避开热点，还差怎么回避死锁。", "你讲了怎么避开热点，还差怎么回避死锁。"),
])
def test_a_note_never_guesses_that_he_dodged(note, shown):
    item = {"turn_id": "i1", "grade": "partial", "note": note, "fault": "none", "premise": ""}
    turns, _ = notes._rule([item], [], {"i1": turn("i1", "热点怎么处理？", "加一层本地缓存挡住。", "x")}, {"i1": ""})
    assert turns[0]["note"] == shown


@pytest.mark.parametrize(("answer", "said"), [
    ("我在两次重试之间用了sleep(2)，够用了。", ""), ("比如pluralize(\"blorp\")出来还是blorp。", "比如pluralize(\"blorp\")出来还是blorp"),
])
def test_only_a_claimed_result_is_called_unchecked(answer, said):
    from proofpilot.domain.reporting import grounds

    assert grounds._unrun([{"turn_id": "j1", "answer": answer}], []) == said


@pytest.mark.asyncio
async def test_calling_it_unasked_needs_the_question_to_agree():
    """初评指出的几个字就在题面里，复核却说题目没问：不算凭据，缺口降档，评级不抬。"""
    turns = [turn("k1", "当时哪一条限制最影响你的方案？", "我分四层，接入层做限流。", "x", stage_id="resume", probe_id=None)]
    for lacks, grade, more in (("哪一条限制最影响", "missing", "题目问的是“哪一条限制最影响”，直接回答这一处就好。"), ("量化指标", "clear", None)):
        generate = model([], lambda rows: ("missing", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_, lacks=lacks: {"lacks": lacks},
                         check=lambda _, evidence: gap_reply(evidence, verdict="unfair", grade="clear", at="t1", need="", by="接入层做限流"))
        _, got = await review(turns, generate)
        assert got["points"] == [] and (got["turns"][0]["grade"], got["turns"][0].get("more")) == (grade, more)


@pytest.mark.asyncio
async def test_an_unfinished_check_never_raises_the_grade():
    """复核没查成，就还是原来的评级，不能顺手改成讲清了。"""
    from fastapi import HTTPException

    def broken(_, evidence):
        raise HTTPException(502, "复核没有返回结果。")

    _, got = await review(session()[-1:], model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: {"lacks": "别处的字眼"}, check=broken))
    assert got["turns"][0]["grade"] == "partial" and got["points"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("lacks", "more"), [
    ("漏掉它吗", "你在第1问说过“重跑用例会发现报错”，这一问也直接说出来就更完整了。"),
    ("怎么发现", "再用一句话直接回应题目问的，就更完整了。"),
])
async def test_words_from_another_question_are_only_quoted_when_they_fit(lacks, more):
    """题目问会不会漏，不能拿他在别处讲怎么发现的话，叫他在这里也说一遍。"""
    turns = [turn("m1", "你们怎么发现接口改了？", "靠联调，重跑用例会发现报错。", "x", stage_id="resume", probe_id=None),
             turn("m2", "后端新增了一个必填字段，这个白名单机制会漏掉它吗？", "没加这个字段，摘要确实会变。", "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial" if "t2" in rows else "clear", list(rows)[0]), gaps={"t2"}, notes_for=lambda *_: {"lacks": lacks},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="partial", at="c1", need="漏掉新增的必填字段", by="重跑用例会发现报错"))
    _, got = await review(turns, generate)
    assert got["points"] == [] and (got["turns"][1]["grade"], got["turns"][1]["more"]) == ("partial", more)


def later(*answers, question="这个10秒窗口的计数，你打算存在哪？"):
    asked = [question, "这里面有哪个细节是你自己定的？", "这一块还有要补的吗？"]
    return [turn(f"n{i}", asked[i - 1], said, "x", stage_id="resume", probe_id=None) for i, said in enumerate(answers, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("answers", "by", "need", "grade", "note", "more"), [
    # 当场说得含糊，紧接着就把答案补上了，算数。
    (("这个要看场景，得具体再定。", "计数存在Redis里，用时间窗口做key。"), "计数存在Redis里", "你打算存在哪", "clear", "你紧接着就说到了：“计数存在Redis里”。", None),
    # 隔了一轮才说的，只提醒这一问也说出来。
    (("这个要看场景，得具体再定。", "默认次数是我定的。", "计数存在Redis里，用时间窗口做key。"), "计数存在Redis里", "你打算存在哪", "missing", "你讲了做法。",
     "你在第3问说过“计数存在Redis里”，这一问也直接说出来就更完整了。"),
    # 紧接着说的是另一件事，复核也指不出它回应了题面哪几个字，不算。
    (("这个要看场景，得具体再定。", "默认次数是我定的。"), "默认次数是我定的", "", "missing", "你讲了做法。", "题目问的是“打算存在哪”，直接回答这一处就好。"),
    # 引的那句他没说过。
    (("这个要看场景，得具体再定。", "默认次数是我定的。"), "计数存在Redis里", "你打算存在哪", "missing", "你讲了做法。", "题目问的是“你打算存在哪”，直接回答这一处就好。"),
])
async def test_what_he_says_right_after_counts(answers, by, need, grade, note, more):
    seen = []
    verdict = "said" if need else "unfair"
    generate = model(seen, lambda rows: ("missing" if "t1" in rows else "clear", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: {"lacks": "打算存在哪"},
                     check=lambda _, evidence: gap_reply(evidence, verdict=verdict, grade="clear", need=need, by=by))
    _, got = await review(later(*answers), generate)
    mark = got["turns"][0]
    assert got["points"] == [] and (mark["grade"], mark["note"], mark.get("more")) == (grade, note, more)
    told = next(instruction for kind, instruction, _ in seen if kind == "check")
    assert "c2是他答完这道题紧接着说的。" in told


@pytest.mark.asyncio
@pytest.mark.parametrize(("verdict", "need", "by", "listed", "grade", "note"), [
    # 问算没算进去，他说算了，缺口追问去掉以后还成不成立：题目没问，不列，评语里也不留。
    ("stands", "八成命中率是否依然成立", "", 0, "partial", "你说了算进去。"),
    ("unfair", "", "我就先算作命中了", 0, "clear", "你说到了：“我就先算作命中了”。"),
    # 指得出题面里还有哪几个字没回应，照列。
    ("stands", "最后算进那八成的命中率里了吗", "", 1, "partial", "你说了算进去，但没说明八成还成不成立。"),
])
async def test_a_yes_or_no_question_is_answered_by_yes_or_no(verdict, need, by, listed, grade, note):
    turns = later("为了数据好看一点，我就先算作命中了。", question="这些模糊的案例，最后算进那八成的命中率里了吗？")
    generate = model([], lambda rows: ("partial", list(rows)[0]), gaps={"t1"},
                     notes_for=lambda *_: {"lacks": "最后算进那八成的命中率里了吗", "turn": "你说了算进去，但没说明八成还成不成立。"},
                     check=lambda _, evidence: gap_reply(evidence, verdict=verdict, grade="clear" if verdict == "unfair" else "partial", need=need, by=by))
    _, got = await review(turns, generate)
    assert (len(got["points"]), got["turns"][0]["grade"], got["turns"][0]["note"]) == (listed, grade, note) and not got["turns"][0].get("more")


@pytest.mark.asyncio
async def test_the_next_answer_must_be_about_the_same_thing():
    """题目问会不会漏，他下一问讲的是怎么发现。紧挨着也不算回应了这道题。"""
    turns = [turn("o1", "后端新增了一个必填字段，这个白名单机制会漏掉它吗？", "没加这个字段，摘要确实会变。", "x", stage_id="resume", probe_id=None),
             turn("o2", "那你是怎么发现的？", "靠联调，重跑用例会发现报错。", "x", stage_id="resume", probe_id=None)]
    generate = model([], lambda rows: ("partial" if "t1" in rows else "clear", list(rows)[0]), gaps={"t1"}, notes_for=lambda *_: {"lacks": "怎么发现"},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="partial", need="如何发现后端新增的必填字段", by="重跑用例会发现报错"))
    _, got = await review(turns, generate)
    mark = got["turns"][0]
    assert not mark.get("withdrawn") and (mark["grade"], mark["note"], mark["more"]) == ("partial", "你讲了做法。", "再用一句话直接回应题目问的，就更完整了。")


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "answer", "by"), [
    ("事实类和推理类各占多少？", "这个我记不清了，脑子里没有精确的数。", "脑子里没有精确的数"),
    ("算力锁死的前提下，你会保准确率还是响应速度？", "这块我没接触过，不太清楚该怎么选。", "不太清楚该怎么选"),
])
async def test_admitting_he_cannot_answer_is_not_an_answer(question, answer, by):
    """他明说答不上来，复核把这句话当成已经说过。缺口照列，不能悄悄撤掉。"""
    generate = model([], lambda rows: ("unsure", list(rows)[0]), gaps={"t1"},
                     check=lambda _, evidence: gap_reply(evidence, verdict="said", grade="partial", at="t1", by=by))
    _, got = await review([turn("r1", question, answer, "x", stage_id="resume", probe_id=None)], generate)
    assert [p["turn_id"] for p in got["points"]] == ["r1"] and not got["turns"][0].get("withdrawn")


# ---------------------------------------------------------------- 讲评和当场跑出来的结果对得上


SAID = "金额是0的时候直接返回None"


def checked_note(kind, **more):
    return [{"turn_id": "z1", "quote": SAID, "text": "金额是0时返回None", "kind": kind, "when": ["amount是0"], "observed": "抛出ValueError", **more}]


async def graded(note, ran, *, grade="missing", gap="", answer=SAID + "，不会去请求接口。"):
    asked = [turn("z1", "金额是0的时候，这个函数会怎么样？", answer, "x", stage_id="resume", probe_id=None)]
    words = {"turn": note, "lacks": "这个函数会怎么样", "gap": {"note": gap}}
    return await review(asked, model([], lambda rows: (grade, list(rows)[0]), gaps={"t1"} if gap else (), notes_for=lambda *_: words), ran=ran)


@pytest.mark.asyncio
@pytest.mark.parametrize(("note", "gap"), [
    ("你说金额是0时返回None，这里说反了。", "你把金额是0的结果说错了，不是返回None。"),
    ("你误以为金额是0会返回None。", "你误以为金额是0会返回None。"),
])
async def test_what_ran_true_is_never_called_wrong(note, gap):
    """跑出来他是对的，讲评不能说他错，也不能拿它当要补的。"""
    _, got = await graded(note, checked_note("holds"), gap=gap)
    (item,) = got["turns"]
    assert item["note"].endswith(f"你说的“{SAID}”，当场跑过，结果在试过的输入上与这句话相符。") and not notes._DENIED.search(item["note"])
    assert not [p for p in got["points"] if p["kind"] == "gap"]


@pytest.mark.asyncio
async def test_the_full_stop_he_ended_on_is_not_quoted_twice():
    """他那句话自带句号，引进讲评时引号里不再留一个。缺口仍指回他的原话。"""
    whole = SAID + "。"
    _, got = await graded("你讲了做法。", checked_note("fails", quote=whole), answer=whole + "不会去请求接口。")
    assert f"你说的“{SAID}”，当场跑过" in got["turns"][0]["note"] and "。”" not in got["turns"][0]["note"]
    assert [p["quote"] for p in got["points"] if p["kind"] == "gap"] == [whole]


@pytest.mark.asyncio
async def test_a_grade_that_only_rested_on_calling_him_wrong_is_lifted():
    _, got = await graded("你误以为金额是0会返回None。", checked_note("holds"), gap="你误以为金额是0会返回None。")
    assert got["turns"][0]["grade"] == "clear" and got["conclusion"]["counts"]["clear"] == 1
    # 还缺别的，就只去掉说他错的那半句。
    _, got = await graded("你误以为金额是0会返回None，也没有说到日志怎么记。", checked_note("holds"), gap="你没有说到日志怎么记。")
    assert got["turns"][0]["grade"] == "missing" and [p["note"] for p in got["points"]] == ["你没有说到日志怎么记。"]


@pytest.mark.asyncio
async def test_calling_something_else_wrong_is_left_alone():
    """只核对过一句。别的说法对不对没跑过，讲评怎么说照旧。"""
    note = "你把缓存过期时间说错了。"
    _, got = await graded(note, checked_note("holds"), answer=SAID + "。缓存放三十秒。")
    assert got["turns"][0]["note"].startswith(note) and got["turns"][0]["grade"] == "missing"


@pytest.mark.asyncio
@pytest.mark.parametrize(("note", "left"), [
    ("你讲清了金额是0时返回None。", ""), ("这道题你讲清了。", ""), ("你先看了入口的判断，也说明了金额是0时返回None。", "你先看了入口的判断。"),
])
async def test_what_ran_false_is_never_called_right(note, left):
    """跑出来他是错的，讲评不能照着说一遍当成他讲对了，还要列进最该补。"""
    _, got = await graded(note, checked_note("fails"), grade="clear")
    line = f"你说的“{SAID}”，当场跑过，结果不是这样：amount是0时，抛出ValueError。"
    assert got["turns"][0]["note"] == left + line
    (gap,) = got["points"]
    assert (gap["kind"], gap["note"], gap["quote"], gap["offset"]) == ("gap", line, SAID, 0) and "amount是0" in gap["practice"]
    # 只有一问能评时不下结论，看计数那句。
    assert "有1问的说法和跑出来的不一样" in got["conclusion"]["basis"]
    assert notes.feedback_text(turn("z1", "", SAID, "x"), got, online=True).startswith("讲清了，但有一处和跑出来的不一样。")


@pytest.mark.asyncio
async def test_an_error_he_explained_himself_is_not_homework():
    """面试官请他找原因，他当场指对了：写明白，不再列进要补的。解释原因的那一问也不算说错。"""
    turns = [turn("z1", "金额是0的时候会怎么样？", SAID + "。", "x", stage_id="resume", probe_id=None),
             turn("z2", "你看看是哪一步让它这样的？", "最前面有个判断，小于等于0就先抛了。", "x", stage_id="resume", probe_id=None)]
    _, got = await review(turns, model([], last), ran=checked_note("fails", answer_turn="z2", verdict="right"))
    first, second = got["turns"]
    assert first["note"].endswith("后来请你找原因，你指对了是哪一步。") and first["ran_against"]
    assert second["note"] == "原因你说对了。你讲了做法。" and not second.get("ran_against") and got["points"] == []


@pytest.mark.asyncio
async def test_a_proven_error_keeps_the_verdict_from_saying_all_good():
    turns = [turn(f"y{i}", f"第{i}件事怎么做的？", said, "x", stage_id="resume", probe_id=None) for i, said in enumerate([SAID + "。", "先查缓存再请求。", "超时以后隔两秒再试。"], 1)]
    _, got = await review(turns, model([], last), ran=[{**checked_note("fails")[0], "turn_id": "y1"}])
    assert got["conclusion"]["headline"] == "大概率能过，下面几处补上更稳" and [p["turn_id"] for p in got["points"]] == ["y1"]


NEGATIVE = "如果我把 tries 设为 -1 且每次调用都超时，反转判断后代码会怎么表现？"
WRONG = "-1的话跟原来一样，还是会一直重试停不下来，取反不影响。"


async def unrun_review(note, *, grade="clear", kind="keep", point="", question=NEGATIVE, answer=WRONG, ran=(), **row):
    async def generate(purpose, mission_id, instruction, evidence, **kwargs):
        result = await model([], lambda rows: (grade, list(rows)[0]), notes_for=lambda *_: {"turn": note, "lacks": "代码会怎么表现"})(purpose, mission_id, instruction, evidence, **kwargs)
        if point and "turns" in result:
            place = {key: result["turns"][0][key] for key in ("at", "quote", "offset")}
            result["points"] = [{**place, "kind": kind, "note": point, "practice": "沿用。", "know": "", "say": "", "variant": ""}]
        return result
    return await review([turn("n1", question, answer, "x", **row)], generate, ran=list(ran))


@pytest.mark.asyncio
@pytest.mark.parametrize(("note", "left"), [
    ("你直接代入负数走了一遍，结论与代码运行结果吻合。", "你直接代入负数走了一遍。"),
    ("你顺着代码推演了执行路径，结论与逻辑相符。", "你顺着代码推演了执行路径。"),
    ("实测确实如此。", "你按自己的推演给出了结论。"), ("这道题你讲清了。", "你按自己的推演给出了结论。"),
])
async def test_nothing_is_said_to_have_run_without_a_receipt(note, left):
    """代码题里说了结果、没人跑过：不说跑过，不说他对，也不放进答得好的地方。"""
    _, got = await unrun_review(note, point="你代入负数验证，结论与代码运行结果吻合。")
    (item,) = got["turns"]
    assert item["note"] == f"{left}你说的“{WRONG[:-1]}”，这句没有跑过，先按推演来看。"
    assert item["grade"] == "clear" and got["points"] == [] and notes.oral_observations(got) == []


@pytest.mark.asyncio
async def test_without_a_receipt_he_is_not_called_wrong_either():
    _, got = await unrun_review("你把结果说反了。", grade="partial", kind="gap", point="你的结论与实际运行不符。")
    (item,) = got["turns"]
    assert item["grade"] == "clear" and "说反" not in item["note"] and item["note"].endswith("这句没有跑过，先按推演来看。") and got["points"] == []
    # 还缺别的，照样指出来，档位不动。
    _, got = await unrun_review("你把结果说反了，也没有说是哪一行决定的。", grade="partial", kind="gap", point="你没有说是哪一行决定的。")
    assert got["turns"][0]["grade"] == "partial" and [p["note"] for p in got["points"]] == ["你没有说是哪一行决定的。"]


@pytest.mark.asyncio
async def test_a_receipt_settles_it():
    ran = [{"turn_id": "n1", "quote": "取反不影响", "kind": "holds"}]
    _, got = await unrun_review("你直接代入负数走了一遍。", ran=ran, point="你代入了具体的值。")
    assert "没有跑过" not in got["turns"][0]["note"] and "当场跑过，结果在试过的输入上与这句话相符" in got["turns"][0]["note"] and len(got["points"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "answer", "row"), [
    ("线上突然大量超时，你会怎么防止系统被拖垮？", "先限制总时长，超过就直接失败返回，次数传负数会报错。", {}),
    ("如果两台机器同时处理一条请求，结果会怎么样？", "会多调一次模型，结果会被覆盖。", {"probe_id": "stage-knowledge", "stage_id": "resume"}),
    ("这个数是怎么量的，结果怎么样？", "实测命中率从71%变成86%。", {"probe_id": "stage-resume", "stage_id": "resume"}),
], ids=["问打算怎么做", "没有源码的基础题", "他自己的实测"])
async def test_design_and_experience_answers_carry_no_such_line(question, answer, row):
    _, got = await unrun_review("你给出了具体做法，实测数据也证明了效果。" if "实测" in answer else "你给出了具体做法。", question=question, answer=answer, point="你讲了具体步骤。", **row)
    assert "没有跑过" not in got["turns"][0]["note"] and len(got["points"]) == 1
    assert "实测" not in answer or "实测数据也证明了效果" in got["turns"][0]["note"]


@pytest.mark.asyncio
async def test_a_saved_review_goes_through_the_same_gate():
    """早先存下的讲评，重新打开时不再说跑过。库里的原样不动。"""
    value, _ = await unrun_review("你讲了做法。", point="你代入了具体的值。")
    value["turns"][0].pop("unrun")
    value["turns"][0]["note"] = "你直接代入负数走了一遍，结论与代码运行结果吻合。"
    value["points"] = [{**{k: value["turns"][0][k] for k in ("turn_id", "turn_ids", "quote", "offset")}, "kind": "keep", "note": "结论与代码运行结果吻合。", "practice": "沿用。"}]
    before = json.dumps(value, ensure_ascii=False)
    got = notes.current_feedback(value, notes.review_turns([turn("n1", NEGATIVE, WRONG, "x")]))
    assert got["turns"][0]["note"] == f"你直接代入负数走了一遍。你说的“{WRONG[:-1]}”，这句没有跑过，先按推演来看。" and got["points"] == []
    assert json.dumps(value, ensure_ascii=False) == before


@pytest.mark.asyncio
@pytest.mark.parametrize(("note", "grade", "left"), [
    ("这道题你讲清了。", "clear", "原因你说对了。"), ("你点出了循环条件。", "clear", "原因你说对了。你点出了循环条件。"), ("你没有说到哪一步。", "missing", "原因你说对了。"),
])
async def test_finding_the_cause_is_credited_where_it_was_asked(note, grade, left):
    """说错的那句只挂在前一问；请他找原因的这一问，指对了就写原因说对了。"""
    seen = []
    turns = [turn("z1", "金额是0的时候会怎么样？", SAID + "。", "x", stage_id="resume", probe_id=None),
             turn("z2", "你看看是哪一步让它这样的？", "最前面有个判断，小于等于0就先抛了。", "x", stage_id="resume", probe_id=None)]
    replay = model(seen, lambda rows: (grade if "t2" in rows else "clear", list(rows)[0]), gaps={"t2"} if grade == "missing" else (),
                   notes_for=lambda ref, _: {"turn": note if ref == "t2" else "你讲了做法。"})
    _, got = await review(turns, replay, ran=checked_note("fails", answer_turn="z2", verdict="right"))
    first, second = got["turns"]
    assert SAID in first["note"] and first["ran_against"]
    assert (second["note"], second["grade"], second.get("ran_against")) == (left, "clear", None) and got["points"] == []
    assert any("他指对了是哪一步" in str(evidence) for kind, _, evidence in seen if kind == "review")


@pytest.mark.parametrize(("answer", "question", "extra", "counted"), [
    ("重排模型是怎么个原理？这块我是直接调的接口。", "你怎么保证引用条款编号是准确且唯一的？", {}, False),
    ("刚才那个重排要更正一下，重排和向量检索是队友做的，我做的是条款切块和引用校验。", "是写在系统提示词里，还是做成结构化的描述？", {"decision": {"interaction": "role_answer"}}, False),
    ("这部分差不多了，我们进入下一部分吧。", "系统怎么判断该查哪个版本？", {}, False),
    ("换个题吧。", "系统怎么判断该查哪个版本？", {}, False),
    ("这块我是直接调的接口。", "重排这一步你是怎么做的？", {}, True),
    ("更正一下，检索是队友做的，我做的是切块。", "检索和切块，哪部分是你做的？", {}, True),
    ("更正一下，重试上限是我定的，先查日志再决定重试三次。", "重试上限怎么定的？", {}, True),
    ("这个我不知道。", "系统怎么判断该查哪个版本？", {}, True),
    ("按合同状态判断，已归档的查归档时的版本。这样理解对吗？", "系统怎么判断该查哪个版本？", {}, True),
    ("这个我还没真做过，只是想过。你能先简单讲讲一般都怎么做吗？", "预扣这一步，你打算怎么保证它和数据库最终扣减的一致性？", {}, True),
    ("我没实践过这个，你能给我说说一般怎么做吗？", "预扣这一步，你打算怎么保证它和数据库最终扣减的一致性？", {}, True),
    ("能先讲讲一般都怎么做吗？", "预扣这一步，你打算怎么保证它和数据库最终扣减的一致性？", {}, False),
    ("这块不是我做的，你能先讲讲一般怎么做吗？", "预扣这一步，你打算怎么保证它和数据库最终扣减的一致性？", {}, False),
], ids=["问原理", "只更正分工", "要求往下走", "要求换题", "照实说调接口", "问的就是分工", "更正里带着做法", "说不知道", "答完问对不对",
        "没做过，请他先讲", "没实践过，请他先讲", "只请他先讲", "不归他管，请他先讲"])
def test_only_answers_are_reviewed(answer, question, extra, counted):
    shown = notes.review_turns([turn("v1", question, answer, "x", stage_id="resume", probe_id="stage-resume", **extra)])
    assert bool(notes.select_answers(shown, "s")) is counted


@pytest.mark.asyncio
async def test_a_saved_review_drops_what_was_never_an_answer():
    """老场次重新打开：没在作答的不评也不计数，同一道题里真答了的那次照旧。"""
    origin = {"question_id": "opening:project", "text": ORIGINAL}
    rows = [turn("w1", ORIGINAL, "这部分差不多了，我们进入下一部分吧。", "opening:project"), turn("w2", ORIGINAL, SOLVED, "w1", origin=origin),
            turn("w3", "哪个版本？", "换个题吧。", "x", stage_id="resume", probe_id=None)]
    old = questions.with_questions(rows)
    places = answer_positions(old)
    value = await notes.turn_feedback("m", PLAN, [{**t, "display_position": places[t["turn_id"]]} for t in notes.select_answers(old, "s")], "背景",
                                      model([], lambda rows: ("clear", list(rows)[-1])), None)
    assert [t["turn_ids"] for t in value["turns"]] == [["w1", "w2"], ["w3"]]
    got = notes.current_feedback(value, notes.review_turns(rows))
    assert [t["turn_ids"] for t in got["turns"]] == [["w2"]] and got["conclusion"]["counts"]["clear"] == 1


@pytest.mark.asyncio
async def test_the_whole_page_never_argues_with_itself():
    """整页走一遍：标题、依据、逐问讲评、最该补、答得好的和“还可以补一句”，说的是同一回事。"""
    def ask(key, question, answer, **row):
        return turn(key, question, answer, "x", **{"stage_id": "resume", "probe_id": None, **row})
    turns = [
        ask("p1", "金额是0的时候会怎么样？", SAID + "。"), ask("p2", "你看看是哪一步让它这样的？", "最前面有个判断，小于等于0就先抛了。"),
        ask("p3", NEGATIVE, WRONG, stage_id="project", probe_id="p1"), ask("p4", "重复下单怎么防？", "用订单号加唯一键，写之前先查一次。"),
        ask("p5", "空金额怎么拦？", "在入口先校验一遍。"), ask("p6", "日志怎么记？", "记了请求编号。"), ask("p7", "库存怎么扣？", "这部分差不多了，我们进入下一部分吧。"),
    ]
    marks = {"t3": "clear", "t5": "missing", "t6": "partial"}

    async def replay(purpose, mission_id, instruction, evidence, **kwargs):
        if checking(kwargs):
            asked = str(evidence)
            return gap_reply(evidence, verdict="said", need="空金额怎么拦", by=SAID) if "空金额怎么拦" in instruction else gap_reply(evidence, need="日志怎么记" if "日志" in asked else "")
        result = await model([], lambda rows: (marks.get(list(rows)[0], "clear"), list(rows)[0]),
                             notes_for=lambda ref, _: {"turn": "你讲了做法，结论与代码运行结果吻合。" if ref == "t3" else "你讲了做法。", "lacks": {"t5": "空金额怎么拦", "t6": "日志怎么记"}.get(ref, "")})(
                                 purpose, mission_id, instruction, evidence, **kwargs)
        (item,) = result["turns"]
        place = {**{key: item[key] for key in ("at", "quote", "offset")}, "practice": "照着做。", "know": "", "say": "", "variant": ""}
        ref = item["at"]
        result["points"] = [{**place, "kind": "keep", "note": "你讲得具体。"}] + ([{**place, "kind": "gap", "note": "你没有说到空金额怎么拦。" if ref == "t5" else "你没有说到日志怎么记。"}] if ref in {"t5", "t6"} else [])
        return result
    ran = [{**checked_note("fails", answer_turn="p2")[0], "turn_id": "p1"}]
    _, got = await review(turns, replay, ran=ran)
    items, points, words = {t["turn_id"]: t for t in got["turns"]}, got["points"], got["conclusion"]
    assert "p7" not in items and sum(words["counts"].values()) == len(items) == 6 and f"能评的{len(items)}问里" in words["basis"]
    kept, gaps = ({p["turn_id"] for p in points if p["kind"] == kind} for kind in ("keep", "gap"))
    assert not kept & gaps and "p1" in gaps and not kept & {"p1", "p3", "p5"}
    for key, item in items.items():
        assert not (item.get("more") and key in gaps) and SAID not in (item.get("more") or "")
        assert not (item.get("ran_against") and item["grade"] == "clear" and key not in gaps)
        assert "运行结果吻合" not in item["note"]
    assert "扎实" not in words["headline"] and (not gaps or "没有必须补" not in words["headline"])
    # 导出的几处和页面说的一样；旧的重点反馈也不夸被推翻的那一问。
    text = "\n".join(notes.feedback_markdown(got, [{"strength_turn": "p1", "strength_quote": SAID, "strength": "你讲清了返回值。", "priority": "补上日志。", "next_step": "重讲一遍。"}]))
    assert "讲清了返回值" not in text and "值得保留的原话" not in text and "补上日志" in text


@pytest.mark.parametrize(("text", "shown"), [
    ("你推演了diff改动对无限重试场景的影响。", "你推演了改动对无限重试场景的影响。"), ("这与code源码一致，ran结果也是这样。", "这与源码一致，跑出来的结果也是这样。"),
    ("你没看code里的判断。", "你没看源码里的判断。"),
])
def test_a_source_name_is_not_said_twice(text, shown):
    assert notes._display_text(text, {}) == shown
