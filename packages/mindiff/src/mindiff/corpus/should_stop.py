# Decides whether training has stopped improving.
def should_stop(losses: list, patience: int = 3, min_delta: float = 0.01) -> bool:
    """最近几轮都没有比之前的最好成绩明显下降，就停止。"""
    if len(losses) <= patience:
        return False
    best = min(losses[:-patience])
    recent = min(losses[-patience:])
    return recent > best - min_delta
