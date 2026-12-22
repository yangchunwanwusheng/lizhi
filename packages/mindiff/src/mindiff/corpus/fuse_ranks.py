# Merges two ranked lists by position instead of by raw score.
def fuse_ranks(dense: list, sparse: list, k: int = 60, top: int = 5) -> list:
    """按名次而不是分数融合两路检索结果。"""
    scores = {}
    for ranking in (dense, sparse):
        for rank, key in enumerate(ranking):
            scores[key] = scores.get(key, 0) + 1 / (k + rank + 1)
    ordered = sorted(scores, key=lambda key: scores[key], reverse=True)
    return ordered[:top]
