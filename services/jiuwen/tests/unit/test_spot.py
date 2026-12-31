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
            return spot.Fair(he="", ran="", plan=fair == "plan", kind="wrong" if fair == "plan" else fair)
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


NAMED = ("只要请求出错就会重试三次", "def fetch_order(client, order_id, tries=3)", ["`order_id`是`'a'`", "`tries`是`3`", "`client.get`每次都抛出`ConnectionError`"], "调用`client.get`，然后抛出`ConnectionError`")
LEAKED = spot.Told(scene="请求出错且tries为3的时候", outcome="只发了一次就把`ConnectionError`抛出来了，没有重试")


def test_names_from_the_code_are_not_read_out(monkeypatch):
    """他听不懂tries是什么。带着原因重写一次。"""
    asked = scripted(monkeypatch, [LEAKED, GOOD], apart)
    assert asyncio.run(spot.tell(*NAMED)) == {**GOOD.model_dump(), "fair": "wrong"}
    assert len(asked) == 2 and "念了代码里的名字tries" in asked[1]


@pytest.mark.parametrize("second,heard", [(LEAKED, apart), (VAGUE, apart)], ids=["又念了一次", "重写反而听不明白"])
def test_a_true_line_is_not_lost_over_a_name(monkeypatch, second, heard):
    asked = scripted(monkeypatch, [LEAKED, second], heard)
    assert asyncio.run(spot.tell(*NAMED)) == {**LEAKED.model_dump(), "fair": "wrong"} and len(asked) == 2


@pytest.mark.parametrize("claim,outcome", [("tries是3的话会重试三次", "tries是3，只发了一次，没有重试"), (NAMED[0], "只返回了`{'tries': 3}`，没有重试"), (NAMED[0], "只发了一次，retries_left没有变，没有重试")],
                         ids=["他自己说的", "返回值里的", "别的词的一部分"])
def test_only_names_he_did_not_use_himself_count(monkeypatch, claim, outcome):
    asked = scripted(monkeypatch, [spot.Told(scene="连不上的时候", outcome=outcome)], apart)
    assert asyncio.run(spot.tell(claim, *NAMED[1:]))["outcome"] == outcome and len(asked) == 1


@pytest.mark.parametrize("fair", ["same", "unsure", "plan"])
def test_a_quibble_is_never_put_into_words(monkeypatch, fair):
    """大意对的、看不准的、说的是打算怎么改的，不去写“对不上”的话。"""
    asked = scripted(monkeypatch, [GOOD], apart, fair)
    assert asyncio.run(spot.tell(*ASKED)) == {"scene": "", "outcome": "", "fair": fair} and not asked


@pytest.mark.parametrize("plan", [True, False])
def test_what_he_would_write_is_not_taken_for_what_the_code_does(monkeypatch, plan):
    """他说打算怎么改，跑现在的代码只会冤枉他。模型挑出来了也不要。"""

    async def ask(system, user, shape, **options):
        return spot.Heard(quote="先提交再发消息", claim="会先提交再发消息", changed=False, plan=plan)

    monkeypatch.setattr(spot, "ask", ask)
    heard = asyncio.run(spot.listen("要求不能丢，你会怎么改？", "那就先提交再发消息", "def f(): ..."))
    assert heard == ({"quote": "", "claim": "", "changed": False} if plan else {"quote": "先提交再发消息", "claim": "会先提交再发消息", "changed": False})


def test_the_one_who_weighs_it_knows_what_was_asked(monkeypatch):
    seen = {}

    async def ask(system, user, shape, **options):
        seen[shape] = user
        return spot.Fair(he="", ran="", plan=True, kind="wrong")

    monkeypatch.setattr(spot, "ask", ask)
    assert asyncio.run(spot.tell(*ASKED, "重试三次", "你会怎么改？")) == {"scene": "", "outcome": "", "fair": "plan"}
    assert seen.keys() == {spot.Fair} and seen[spot.Fair].startswith("面试官当时问：你会怎么改？")


CODE = """def send(client, payload):
    data = client.post(payload)
    return data[b"id"]
"""
BROKEN = ("会返回编号", "def send(client, payload)", ["`client.post`返回`{'id': 1}`"], "调用`client.post`，然后抛出`KeyError`")


def weighed(monkeypatch, *verdicts, drafts=(GOOD,)):
    """看得到代码的人依次给出这几种看法。返回每一步收到的内容。"""
    left, seen = list(verdicts), {"really": [], "told": []}

    async def ask(system, user, shape, **options):
        await asyncio.sleep(0)
        if shape is spot.Fair:
            return spot.Fair(he="", ran="", kind=seen.get("fair", "wrong"))
        if shape is spot.Really:
            seen["really"].append((user, options))
            return spot.Really(**dict(zip(("kind", "fake"), left.pop(0), strict=True)))
        if shape is spot.Told:
            seen["told"].append(user)
            return drafts[min(len(seen["told"]), len(drafts)) - 1]
        return spot.Echoed(wrong="", apart=True)

    monkeypatch.setattr(spot, "ask", ask)
    return seen


@pytest.mark.parametrize("verdicts", [[("no", "真的给回来的键是字节串"), ("yes", "")], [("yes", ""), ("part", "真的给回来的键是字节串，不会抛KeyError")]], ids=["主要靠替身", "最后抛的错是替身造成的"])
def test_an_error_made_by_a_stand_in_is_never_put_to_him(monkeypatch, verdicts):
    """替身给回来的字典键不对，才抛的KeyError。真跑起来不会这样，不能拿去说他错。代码里没写明要抛的错请两位看，有一位看出来就不说。"""
    seen = weighed(monkeypatch, *verdicts)
    assert asyncio.run(spot.tell(*BROKEN, code=CODE)) == {"scene": "", "outcome": "", "fair": "unsure"}
    assert len(seen["really"]) == 2 and not seen["told"] and seen["really"][0][0].startswith("代码：\n" + CODE) and seen["really"][0][1]["think"] == spot.THINK


@pytest.mark.parametrize(("code", "observed", "looks"), [
    ("def f(x):\n    return g(x)", "调用`g`，然后抛出`ConnectionError`", 0),  # 情形里安排好的错，代码没接住，用不着再看
    ("def f(x):\n    assert x\n    return g(x)", "抛出`AssertionError`", 1),
    ("def f(x):\n    raise errors.Missing(x)", "抛出`Missing`", 1),
    ("def f(x):\n    return g(x)['id']", "调用`g`，然后抛出`TypeError`", 2),  # 没写明要抛的，替身不像真东西时最容易这样
    ("def f(x):\n    return g(x)", "调用`g`，然后返回`None`", 1),
])
def test_how_many_look_at_the_code_again(monkeypatch, code, observed, looks):
    seen = weighed(monkeypatch, ("yes", ""), ("yes", ""))
    told = asyncio.run(spot.tell("会重试三次", "def f(x)", ["`x`是`None`", "`g`每次都抛出`ConnectionError`"], observed, code=code))
    assert told["fair"] == "wrong" and len(seen["really"]) == looks


def test_what_a_stand_in_gave_back_is_kept_out_of_the_words(monkeypatch):
    """说他错是对的，只是有几处是替身给的：告诉写话的人别念那几处。"""
    seen = weighed(monkeypatch, ("part", "'status'是替身的代号"))
    assert asyncio.run(spot.tell("没有时间就返回None", "def f(status)", ["`status.at`是`None`"], "返回`'status'`", code="def f(status): ..."))["fair"] == "wrong"
    assert "要念的话里不要出现它们" in seen["told"][0] and "'status'是替身的代号" in seen["told"][0]


def test_values_placed_for_other_functions_are_pointed_out(monkeypatch):
    seen = weighed(monkeypatch, ("yes", ""))
    asyncio.run(spot.tell("缺列就不跑那条规则", "def run(df)", ["`rules.a`返回`None`", "`rules.b`返回`{'ok': 1}`"], "调用`rules.a`、调用`rules.b`，然后返回`[None, {'ok': 1}]`", code="def run(df): ..."))
    assert "`None`、`{'ok': 1}`是试跑时替别处摆的返回值" in seen["told"][0]
    assert spot._placed(["`rules.a`返回`None`"], "调用`rules.a`，然后返回`None`") == [], "代码自己给回的空，不算"


def test_nobody_reads_the_code_again_for_a_quibble(monkeypatch):
    seen = weighed(monkeypatch, ("no", "x"), ("no", "x"))
    seen["fair"] = "same"
    assert asyncio.run(spot.tell(*ASKED, code=CODE))["fair"] == "same" and not seen["told"]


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

@pytest.mark.parametrize("quote,paraphrase,expected", [
    ("同一编号只要再次到达就一定不会扣款", "同一编号再次到达时不会扣款", "同一编号只要再次到达就一定不会扣款"),
    ("只有同一编号连续到达才会被合并", "同一编号再次到达会被合并", "只有同一编号连续到达才会被合并"),
    ("无论间隔多久都会命中缓存", "有效期内会命中缓存", "无论间隔多久都会命中缓存"),
    ("只有一次", "网络超时时只尝试一次", "网络超时时只尝试一次"),
    ("一定会重试", "网络超时时一定会重试", "网络超时时一定会重试"),
    ("这次我会加一行检查", "", ""),
])
def test_keep_condition_scope_of_complete_statements(monkeypatch, quote, paraphrase, expected):
    async def hear(*args, **kwargs):
        return spot.Heard(quote=quote, claim=paraphrase, changed=False)

    monkeypatch.setattr(spot, "ask", hear)
    got = asyncio.run(spot.listen("输入变化会有什么结果？", quote + "。", "def f(key): return key"))
    assert got["claim"] == expected
