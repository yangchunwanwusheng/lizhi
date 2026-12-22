# Looks up cached vectors first and sends only the missing texts to the model.
async def embed_all(texts: list, cache, client) -> list:
    """命中缓存的直接用，其余合并成一次请求。"""
    vectors = {}
    missing = []
    for text in texts:
        found = await cache.get(text)
        if found is None:
            missing.append(text)
        else:
            vectors[text] = found
    if missing:
        fresh = await client.embed(missing)
        for text, vector in zip(missing, fresh):
            vectors[text] = vector
            await cache.set(text, vector, ttl=86400)
    return [vectors[text] for text in texts]
