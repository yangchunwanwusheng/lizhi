# Verifies a webhook, ignores repeats, then hands it over.
async def handle_webhook(event: dict, signature: str, signer, seen, handler) -> int:
    """签名不对拒绝，处理过的直接应答，处理失败让对方重发。"""
    if not signer.verify(event, signature):
        return 401
    if await seen.contains(event["id"]):
        return 200
    try:
        await handler.process(event)
    except Exception:
        return 500
    await seen.add(event["id"])
    return 200
