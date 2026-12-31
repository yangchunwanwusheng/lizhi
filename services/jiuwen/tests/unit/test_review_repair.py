"""第二次结构检查仍不通过就拒绝判定，不能把格式失败转成支持。"""

import asyncio
from types import SimpleNamespace

import pytest

from agents import ask, readers


@pytest.mark.parametrize("last", ['{"items":[]}', 'not JSON'])
def test_careful_review_uses_schema_to_repair_malformed_thinking_output(monkeypatch, last):
    from openjiuwen.core.foundation import llm

    configured = []
    replies = iter(["truncated {", last])

    class Model:
        def __init__(self, client, config):
            self.config = config

        async def invoke(self, messages, **kwargs):
            configured.append(self.config)
            return SimpleNamespace(content=next(replies))

    monkeypatch.setattr(llm, "Model", Model)
    monkeypatch.setattr(llm, "ModelRequestConfig", lambda **kwargs: kwargs)
    monkeypatch.setattr(ask, "config_from_env", lambda: (SimpleNamespace(api_base="local"), SimpleNamespace(model_name="local")))
    monkeypatch.setattr(ask, "takes_switches", lambda base: True)
    review = readers.review("有限定条件的原话", [{"id": "a", "text": "一次运行"}], think=1000)
    if last == "not JSON":
        with pytest.raises(ask.Unusable):
            asyncio.run(review)
    else:
        assert asyncio.run(review) == []
    first, second = configured
    assert first["enable_thinking"] and first["max_tokens"] == 2500
    assert not second["enable_thinking"] and second["max_tokens"] == 1500
    assert second["response_format"]["json_schema"]["strict"]
