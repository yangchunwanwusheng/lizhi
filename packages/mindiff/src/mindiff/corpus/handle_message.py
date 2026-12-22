# Processes one queue message and decides what happens on failure.
async def handle_message(message: dict, worker, queue, max_tries: int = 3) -> str:
    """成功确认，失败重投，次数用完进死信队列。"""
    try:
        await worker.run(message["body"])
    except Exception:
        if message["tries"] + 1 >= max_tries:
            await queue.dead_letter(message)
            return "dead"
        await queue.requeue(message, delay=30)
        return "retry"
    await queue.ack(message)
    return "done"
