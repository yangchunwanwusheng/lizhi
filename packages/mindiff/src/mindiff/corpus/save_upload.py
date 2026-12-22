# Validates an upload before it reaches storage.
async def save_upload(name: str, data: bytes, storage, scanner, max_bytes: int = 5_000_000) -> dict:
    """先查大小和类型，再扫描，通过才保存。"""
    if len(data) > max_bytes:
        return {"ok": False, "reason": "too_large"}
    suffix = name.rsplit(".", 1)[-1].lower()
    if suffix not in ("pdf", "docx", "txt"):
        return {"ok": False, "reason": "type"}
    report = await scanner.scan(data)
    if report["infected"]:
        await storage.quarantine(name, data)
        return {"ok": False, "reason": "infected"}
    return {"ok": True, "url": await storage.put(name, data)}
