import asyncio


# Retries only when the other side is slow, waiting longer each time.
async def call_with_retry(client, payload: dict, attempts: int = 3) -> dict:
    """只在超时的时候重试，每次等待时间翻倍。"""
    for attempt in range(attempts):
        try:
            return await client.post("/v1/jobs", json=payload, timeout=10)
        except TimeoutError:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(2**attempt)
