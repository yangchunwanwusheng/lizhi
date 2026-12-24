"""学习用的班子：三个角色各看各的，关口、排练和裁定由业务后端做，中途断了能收干净。"""

import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient
from openjiuwen.core.multi_agent.team_runtime.message_bus import MessageBus
from openjiuwen.core.multi_agent.team_runtime.team_runtime import TeamRuntime
from openjiuwen.core.runner.runner import Runner

import coach.entry
from agents.ask import Unusable
from coach import crew, training
from server import app, runtime

TOKEN = "synthetic-jiuwen-test-credential-0000"
HEAD = {"Authorization": f"Bearer {TOKEN}"}
BECAUSE = "教练的理由只有教练自己和后端知道"
LINES = [{"id": "t1", "stage": "项目经历", "asked": "你在订单台里做了什么？", "said": "我负责超时重试，提交前先查缓存。", "did": "", "signs": []},
         {"id": "t2", "stage": "项目经历", "asked": "那缓存失效之后订单状态怎么保持一致？", "said": "这个我说不上来。", "did": "", "signs": ["说不上来"]},
         {"id": "t3", "stage": "项目经历", "asked": "哪一行做了减一？", "said": "", "did": "难一点", "signs": ["要难一点的"]}]
HOW = "把问题放进一个具体的情形里"
PAST = [{"asked": "怎么保证一致性？", "said": "这个我说不上来。", "went": "stuck"}, {"asked": "你先查哪儿？", "said": "先查缓存。", "went": "open"}]
MENU = [{"knob": "form", "value": "scene", "about": "换成具体场景来问", "seen": ["t2", "t3"]}, {"knob": "hint", "value": "example", "about": "卡住时先举例子", "seen": ["t2"]}]


def body(**more):
    return {"request_id": "a" * 32, "lines": LINES, "using": ["一次只问一句短的"], "told": ["一次问短一点"], "menu": MENU, "slots": 3, "most": 3, **more}


@pytest.fixture
def stage(monkeypatch):
    """替身：教练照剧本交，考官照look选。记下总线上每条消息、每个角色收到的全文。"""
    monkeypatch.setenv("JIUWEN_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("API_BASE", "http://not-called.invalid/v1")
    for key in ("API_KEY", "BASE_URL"):
        monkeypatch.setenv(key, "http://not-called.invalid/v1")
    monkeypatch.setenv("MODEL", "stub")
    seen = {"ids": [], "bus": [], "coach": [], "examiner": [], "checker": [], "tools": [], "plan": [[("form", "scene")], []], "look": lambda first, second: "same",
            "check": lambda first, second: "first" if first.startswith("换过") else "second"}

    async def tell_agent(self, query):
        seen["coach"].append(query)
        for knob, value in seen["plan"][len(seen["coach"]) - 1]:
            seen["tools"].append(await self.propose(knob, value, BECAUSE, [{"turn": "t2", "quote": "这个我说不上来"}]))

    async def ask(system, user, shape, **_):
        who = "checker" if system == crew.CHECKER else "examiner"
        seen[who].append(user)
        first, second = re.search(r"first：(.*)\nsecond：(.*)", user).groups()
        found = seen["check" if who == "checker" else "look"](first, second)
        if isinstance(found, Exception):
            raise found
        return shape(because="看着更好答", pick=found)

    real = MessageBus.send

    async def send(self, message, recipient, sender=None, **more):
        reply = await real(self, message, recipient, sender=sender, **more)
        seen["bus"].append((recipient.split("_")[1], message, reply))
        return reply

    def register(self, card, provider, *, real=TeamRuntime.register_agent):
        seen["ids"].append(card.id)
        return real(self, card, provider)

    monkeypatch.setattr(crew.Finder, "tell_agent", tell_agent)
    monkeypatch.setattr(crew, "ask", ask)
    monkeypatch.setattr(MessageBus, "send", send)
    monkeypatch.setattr(TeamRuntime, "register_agent", register)
    monkeypatch.setattr(coach.entry, "PATIENCE", 5)
    with TestClient(app) as http:
        seen["http"] = http
        yield seen


def run(seen, *, gate=lambda idea: "", rows=None, kept=True, request=None, drop=(), slots=None):
    """扮演业务后端：收到什么事就办什么事，再交回去。"""
    steps, http = [], seen["http"]
    rows = rows or [{"asked": "你在订单台里做了什么？", "said": f"第{n}个时刻他说的话", "before": f"原来的问法{n}", "after": f"换过的问法{n}", "breach": "", "even": False, "shows": None, "past": PAST} for n in range(3)]
    with http.stream("POST", "/coach", json=request or body(), headers=HEAD) as reply:
        assert reply.status_code == 200, reply.read()
        for text in reply.iter_lines():
            if not text.strip():
                continue
            step = json.loads(text)
            steps.append(step)
            if step["event"] != "lab" or step["ask"] in drop:
                continue
            if step["ask"] == "gate":
                why = gate(step["idea"])
                found = {"id": step["ticket"], "why": why, "tell": why and why + "：t2里没有这句", "slots": 0 if why else len(rows) if slots is None else slots, "how": "" if why else HOW}
            elif step["ask"] == "play":
                found = rows[step["slot"]]
            else:
                found = {"kept": kept}
            assert http.post(f"/coach/labs/{step['ticket']}", json=found, headers=HEAD).status_code == 200
    return steps


def votes(steps, about="fit"):
    return [(s["slot"], s["first"], s["pick"]) for s in steps if s["event"] == "vote" and s["about"] == about]


def test_each_moment_is_judged_twice_with_places_swapped(stage):
    stage["look"] = lambda first, second: "first" if first.startswith("换过") else "second"
    steps = run(stage)
    twice = sorted([(n, *pair) for n in range(3) for pair in (("before", "second"), ("after", "first"))])
    assert sorted(votes(steps)) == twice and sorted(votes(steps, "change")) == twice
    assert [s["ask"] for s in steps if s["event"] == "lab"].count("settle") == 1
    assert steps[-1]["event"] == "end"


def test_nobody_receives_what_they_should_not_see(stage):
    stage["plan"] = [[("form", "scene")], [("hint", "example")], []]
    run(stage)
    by = {}
    for who, message, reply in stage["bus"]:
        by.setdefault(who, []).append((message, reply))
    # 考官：只有对方这一场的原话、他提过的要求和两句话。没有编号、旋钮、理由，也看不出哪句是新的。
    assert len(by["examiner"]) == 12
    for message, _ in by["examiner"]:
        assert message.keys() == {"asked", "said", "past", "wishes", "first", "second"}
        assert all(p.keys() == {"asked", "said", "went"} for p in message["past"])
    heard = "\n".join([json.dumps([m for m, _ in by["examiner"]], ensure_ascii=False), *stage["examiner"]])
    for secret in (BECAUSE, "换成具体场景来问", "scene", "example", "form", "新", "before", "after", "t2", "idea", "slot"):
        assert secret not in heard, secret
    # 核对员：只有要求和两句话。不知道是给谁用的，也不知道哪句是新的。
    assert len(by["checker"]) == 12
    for message, _ in by["checker"]:
        assert message.keys() == {"how", "first", "second"} and message["how"] == HOW
    heard = "\n".join([json.dumps([m for m, _ in by["checker"]], ensure_ascii=False), *stage["checker"]])
    for secret in (BECAUSE, "他说的话", "说不上来", "一次问短一点", "before", "after", "t2", "idea", "slot"):
        assert secret not in heard, secret
    # 教练：看不到任何一句排练的话，也不知道上一条是赢是输。
    told = "\n".join([json.dumps([[m, r] for m, r in by["coach"]], ensure_ascii=False), *stage["coach"], *stage["tools"]])
    for secret in ("原来的问法", "换过的问法", "first", "second", "更合适的一句", "赢", "输", "平", "考官", "核对", HOW, "score", "pick"):
        assert secret not in told, secret
    assert by["coach"][1][0] == {"more": True}
    # 排练员：只知道把第几条放到第几个时刻，不知道理由和旋钮。
    for message, _ in by["rehearser"]:
        assert message.keys() == {"idea", "slot"}


@pytest.mark.parametrize("extra", [{"because": BECAUSE}, {"new": "second"}, {"idea": "a" * 32}])
def test_a_message_with_one_extra_field_never_leaves(extra):
    with pytest.raises(ValueError):
        crew.Pair(asked="问", said="答", past=[], wishes=[], first="甲", second="乙", **extra)
    with pytest.raises(ValueError):
        crew.Rehearse(idea="a" * 32, slot=0, **{k: v for k, v in extra.items() if k != "idea"} or {"x": 1})


def test_rejected_idea_goes_back_to_the_coach_with_the_reason_and_is_not_rehearsed(stage):
    stage["plan"] = [[("form", "scene")], []]
    steps = run(stage, gate=lambda idea: "依据在原话里找不到")
    assert stage["tools"] == ["没交成：依据在原话里找不到：t2里没有这句。"]
    assert "他说：这个我说不上来。" in stage["coach"][0] and "他按了按钮：难一点" in stage["coach"][0]
    assert not [s for s in steps if s.get("ask") == "play"] and steps[-1]["event"] == "end"


def test_the_same_idea_cannot_fail_the_gate_over_and_over(stage):
    """试面的那一场，同一条因为同一个理由连交了四遍。交错两次就放下，不再占用后端。"""
    stage["plan"] = [[("form", "scene")] * 4 + [("hint", "example")], []]
    steps = run(stage, gate=lambda idea: "依据在原话里找不到" if idea["knob"] == "form" else "")
    assert [s["idea"]["knob"] for s in steps if s.get("ask") == "gate"] == ["form", "form", "hint"]
    assert "已经两次没交成" in stage["tools"][2] and stage["tools"][-1] == "收下了。"


@pytest.mark.parametrize("kept", [True, False])
def test_only_admitted_ideas_stay_for_the_next_round(stage, monkeypatch, kept):
    from coach import training

    states = []
    real = training.FromCoach.update

    async def update(self, *args, **more):
        states.append(self.agent.habits.kept)
        return await real(self, *args, **more)

    monkeypatch.setattr(training.FromCoach, "update", update)
    stage["plan"] = [[("form", "scene")], [("hint", "example")], []]
    steps = run(stage, kept=kept)
    first, second = [s["ticket"] for s in steps if s.get("ask") == "gate"]
    assert states == ([(), (first,), (first, second)] if kept else [(), (), ()])


def test_breached_or_identical_lines_are_not_sent_to_the_examiner(stage):
    rows = [{"asked": "问", "said": "答", "before": "一样", "after": "一样", "breach": "", "even": True, "shows": None, "past": []},
            {"asked": "问", "said": "答", "before": "旧", "after": "你答得不错", "breach": "当场评判了你的回答", "even": False, "shows": None, "past": []}, {"lost": True}]
    steps = run(stage, rows=rows)
    assert not stage["examiner"] and not stage["checker"] and not votes(steps) and steps[-1]["event"] == "end"


def test_lines_that_did_not_follow_the_approach_never_reach_the_examiner(stage):
    """没照着变的不请考官，前后不一致也当没变。能数出来的由后端说了算，不问核对员。"""
    stage["look"] = lambda first, second: "first" if first.startswith("换过") else "second"
    stage["check"] = lambda first, second: "first"
    steps = run(stage)
    assert len(votes(steps, "change")) == 6 and not votes(steps) and steps[-1]["event"] == "end"
    row = {"asked": "问", "said": "答", "before": "原来的问法", "after": "换过的问法", "breach": "", "even": False, "past": []}
    stage["coach"].clear()
    steps = run(stage, rows=[{**row, "shows": True}, {**row, "shows": False}, {**row, "shows": True}])
    assert not votes(steps, "change") and {s for s, *_ in votes(steps)} == {0, 2}


def test_the_examiner_is_not_asked_when_one_line_is_much_longer(stage):
    """真实模型量出来考官偏爱长句子。后端说这一处的票不算数，就不问它，也不花这个钱；变没变照样核对。"""
    row = {"asked": "问", "said": "答", "before": "原来的问法", "after": "换过的问法", "breach": "", "even": False, "past": []}
    steps = run(stage, rows=[{**row, "shows": True, "judge": False}, {**row, "shows": None, "judge": False}, {**row, "shows": None, "judge": True}])
    assert {s for s, *_ in votes(steps)} <= {2} and {s for s, *_ in votes(steps, "change")} == {1, 2}
    assert len(stage["examiner"]) == 2 and steps[-1]["event"] == "end"


def test_an_idea_with_nothing_to_compare_skips_rehearsal_and_examiner(stage):
    """后端说没有要比的时刻（等人的时长、或者对照组），就不排练也不请考官，接着找下一条。"""
    stage["plan"] = [[("form", "scene")], [("hint", "example")], []]
    steps = run(stage, slots=0)
    assert [s["ask"] for s in steps if s["event"] == "lab"] == ["gate", "gate"] and not stage["examiner"] and steps[-1]["event"] == "end"


def test_a_moment_that_shows_nothing_is_replaced_by_a_spare_one(stage):
    """两次说的一样就比不出什么，换备用的时刻；备用的用完就算了，不会一直试下去。"""
    stage["look"] = lambda first, second: "first" if first.startswith("换过") else "second"
    row = {"asked": "问", "said": "答", "before": "原来的问法", "after": "换过的问法", "breach": "", "even": False, "shows": None, "past": []}
    same = {**row, "after": "原来的问法", "even": True}
    steps = run(stage, rows=[row, same, row, same, row])
    played = [s["slot"] for s in steps if s.get("ask") == "play"]
    assert sorted(played) == [0, 1, 2, 3, 4] and {s for s, *_ in votes(steps)} == {0, 2, 4}
    stage["coach"].clear()
    steps = run(stage, rows=[same] * 5)
    assert len([s for s in steps if s.get("ask") == "play"]) == 5 and not votes(steps) and steps[-1]["event"] == "end"


def test_examiner_outage_is_reported_and_everything_is_returned(stage):
    stage["look"] = lambda *_: Unusable("坏了")
    steps = run(stage)
    assert steps[-1] == {"event": "failed", "why": "failed", "usage": {}}
    ids = {i for i in stage["ids"]}
    assert len(ids) == 4 and not any(stage["http"].portal.call(gone, i) for i in ids)


async def gone(agent_id):
    return await Runner.resource_mgr.get_agent(agent_id=agent_id)


def test_cancelling_midway_leaves_no_task_behind(stage):
    """业务后端断开或场次被删：等着的事全部收掉，不再向任何人发消息。"""
    assert stage["http"].portal.call(cut_off) == []


async def cut_off():
    before, waiting = asyncio.all_tasks(), asyncio.Event()

    def lab(ticket):
        async def never():
            waiting.set()
            await asyncio.Event().wait()
        return never()

    async with crew.Crew(runtime.runner, lab) as team:
        work = asyncio.create_task(training.learn(team, crew.Session(lines=LINES, using=[], told=[], menu=MENU), wishes=[], slots=3, most=3))
        await waiting.wait()
        work.cancel()
        with pytest.raises(asyncio.CancelledError):
            await work
    await asyncio.sleep(0.3)
    return [t.get_name() for t in asyncio.all_tasks() - before if not t.done()]


def test_backend_going_silent_ends_the_study_with_a_timeout(stage, monkeypatch):
    monkeypatch.setattr(coach.entry, "PATIENCE", 0.3)
    assert run(stage, drop=("gate",))[-1]["why"] == "timeout"


def test_entries_need_the_service_credential(stage):
    http = stage["http"]
    assert http.post("/coach", json=body()).status_code == 401
    assert http.post("/coach/labs/" + "a" * 32, json={}).status_code == 401
    assert http.post("/coach/labs/" + "a" * 32, json={}, headers=HEAD).status_code == 404
    assert http.post("/coach", json=body(extra=1), headers=HEAD).status_code == 422
    assert http.post("/coach/turns", json={"request_id": "x", "purpose": "question", "claim": "c", "evidence": [{"id": "a", "path": "p", "excerpt": "e"}]}, headers=HEAD).status_code == 422


def test_rehearsal_runs_the_live_graph_without_taking_a_live_seat(stage, monkeypatch):
    import server

    ran = []

    async def execute(request):
        ran.append((request.purpose, server.capacity._value))
        return {"action": "ask", "line": "x", "usage": {}}

    monkeypatch.setattr(runtime, "execute", execute)
    ok = stage["http"].post("/coach/turns", json={"request_id": "r1", "purpose": "live_turn", "claim": "c", "evidence": [{"id": "a", "path": "p", "excerpt": "e"}]}, headers=HEAD)
    assert ok.status_code == 200 and ran == [("live_turn", 2)]
