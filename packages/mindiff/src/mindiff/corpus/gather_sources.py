import asyncio


# Asks every source at once and keeps whatever came back.
async def gather_sources(query: str, web, docs, wiki) -> dict:
    """三个来源同时查，失败的那个不影响其他。"""
    results = await asyncio.gather(web.search(query), docs.search(query), wiki.search(query), return_exceptions=True)
    found, failed = [], 0
    for result in results:
        if isinstance(result, Exception):
            failed += 1
            continue
        found.extend(result)
    if failed == len(results):
        raise RuntimeError("all sources failed")
    return {"items": found, "partial": failed > 0}
