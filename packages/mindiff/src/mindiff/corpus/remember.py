# Stores a fact, or refreshes an almost identical one that already exists.
async def remember(user_id: str, fact: str, store, limit: int = 200) -> str:
    """已有相近的记忆就更新，否则新增，满了先删最旧的。"""
    similar = await store.search(user_id, fact, limit=1)
    if similar and similar[0]["score"] > 0.92:
        await store.update(similar[0]["id"], fact)
        return "updated"
    if await store.count(user_id) >= limit:
        await store.delete_oldest(user_id)
    await store.insert(user_id, fact)
    return "added"
