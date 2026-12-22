# Measures how much of the relevant set shows up in the first k results.
def recall_at_k(ranked: list, relevant: list, k: int = 3) -> float:
    """前k个结果里命中了多少该命中的，没有标准答案时记0分。"""
    if not relevant:
        return 0.0
    wanted = set(relevant)
    hits = len(wanted & set(ranked[:k]))
    return hits / len(wanted)
