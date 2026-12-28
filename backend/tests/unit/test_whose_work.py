"""谁做的由本人说了算。更正里提到的那句错话，不能当成更正后的分工记下来。"""

from types import SimpleNamespace

import pytest

from proofpilot.domain import interview_control, turn_rules
from proofpilot.domain.candidate_materials import personal_scope

TARGET = SimpleNamespace(ownership="confirmed", contribution="我负责支付。", corrected=False, name="订单台", project_id="p1")


@pytest.mark.parametrize(("said", "duty"), [
    ("更正一下，不是由我负责前端页面，而是由队友负责。我只负责后端接口。", "后端接口"),
    ("更正一下，并不是我负责前端页面，我负责后端接口。", "后端接口"),
    ("更正一下，前端页面不归我负责，我负责的是后端接口。", "后端接口"),
    ("我更正一下，刚才说我负责前端页面，其实我只负责后端接口。", "后端接口"),
    ("更正一下，简历上写我负责前端页面，实际我负责后端接口。", "后端接口"),
    ("更正一下，我负责前端页面这句不对，我负责后端接口。", "后端接口"),
    ("更正一下，我负责前端页面是最早的计划，后来我只负责后端接口。", "后端接口"),
    ("前端页面不是由我做的，我只负责后端接口。", "后端接口"),
    # 肯定说出来的分工照旧认。
    ("更正一下，我负责检查订单有误的数据。", "检查订单有误的数据"),
    ("更正一下，是我负责前端页面。", "前端页面"),
    ("更正一下，前端页面由我负责，后端我只负责接口测试。", "接口测试"),
])
def test_the_part_he_takes_back_is_not_recorded_as_his(said, duty):
    assert interview_control.spoken_scope(said, None, TARGET)["responsibility"].endswith(duty)


@pytest.mark.parametrize("said", [
    "更正一下，不是由我负责前端页面，而是由队友负责。",
    "更正一下，前端页面不归我负责。",
    "说错了，刚才说我负责前端页面，那是队友做的。",
])
def test_with_no_part_of_his_own_left_nothing_is_made_up(said):
    assert interview_control.spoken_scope(said, None, TARGET) is None
    assert "role" in turn_rules.exchanges(said), "分不清就交给面试官听，不能当成一次普通作答"
    assert "页面" not in personal_scope(said)


@pytest.mark.parametrize(("said", "picked", "kept"), [
    ("更正一下，不是由我负责前端页面，而是由队友负责。", "我负责前端页面", "更正一下，不是由我负责前端页面，而是由队友负责"),
    ("说错了，刚才说我负责前端页面，那是队友做的。", "刚才说我负责前端页面", "说错了，刚才说我负责前端页面，那是队友做的"),
    ("更正一下，不是由我负责前端页面。我只负责后端接口。", "我负责前端页面", "我只负责后端接口"),
    ("更正一下，我负责后端接口。", "我负责后端接口", "我负责后端接口"),
    ("更正一下，检索是队友做的，我做的是切块。", "我做的是切块", "我做的是切块"),
])
def test_a_clipped_quote_cannot_turn_his_words_around(said, picked, kept):
    """模型只摘了半句，摘到的恰好是他否掉的那半句。"""
    assert interview_control.own_words(said, picked) == kept
    assert "前端" not in personal_scope(kept) or "前端" not in said


async def test_the_model_path_keeps_the_denial_too(monkeypatch):
    from test_guide_turns import say, setup

    said = "更正一下，前端页面不是由我负责的，那块是队友在做，接口联调的时候我也只是旁边看着，这个简历上没写清楚。"
    ctx = setup(monkeypatch)
    ctx[0]["interaction_policy"] = "host-v4"
    out, _ = await say(ctx, said, {"interaction": "role", "duty_quote": "我负责的", "line": "你实际做的是哪一段？"})
    switch = out["decision"].get("project_switch")
    assert switch is None or "不是由我负责" in switch["responsibility"]
