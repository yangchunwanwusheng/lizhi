# Summarises a long document piece by piece, then merges the pieces.
async def summarize_long(document: str, llm, limit: int = 3000) -> str:
    """短文直接总结，长文分段总结后再合并一次。"""
    if len(document) <= limit:
        return await llm.summarize(document)
    parts = []
    for start in range(0, len(document), limit):
        parts.append(await llm.summarize(document[start : start + limit]))
    return await llm.merge(parts)
