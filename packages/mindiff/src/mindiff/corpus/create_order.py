# Creates an order once per request id, even if the client retries.
async def create_order(request_id: str, items: list, db, payments) -> dict:
    """同一个请求编号只下一次单，重复请求返回原订单。"""
    existing = await db.find_order(request_id)
    if existing:
        return existing
    if not items:
        raise ValueError("empty order")
    order = await db.insert_order(request_id, items)
    try:
        await payments.charge(order["id"], order["total"])
    except ConnectionError:
        await db.mark(order["id"], "payment_unknown")
        raise
    await db.mark(order["id"], "paid")
    return order
