"""还原员：改法像不像，由真跑的结果和几位没看过代码的人说了算，不由提出它的模型说了算。"""

import asyncio

import pytest
from fastapi.testclient import TestClient
from mindiff import build_bench, examine, extend, imagine, perform, plan, witness
from openjiuwen.core.runner.runner import Runner

from agents import belief, worker
from agents.ask import Unusable
from server import app
from tests.unit.test_duel import TOKEN, config

PICK = '''
def pick(config, name, fallback=5):
    value = config.get(name, fallback)
    if value > 10:
        return 10
    return value
'''
CLAIM = "配置里写了空值，也会换成默认值"
OR = {"old": "value = config.get(name, fallback)", "new": "value = config.get(name) or fallback", "belief": "空值也会换成默认值", "fact": "只有没写这一项时才用默认值"}


@pytest.fixture(scope="module")
def bench():
    """检查员跑过两组输入，配置里都写了空值。"""
    async def go():
        found = await build_bench(PICK, "pick")
        return extend(found, await perform(found, [plan(found, {"args": {"config": {"size": empty}, "name": "size"}}) for empty in (0, False)]))

    return asyncio.run(go())


@pytest.fixture
def desk(monkeypatch):
    """替身：没看过代码的几位照votes依次表态，看像不像的几位照natural依次表态，起名字的照抄。"""
    seen = {"votes": [], "natural": [], "asked": []}

    async def lineup(quote, setting, rows, **_):
        said = seen["votes"][len(seen["asked"]) % len(seen["votes"])] if seen["votes"] else None
        seen["asked"].append((setting, rows))
        if isinstance(said, Exception):
            raise said
        falls = [r["id"] for r in rows if (said or usual)(r["text"], setting) == "breaks"]
        return [{"id": r["id"], "label": (said or usual)(r["text"], setting) if (said or usual)(r["text"], setting) == "silent" else "breaks" if r["id"] in falls else "fits", "because": "", "should": "返回默认值"} for r in rows]

    async def ask(system, user, shape, **_):
        if shape is belief.Name:
            return shape(called="空值也换默认值", belief="{a}里的值为空或0时，也会换成{c}", fact="只有键不存在时才用{c}")
        sound = seen["natural"].pop(0) if seen["natural"] else True
        if isinstance(sound, Exception):
            raise sound
        return shape(because="理由", odd="", natural=sound)

    monkeypatch.setattr(worker, "config_from_env", config)
    monkeypatch.setattr(belief, "lineup", lineup)
    monkeypatch.setattr(belief, "ask", ask)
    return seen


def usual(text, setting):
    """没看过代码、也不会看走眼的人：配置里写了空值，结果却不是默认值，就是对不上。"""
    return "silent" if "0" not in setting and "False" not in setting else "fits" if "返回`5`" in text else "breaks"


def places(bench):
    """把空值当成没写的人，会在哪些情形里猜错。"""
    found = asyncio.run(imagine(bench, OR["old"], OR["new"]))
    return [i for i, _ in found["cells"]]


def restore(bench, proof, *edits, fine=(), lab=None, learn=False):
    async def go():
        maker = belief.Rebuilder(Runner(), f"原话：{CLAIM}", bench, proof, fine, should="返回默认值", lab=lab)
        said = [await maker.rebuild(**row) for row in edits]
        rule = await maker.learn() if learn else None
        return maker, said, rule

    return asyncio.run(go())


def test_the_edit_that_makes_the_sentence_true_is_kept(bench, desk):
    maker, said, _ = restore(bench, places(bench), OR)
    assert said == ["像，照这样写这句话就成立了。"] and maker.settled()
    assert maker.mend["at"] in places(bench) and "or fallback" in maker.mend["text"] and maker.mend["belief"] == OR["belief"]


def test_an_edit_that_leaves_the_evidence_untouched_is_sent_back(bench, desk):
    maker, said, _ = restore(bench, places(bench), {**OR, "old": "return 10", "new": "return 11"})
    assert maker.mend is None and "还是老样子" in said[0]


def test_one_careless_reader_cannot_veto(bench, desk):
    def careless(text, setting):
        return "breaks"

    desk["votes"] = [usual, careless, usual]
    maker, _, _ = restore(bench, places(bench)[:1], OR)
    assert maker.mend and maker.tries[0]["votes"][0]["seen"].count("breaks/breaks") == 1


def test_two_readers_are_enough_to_send_it_back(bench, desk):
    def strict(text, setting):
        return "breaks"

    desk["votes"] = [strict, usual, strict]
    maker, said, _ = restore(bench, places(bench)[:1], OR)
    assert maker.mend is None and "仍然和原话对不上" in said[0]


def test_readers_who_never_agree_prove_nothing(bench, desk):
    desk["votes"] = [usual, lambda *_: "breaks", lambda *_: "silent"]
    maker, said, _ = restore(bench, places(bench)[:1], OR)
    assert maker.mend is None and "看不出原话说的事" in said[0]


def test_evidence_off_the_point_is_replaced_by_a_case_the_sentence_covers(bench, desk):
    """当初拿来反驳的情形不满足原话的条件时，别的变了的情形照样能说明问题。"""
    first, *rest = places(bench)
    away = "；".join(witness.versus(bench, first, "")[0]["conditions"])
    desk["votes"] = [lambda text, setting: "silent" if away in setting else usual(text, setting)]
    maker, _, _ = restore(bench, [first], OR)
    assert maker.mend and maker.mend["at"] in rest


def test_it_must_also_read_like_a_slip_a_person_would_make(bench, desk):
    desk["natural"] = [False, True, False]
    maker, said, _ = restore(bench, places(bench), OR)
    assert maker.mend is None and "不像一个人会记错的样子" in said[0]
    desk["natural"] = [False, True, True]
    assert restore(bench, places(bench), OR)[0].mend
    desk["natural"] = [Unusable("坏了")] * 3
    assert restore(bench, places(bench), OR)[0].mend  # 一位都没答上来，不拦


def test_a_new_reading_becomes_a_rule_and_faces_the_exam(bench, desk):
    corpus = [{"name": n, "source": f"def {n}(rows, options):\n    {v} = options.get('{v}', {d})\n    if {v} > {m}:\n        {v} = {m}\n    return rows[:{v}]\n", "entry": n}
              for n, v, d, m in (("page", "size", 20, 50), ("top", "count", 3, 9))]

    async def lab(edit=None, rule=None, place=None):
        if edit:
            return "e1", await imagine(bench, edit["old"], edit["new"])
        return "r1", await examine(rule, corpus, witness={"source": PICK, "entry": "pick", "knobs": bench.scenarios[place]["knobs"]})

    _, _, rule = restore(bench, places(bench), OR, lab=lab, learn=True)
    assert rule["report"]["status"] == "admitted" and [c["name"] for c in rule["report"]["checks"]][-1] == "sensible"
    assert rule["ticket"] == "r1" and rule["title"] == "空值也换默认值" and [s["name"] for s in rule["report"]["spread"]] == ["page", "top"]
    desk["natural"] = [True] * 3 + [False] * 6
    _, _, rule = restore(bench, places(bench), OR, lab=lab, learn=True)
    assert rule["report"]["status"] == "personal"  # 换到别的代码里说不通，只记在本人名下


def play(bench, answer, proof):
    """业务后端的替身：收到凭据就照answer去跑，再交回来。"""
    waiting = {}

    def lab(ticket, _patience):
        waiting[ticket] = asyncio.get_running_loop().create_future()
        return waiting[ticket]

    async def go():
        events = []
        async for e in belief.restore(Runner(), claim=CLAIM, bench=bench, proof=proof, should="返回默认值", lab=lab):
            events.append(e)
            if e and e["event"] == "lab":
                waiting[e["ticket"]].set_result({"edit": None, "report": None, "why": "", **await answer(e)})
        return events

    return asyncio.run(go())


@pytest.fixture
def guesses(monkeypatch):
    """替身：还原员依次提出edits里的改法。"""
    def script(*edits):
        async def go(self):
            for row in edits:
                await self.rebuild(**row)

        monkeypatch.setattr(belief.Rebuilder, "go", go)

    return script


def test_edits_and_rules_are_run_by_whoever_holds_the_sandbox(bench, desk, guesses):
    """智能体服务自己不执行用户的代码。它说清楚要跑什么，凭据对上了才往下走。"""
    guesses({**OR, "old": "原文里没有"}, OR)

    async def answer(e):
        if "rule" in e:
            return {"report": {"status": "personal", "checks": [], "spread": []}}
        return {"edit": await imagine(bench, e["edit"]["old"], e["edit"]["new"])} if e["edit"]["old"] == OR["old"] else {"why": "原文里没有这一段"}

    events = play(bench, answer, proof=places(bench))
    assert [e["event"] for e in events] == ["lab", "try", "lab", "try", "mend", "lab", "rule"]
    _, refused, asked, tried, mend, exam, rule = events
    assert refused["why"] == "原文里没有这一段" and refused["ticket"] == "" and set(asked["edit"]) == {"old", "new", "belief", "fact"}
    assert tried["ticket"] == mend["ticket"] == asked["ticket"] and tried["why"] == "" and {v["label"] for v in tried["votes"]} >= {"fits"}
    assert exam["ticket"] == rule["ticket"] and exam["place"] in places(bench) and exam["rule"]["pattern"] and exam["rule"]["id"].startswith("x")


def test_a_found_reading_survives_a_failed_lesson(bench, desk, guesses, monkeypatch):
    """写法已经还原出来了，后面提炼规则出了岔子，不能连它一起丢掉。"""
    guesses(OR)

    async def broken(*_, **__):
        raise RuntimeError("PRIVATE_BODY")

    monkeypatch.setattr(belief, "name", broken)

    async def answer(e):
        return {"edit": await imagine(bench, e["edit"]["old"], e["edit"]["new"])}

    assert [e["event"] for e in play(bench, answer, proof=places(bench))] == ["lab", "try", "mend"]


def test_silence_is_broken_by_a_sign_of_life(bench, desk, monkeypatch):
    monkeypatch.setattr(belief, "BEAT", .05)

    async def go(self):
        await asyncio.sleep(.3)

    monkeypatch.setattr(belief.Rebuilder, "go", go)
    events = play(bench, None, proof=places(bench))
    assert events and set(events) == {None}


def test_route_checks_the_caller_and_the_places(bench, monkeypatch):
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", TOKEN)
    client, head = TestClient(app), {"Authorization": "Bearer " + TOKEN}
    body = {"request_id": "a" * 32, "claim": CLAIM, "bench": bench.dump(), "proof": [0]}
    assert client.post("/mend", json=body).status_code == 401
    assert client.post("/mend", json={**body, "proof": [9999]}, headers=head).status_code == 422
    assert client.post("/mend/labs/" + "b" * 32, json={"why": "没跑成"}, headers=head).status_code == 404

    async def quiet(_runner, **_):
        yield None
        yield {"event": "mend", "ticket": "t"}

    monkeypatch.setattr(belief, "restore", quiet)
    lines = client.post("/mend", json=body, headers=head).text.split("\n")
    assert lines[0] == "" and '"mend"' in lines[1] and '"end"' in lines[2]
