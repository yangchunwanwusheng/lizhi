# Counts requests per key and rejects once the window is full.
def allow_request(key: str, store, limit: int = 60, window: int = 60) -> bool:
    """窗口内超过上限就拒绝，第一次访问时设置过期时间。"""
    count = store.incr(key)
    if count == 1:
        store.expire(key, window)
    return count <= limit
