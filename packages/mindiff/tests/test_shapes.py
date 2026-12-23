"""真人项目里常见的几种写法：指数退避、客户端和缓存、模型回复、按行读的配置、共用的默认值。都要能问，而且说得准。"""

import asyncio
import re

from mindiff import build_bench, build_deck, witness

BACKOFF = '''
async def send(client, payload, max_tries: int = 4):
    tries = 0
    while True:
        try:
            return await client.post("/notify", json=payload)
        except ConnectionError:
            tries += 1
            if tries >= max_tries:
                raise
            await asyncio.sleep(2 ** tries)
'''
CHAT = '''
from openai import AsyncOpenAI, RateLimitError

client = AsyncOpenAI()


async def chat(messages, model="qwen-plus", max_retries=3):
    for attempt in range(max_retries):
        try:
            reply = await client.chat.completions.create(model=model, messages=messages)
            return reply.choices[0].message.content
        except RateLimitError:
            await asyncio.sleep(2 ** attempt)
    raise RuntimeError("too many retries")
'''


def bench_of(source, entry):
    return asyncio.run(build_bench(source, entry))


def told(bench):
    return [witness.told(bench, i) for i in range(len(bench.scenarios))]


def test_backoff_retry_shows_both_a_late_success_and_the_final_error():
    """每次失败多等一倍的重试：有一版去掉了次数上限，会一直等下去，不能因为它就整个不让问。"""
    bench = bench_of(BACKOFF, "send")
    rows = told(bench)
    assert any("`client.post`前3次都抛出`ConnectionError`，第4次返回" in r and "一共被调用4次" in r and "然后抛出" not in r for r in rows)
    assert any("每次都抛出`ConnectionError`" in r and "一共被调用4次" in r and "然后抛出`ConnectionError`" in r for r in rows)
    endless = [bench.outcomes[c]["o"] for s in bench.scenarios for c in s["cells"].values()]
    assert "loop" in endless  # 没有上限的那一版
    assert asyncio.run(build_deck(BACKOFF, "send")).variants


def test_an_empty_answer_after_a_failure_is_not_called_the_same_again():
    """先失败、后来给回一个空的，不能说成“第1次抛出，之后每次都像这样”。"""
    assert not any(re.search(r"抛出`\w+`，之后每次都像这样", r) for r in told(bench_of(CHAT, "chat")))
