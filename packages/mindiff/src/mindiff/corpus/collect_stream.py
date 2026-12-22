# Joins streamed pieces and reports whether the stream really finished.
async def collect_stream(stream, on_text) -> dict:
    """边收边显示，最后说明是否完整收完。"""
    parts = []
    finished = False
    async for event in stream:
        if event["type"] == "error":
            raise RuntimeError(event["message"])
        if event["type"] == "done":
            finished = True
            break
        if event.get("text"):
            parts.append(event["text"])
            on_text(event["text"])
    return {"text": "".join(parts), "finished": finished}
