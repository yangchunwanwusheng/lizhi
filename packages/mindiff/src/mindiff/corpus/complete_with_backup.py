# Tries the main model first and switches only when it is slow or busy.
async def complete_with_backup(prompt: str, primary, backup, metrics) -> str:
    """主模型超时或限流时才换备用模型。"""
    try:
        return await primary.complete(prompt, timeout=20)
    except (TimeoutError, ConnectionError):
        metrics.increment("model.fallback")
    reply = await backup.complete(prompt, timeout=40)
    if not reply:
        raise RuntimeError("backup model returned nothing")
    return reply
