"""“不会”“不知道”是在说自己，还是在讲程序。引路、换题和接话都靠这一处判断。"""

import pytest

from proofpilot.domain import guide, live_dialogue, turn_rules

HOW = "支付超时以后怎么保证不重复扣款？"
WILL = "第二次请求进来，会不会重试？"

UNABLE = [
    ("这个我不会。", HOW), ("不会", HOW), ("不知道。", HOW), ("我不知道。", WILL), ("不太清楚。", HOW),
    ("这块我不太了解。", HOW), ("嗯，这个我真的不知道。", HOW), ("我想不出来。", HOW), ("还是想不出来。", HOW),
    ("答不上来。", HOW), ("这个我答不上来，抱歉。", HOW), ("没思路。", HOW), ("我没什么头绪。", HOW), ("一时想不起来了。", HOW),
    ("我忘了。", HOW), ("记不清了。", HOW), ("具体我记不得了。", HOW), ("这题太难了，我不会。", HOW), ("不会，不知道怎么答。", HOW),
    ("不好意思，这个我不熟悉。", HOW), ("我有点懵。", HOW), ("脑子一片空白。", HOW), ("不知道该怎么说。", HOW), ("我不懂这个。", HOW),
    ("不确定。", WILL), ("这方面我不太会。", HOW), ("卡住了。", HOW), ("缓存这块我不太清楚。", HOW), ("这个真不会。", WILL),
    ("完全没概念。", HOW), ("说不上来。", HOW), ("不会。", "能拿当时的一个具体例子说说吗？"), ("I don't know.", "How do you avoid double charges?"),
    ("I'm not sure about that one.", "How do you avoid double charges?"), ("No idea.", "How do you avoid double charges?"),
]
ANSWERING = [
    ("金额要是0，那就直接抛异常了，不会往下走。", HOW), ("不会再往下执行了。", HOW), ("没有其他的处理。", HOW),
    ("不会重复扣款，因为有唯一键。", HOW), ("不会，它直接返回。", WILL), ("没做过压测，不过不会超时。", HOW),
    ("忘了释放锁的话会一直占着。", HOW), ("库里没有的话，不知道的键会返回None。", HOW), ("不会。", WILL),
    ("不会。", "这里有没有可能丢消息，会丢吗？"), ("不会的。", "库存会变成负数吗？"), ("前端不知道后端成没成功。", HOW),
    ("用户不清楚有没有付成功，所以会再点一次。", HOW), ("它不会重试。", WILL), ("不会重试，直接报错。", WILL),
    ("调用方不知道失败了。", HOW), ("第二次就不会写进去了。", HOW), ("不会丢，消息落库了。", HOW),
    ("我不太清楚用户会不会重复点，所以加了幂等键。", HOW), ("忘了加索引，后来查询就很慢。", HOW),
    ("下游不知道这是重发的，就又扣了一次。", HOW), ("没有别的分支，只有这一个判断。", HOW), ("不会，因为事务回滚了。", HOW),
    ("线程卡住以后别的请求也进不来。", HOW), ("模型不会的就转给人工。", HOW), ("系统不记得上次的状态，每次都重新算。", HOW),
    ("不会阻塞。", HOW), ("对方不会知道，日志里才看得到。", HOW), ("一般不会，除非主库挂了。", WILL),
    ("不知道的字段我直接丢掉。", HOW), ("没处理过的单子会进补偿队列。", HOW), ("记不住状态，所以要落库。", HOW),
    ("I don't know the key up front, so I hash it.", "How do you avoid double charges?"), ("No, it returns immediately.", "Does it retry?"),
]


@pytest.mark.parametrize(("said", "asked"), UNABLE)
def test_admitting_you_cannot_answer_is_heard_as_such(said, asked):
    assert guide.read(said, asked).stuck and guide.unable(said, asked)
    assert turn_rules.has_nothing_more(said, asked)


@pytest.mark.parametrize(("said", "asked"), ANSWERING)
def test_describing_what_the_program_will_not_do_is_an_answer(said, asked):
    heard = guide.read(said, asked)
    assert not heard.stuck and not heard.pure and not guide.unable(said, asked)
    assert not turn_rules.has_nothing_more(said, asked)
    assert "放一放" not in live_dialogue._acknowledge(live_dialogue._HEARD, said, 0, False, asked)


@pytest.mark.parametrize(("said", "asked"), [*UNABLE, ("这个说不上来，应该是先查库存吧。", HOW), ("没做过压测，不过不会超时。", HOW)])
def test_being_at_a_loss_leaves_a_trace_even_when_he_goes_on(said, asked):
    assert guide.at_a_loss(said, asked)


@pytest.mark.parametrize(("said", "asked"), [row for row in ANSWERING if not row[0].startswith("没做过")])
def test_an_answer_leaves_no_such_trace(said, asked):
    assert not guide.at_a_loss(said, asked)


@pytest.mark.parametrize("said", ["就这些。", "没有别的补充了。", "我说完了。", "没有了。", "先查单号再落库，就这些。", "这个我答过两遍了。", "这个我没做过。"])
def test_having_nothing_more_to_say_still_moves_on(said):
    assert turn_rules.has_nothing_more(said, HOW)


@pytest.mark.parametrize(("said", "kind"), [
    ("超时就等一下再重试。", "wait"), ("它会先等一下，拿到锁再往下执行。", "wait"), ("第一次失败会重复一遍请求。", "repeat"),
    ("前端不知道后端成没成功。", "decline"), ("不知道的键会返回空。", "decline"), ("忘了释放锁会一直占着。", "decline"),
])
def test_program_behaviour_does_not_open_a_control(said, kind):
    assert kind not in turn_rules.exchanges(said)


@pytest.mark.parametrize(("said", "kind"), [
    ("等一下，我想想。", "wait"), ("稍等。", "wait"), ("能重复一遍问题吗？", "repeat"), ("再说一遍。", "repeat"),
    ("这个我不知道。", "decline"), ("我不想聊这个。", "decline"), ("具体数字我忘了。", "decline"),
])
def test_real_requests_still_open_the_control(said, kind):
    assert kind in turn_rules.exchanges(said)


@pytest.mark.parametrize(("said", "asks"), [
    ("那我没算过这个数，只看了答案对不对。", ""), ("我会检查一下返回值对不对。", ""), ("上线前核对了金额对不对", ""),
    ("你看这样对不对？", "check"), ("帮我看看这样对不对？", "check"), ("我先锁再查，这样对不对？", "check"),
])
def test_describing_a_check_is_not_asking_for_one(said, asks):
    assert guide.read(said).asks == asks

