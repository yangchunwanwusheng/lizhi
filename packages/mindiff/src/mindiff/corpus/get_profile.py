# Reads a user profile through the cache.
async def get_profile(user_id: str, cache, db, ttl: int = 300):
    """缓存没有就查数据库，查到再写回缓存。"""
    cached = await cache.get(f"profile:{user_id}")
    if cached:
        return cached
    row = await db.fetch_one(user_id)
    if row is None:
        return None
    await cache.set(f"profile:{user_id}", row, ttl=ttl)
    return row
