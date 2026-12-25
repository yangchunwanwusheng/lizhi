import time


def fetch_order(client, order_id, tries=3):
    """查一笔订单，给客服智能体当工具用。"""
    for n in range(tries):
        try:
            return client.get("/orders/" + order_id, timeout=2)
        except TimeoutError:
            if n == tries - 1:
                raise
            time.sleep(0.2 * 2 ** n)
