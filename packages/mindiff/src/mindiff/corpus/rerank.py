# Scores each passage with a second model and keeps the best few.
def rerank(query: str, passages: list, scorer, top: int = 3, floor: float = 0.2) -> list:
    """用第二个模型重新打分，低于底线的不要。"""
    scored = []
    for passage in passages:
        score = scorer.score(query, passage["text"])
        if score < floor:
            continue
        scored.append((score, passage["id"]))
    scored.sort(reverse=True)
    return [key for _, key in scored[:top]]
