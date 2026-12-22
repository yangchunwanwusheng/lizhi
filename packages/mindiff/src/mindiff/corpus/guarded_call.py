# Skips a service that keeps failing until it has had time to recover.
def guarded_call(service, state: dict, clock, threshold: int = 3, cooldown: int = 30):
    """连续失败达到阈值就先不调，冷却之后再放一次过去。"""
    if state["failures"] >= threshold and clock.now() - state["opened_at"] < cooldown:
        raise ConnectionError("circuit open")
    try:
        result = service.call()
    except ConnectionError:
        state["failures"] += 1
        state["opened_at"] = clock.now()
        raise
    state["failures"] = 0
    return result
