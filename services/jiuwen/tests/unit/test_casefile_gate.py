"""案卷这一关真的在生成前的必经路上：拦不该给的、裁预算、归档后能找回原话。材料是合成的，不调模型。"""

import asyncio

import pytest
from openjiuwen.core.context_engine import ContextEngine

from context.component import CasefileComponent
from context.contract import CaseFile, tokens
from context.gate import CasefileGate, assemble

SECTIONS = {"job": "[job] 岗位\n招后端开发", "cv": "[cv] 项目\n订单台，我负责重试", "reply": "[reply] 回答\n超时以后再试一次"}
FILLER = "这一段讲的是界面配色和按钮摆放，和后面的事情没有关系，说得比较长。" * 4


def turn(key, words, *, keep=False):
    return {"id": key, "text": f"- 项目经历｜那次是怎么做的？ → {words}", "brief": f"{key}的题目", "keep": keep}


def case(turns=(), *, extra=(), blocked=(), budget=1000, project="p1", shelf=()):
    marks = [{"id": key, "need": "must"} for key in SECTIONS]
    return CaseFile.model_validate({"budget": budget, "project_id": project, "marks": [*marks, *extra], "turns": list(turns), "blocked": list(blocked), "shelf": list(shelf)})


def past(key, words, **more):
    return {"id": f"past:{key}", "group": "case", "label": "往期", "text": words, "tip": f"{key}的题目", **more}


CASE = {"id": "case", "need": "must"}
SHELVED = {**SECTIONS, "case": "[case] 案卷里的补充\n（占位）"}


def run(file, sections=SECTIONS, query="超时重试怎么做的"):
    return asyncio.run(assemble(file, dict(sections), query))


def test_only_registered_current_and_same_project_content_gets_through():
    extra = [{"id": "h1", "need": "must", "ref": "t1"}, {"id": "code", "need": "must", "project_id": "p2"}]
    given = run(case([turn("t1", "撤回的旧话"), turn("t2", "还算数的话")], extra=extra, blocked=["t1"]),
                {**SECTIONS, "h1": "[h1] 撤回的旧话", "code": "[code] 别的项目的代码", "web": "[web] 没登记的内容"})
    text = "\n".join([*given.materials, *given.history])
    assert "还算数的话" in text and not any(bad in text for bad in ("撤回的旧话", "别的项目的代码", "没登记的内容"))
    assert {(row["id"], row["why"]) for row in given.record["left"]} == {
        ("t1", "已撤回或已更正"), ("h1", "已撤回或已更正"), ("code", "别的项目"), ("web", "没有登记")}


def test_an_early_answer_is_archived_and_comes_back_word_for_word():
    early = turn("t0", "超时重试最多四十分钟，过了就标成延期。" + FILLER)
    turns = [early, *(turn(f"t{n}", FILLER) for n in range(1, 9))]
    given = run(case(turns, budget=700))
    assert early["text"] in given.history and "t0" in given.record["recalled"]
    assert given.record["tokens"] <= 700 and len([h for h in given.history if FILLER in h]) < len(turns)
    # 换一问，它就只剩题目，但记录里查得到为什么。
    other = run(case(turns, budget=700), query="界面配色是谁定的")
    assert "四十分钟" not in "\n".join(other.history) and "t0" in {row["id"] for row in other.record["left"]}


def test_everything_is_given_when_it_fits_with_the_most_relevant_last():
    shelf = [{"id": "job:jd#0", "group": "job", "label": "招聘信息", "text": "会写后端。", "order": 0}, {"id": "job:jd#1", "group": "job", "label": "招聘信息", "text": "懂超时重试。", "order": 1},
             past("a", "超时重试的上限我定的是七次。"), past("b", "报表是分页导出的。"), {**past("c", "请多问系统设计。"), "label": "他写给面试官的话", "must": True}]
    turns = [turn(f"t{n}", f"第{n}段。" + FILLER) for n in range(6)]
    file = case(turns, extra=[CASE], shelf=shelf, budget=4000).model_dump()
    file["marks"][0]["body"] = "招后端开发"
    given = run(CaseFile.model_validate(file), {**SHELVED, "job": "[job] 岗位\n招后端开发，会写后端。懂超时重试。"})
    assert given.record["whole"] and given.record["left"] == [] and given.record["shortened"] == []
    assert given.history == [t["text"] for t in turns]
    # 岗位说明按原来的顺序接成一段，标签只写一次；其余的越相关越靠后，占位的话不出现。
    assert given.materials[0] == "[job] 岗位\n招后端开发\n招聘信息：会写后端。\n懂超时重试。"
    assert given.used_ids[-1] == "case" and given.materials[-1].endswith("往期：超时重试的上限我定的是七次。") and "占位" not in given.materials[-1]
    assert set(given.record["rows"]) == {r["id"] for r in shelf}


def test_when_it_does_not_fit_the_relevant_ones_fill_the_budget_and_the_rest_are_listed():
    shelf = [*(past(f"f{n}", f"第{n}件。" + FILLER) for n in range(40)), past("hit", "超时重试的上限我定的是七次。"), past("other", "失败多了怎么办还没想清楚。", alias="超时重试 上限"),
             {**past("note", "请多问系统设计。"), "must": True}]
    given = run(case([turn("t1", "刚说的话")], extra=[CASE], shelf=shelf, budget=900), SHELVED)
    text = "\n".join([*given.materials, *given.history])
    assert not given.record["whole"] and 600 < given.record["tokens"] <= 900 and tokens(text) <= 900 * 1.05
    assert all(words in text for words in ("七次", "还没想清楚", "请多问系统设计", "刚说的话", "没带上，其中有：f"))
    # 别名只用来排先后，不进提示词。没带上的每一条都查得到原因。
    assert "超时重试 上限" not in text
    assert {row["id"] for row in given.record["left"]} | set(given.record["rows"]) == {r["id"] for r in shelf}


def test_code_of_the_project_in_question_gets_a_share_even_when_the_words_do_not_match():
    shelf = [*(past(f"f{n}", f"超时重试第{n}次。" + FILLER) for n in range(40)),
             {"id": "code:1", "group": "code_more", "label": "代码 a.lua:1", "text": "redis.call('zrem', KEYS[1], unpack(ARGV))", "tip": "a.lua:1"}]
    sections = {**SHELVED, "code_more": "[code_more] 其他实现\n（占位）"}
    given = run(case(extra=[CASE, {"id": "code_more", "need": "must", "project_id": "p1"}], shelf=shelf, budget=900), sections)
    assert "unpack(ARGV)" in "\n".join(given.materials) and given.record["tokens"] <= 900
    # 换成别的项目的代码，挂着它的那段过不了关，下面的条目也一起拦下。
    other = run(case(extra=[CASE, {"id": "code_more", "need": "must", "project_id": "p2"}], shelf=shelf, budget=900), sections)
    assert "unpack(ARGV)" not in "\n".join(other.materials) and "code_more" not in other.used_ids


def test_a_shelf_without_its_registered_section_is_refused():
    given = run(case(shelf=[past("a", "超时重试的上限我定的是七次。")]))
    assert "七次" not in "\n".join(given.materials) and {"id": "past:a", "why": "没有登记"} in given.record["left"]


def test_what_the_backend_also_picked_goes_before_a_list_of_titles():
    """后端挑中的旧话换了说法，和这一问对不上字。有余量时先带它，再列其他轮次的题目。"""
    turns = [turn(f"t{n}", FILLER) for n in range(1, 30)]
    picked = {"id": "h1", "need": "may", "ref": "x1"}
    given = run(case(turns, extra=[picked], budget=600), {**SECTIONS, "h1": "[h1] 较早问答\n缓存挂了就先写本地文件"}, query="你喜欢什么颜色")
    assert "h1" in given.used_ids and given.record["tokens"] <= 600


def test_what_he_corrected_is_always_kept_and_the_budget_holds():
    turns = [turn("t0", "更正一下，是六成不是八成。", keep=True), *(turn(f"t{n}", FILLER) for n in range(1, 30))]
    given = run(case(turns, budget=600), query="你喜欢什么颜色")
    assert "六成不是八成" in "\n".join(given.history)
    assert tokens("\n".join([*given.materials, *given.history])) <= 600 * 1.05


def test_a_long_material_goes_short_only_when_the_budget_is_tight():
    long = "[job] 岗位\n" + "每一条要求都写得很细。" * 60
    file = {"id": "job", "need": "must", "brief": "只留有关的一句"}
    def ask(budget):
        value = case(budget=budget).model_dump()
        value["marks"][0] = file
        return run(CaseFile.model_validate(value), {**SECTIONS, "job": long})
    tight, roomy = ask(300), ask(2000)
    assert tight.materials[0] == "[job] 岗位\n只留有关的一句" and tight.record["shortened"] == ["job"]
    assert roomy.materials[0] == long and roomy.record["shortened"] == []


@pytest.mark.parametrize("stage", ["on_add_messages", "on_get_context_window"])
def test_when_the_gate_breaks_nothing_unchecked_is_passed_on(monkeypatch, stage):
    """框架会吞掉处理器的异常并放行原文，这里只认处理器自己的回执。"""
    async def broken(*_, **__):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(CasefileGate, stage, broken)
    given = run(case([turn("t1", "撤回的旧话"), turn("t2", "还算数的话")], blocked=["t1"], extra=[{"id": "h1", "need": "may", "ref": "t1"}, CASE], shelf=[past("a", "往期的话")]),
                {**SHELVED, "h1": "[h1] 撤回的旧话", "web": "[web] 没登记的内容"})
    text = "\n".join([*given.materials, *given.history])
    assert given.record["gate"] == "fallback" and "还算数的话" in text and "撤回的旧话" not in text and "没登记的内容" not in text
    assert "占位" not in text and "往期的话" not in text


def test_removing_the_gate_is_noticed(monkeypatch):
    create = ContextEngine.create_context

    async def without(self, *args, **kwargs):
        return await create(self, *args, **{**kwargs, "processors": []})
    monkeypatch.setattr(ContextEngine, "create_context", without)
    assert run(case([turn("t2", "还算数的话")])).record["gate"] == "fallback"


def test_requests_do_not_share_anything():
    async def both():
        files = [case([turn(f"{who}{n}", f"{who}的第{n}段。{FILLER}") for n in range(8)]) for who in ("甲", "乙")]
        return await asyncio.gather(*(assemble(f, dict(SECTIONS), "第1段") for f in files))
    first, second = asyncio.run(both())
    assert "乙的" not in "".join(first.history) and "甲的" not in "".join(second.history)


def test_a_request_without_a_case_is_left_alone():
    inputs = {"sections": SECTIONS, "digest": "原样的材料", "used_ids": ["job"], "history_text": "原样的前文", "question": "", "answer": ""}
    done = asyncio.run(CasefileComponent().invoke({**inputs, "casefile": {}}, None, None))
    assert (done["digest"], done["history_text"], done["used_ids"]) == ("原样的材料", "原样的前文", ["job"])


def test_the_model_only_sees_what_passed_the_gate(monkeypatch, tmp_path):
    """真实SDK图，只换掉模型。发给模型的那段话里没有被拦下的内容，记录随结果返回。"""
    import json
    from types import SimpleNamespace

    from openjiuwen.core.workflow.components.llm import llm_comp

    from workflows.contracts import Request
    from workflows.runtime import WorkflowRuntime

    seen = []

    class FixedReply:
        def __init__(self, *_):
            pass

        async def invoke(self, messages):
            seen.append("\n".join(str(getattr(m, "content", m)) for m in messages))
            return SimpleNamespace(content=json.dumps({"move": "evidence.observe", "observed": "再试一次", "open_point": "已知操作的细节",
                                                       "basis_quote": "超时以后再试一次", "line": "隔多久再试？", "evidence_ids": ["reply"]}, ensure_ascii=False))

    monkeypatch.setattr(llm_comp, "Model", FixedReply)
    monkeypatch.chdir(tmp_path)
    for name, value in (("BASE_URL", "https://example.invalid/v1"), ("API_KEY", "synthetic"), ("MODEL", "synthetic")):
        monkeypatch.setenv(name, value)
    file = {"budget": 1000, "project_id": None, "blocked": ["t1"], "marks": [{"id": "reply", "need": "must"}, {"id": "h1", "need": "may", "ref": "t1"}],
            "turns": [turn("t1", "撤回的旧话"), turn("t2", "还算数的话")]}

    async def execute():
        runtime = WorkflowRuntime()
        await runtime.start()
        try:
            return await runtime.execute(Request(
                purpose="live_turn", mode="interview", claim="请继续提问。", history=["撤回的旧话", "还算数的话"], casefile=file,
                evidence=[{"id": "reply", "path": "本轮回答", "excerpt": "超时以后再试一次"}, {"id": "h1", "path": "较早问答", "excerpt": "撤回的旧话"}],
                candidates=[{"action": "observe", "eligible": True, "detail": "继续核对"}, {"action": "pivot", "eligible": True, "detail": "换一个"}]))
        finally:
            await runtime.stop()
    result = asyncio.run(execute())
    assert seen and "还算数的话" in seen[0] and "撤回的旧话" not in seen[0]
    assert result["casefile"]["gate"] == "on" and {row["id"] for row in result["casefile"]["left"]} == {"t1", "h1"}
