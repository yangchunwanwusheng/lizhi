# Answers from retrieved passages, and refuses when nothing relevant comes back.
async def answer(question: str, retriever, llm, k: int = 5) -> dict:
    """先检索再回答，检索不到可靠内容就不答。"""
    hits = await retriever.search(question, limit=k)
    kept = [hit for hit in hits if hit["score"] >= 0.35]
    if not kept:
        return {"text": "", "refused": True}
    context = "\n\n".join(hit["text"] for hit in kept)
    text = await llm.complete(question, context=context)
    return {"text": text, "refused": False, "sources": [hit["id"] for hit in kept]}
