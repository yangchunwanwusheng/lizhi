"""示例：只在超时的时候重试。很多人看完会记成“出错就重试”。"""
import asyncio


async def call_model(client, payload, attempts=3):
    for attempt in range(attempts):
        try:
            return await client.post("/v1/chat", json=payload, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2**attempt)
