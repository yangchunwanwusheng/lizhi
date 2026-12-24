"""旁听的人和说给他听的人：说走了样、听不出差别的都不用。"""

import asyncio

import pytest

from agents import spot

ASKED = ("失败了会重试三次", "def send(client, payload)", ["`client.post`每次都抛出`ConnectionError`"], "调用`client.post`，然后抛出`ConnectionError`")
GOOD = spot.Told(scene="每次都连不上的时候", outcome="只发了一次就把`ConnectionError`抛出来了，没有重试")
VAGUE = spot.Told(scene="每次都连不上的时候", outcome="请求接口后抛出了`ConnectionError`")


def scripted(monkeypatch, drafts, heard, fair="wrong"):
    asked = []

    async def ask(system, user, shape, **options):
        await asyncio.sleep(0)
        if shape is spot.Fair:
            return spot.Fair(he="", ran="", kind=fair)
        if shape is spot.Told:
            asked.append(user)
            return drafts[min(len(asked), len(drafts)) - 1]
        return heard(user.split("要念的话：")[1])

    monkeypatch.setattr(spot, "ask", ask)
    return asked


def apart(text):
    return spot.Echoed(wrong="", apart="没有重试" in text)


def test_words_are_used_only_when_the_difference_can_be_heard(monkeypatch):
    asked = scripted(monkeypatch, [VAGUE, GOOD], apart)
    assert asyncio.run(spot.tell(*ASKED)) == {**GOOD.model_dump(), "fair": "wrong"}
    assert len(asked) == 2 and "听不出哪里和他说的不一样" in asked[1] and "听不出" not in asked[0]


@pytest.mark.parametrize("heard", [lambda text: spot.Echoed(wrong="", apart=False), lambda text: spot.Echoed(wrong="没有重试", apart=True)], ids=["听不出差别", "和记录不符"])
def test_words_that_never_pass_are_dropped(monkeypatch, heard):
    asked = scripted(monkeypatch, [GOOD], heard)
    assert asyncio.run(spot.tell(*ASKED)) == {"scene": "", "outcome": "", "fair": "wrong"} and len(asked) == 2


@pytest.mark.parametrize("fair", ["same", "unsure"])
def test_a_quibble_is_never_put_into_words(monkeypatch, fair):
    """大意对的、看不准的，不去写“对不上”的话。"""
    asked = scripted(monkeypatch, [GOOD], apart, fair)
    assert asyncio.run(spot.tell(*ASKED)) == {"scene": "", "outcome": "", "fair": fair} and not asked


def test_the_listener_only_sees_the_changed_version_when_there_is_one(monkeypatch):
    seen = []

    async def ask(system, user, shape, **options):
        seen.append(user)
        return spot.Heard(quote="", claim="", changed=False)

    monkeypatch.setattr(spot, "ask", ask)
    asyncio.run(spot.listen("会怎样？", "会抛异常", "def f(): ..."))
    asyncio.run(spot.listen("会怎样？", "会抛异常", "def f(): ...", "def f(): pass"))
    assert "改动之后" not in seen[0] and "改动之后的样子" in seen[1]


def test_the_functions_are_numbered_when_he_did_not_say_which(monkeypatch):
    seen = []

    async def ask(system, user, shape, **options):
        seen.append(user)
        return spot.Pointed(quote="会抛异常", line="raise ValueError", n=2)

    monkeypatch.setattr(spot, "ask", ask)
    assert asyncio.run(spot.which("会怎样？", "会抛异常，对吗", ["def f(): ...", "def g(): ..."])) == {"quote": "会抛异常", "line": "raise ValueError", "n": 2}
    assert seen[0].index("【1】\ndef f") < seen[0].index("【2】\ndef g") < seen[0].index("他说：")
