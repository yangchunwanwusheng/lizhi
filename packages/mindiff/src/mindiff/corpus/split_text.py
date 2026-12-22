# Cuts a long text into fixed-size chunks that overlap a little.
def split_text(text: str, size: int = 500, overlap: int = 50) -> list[str]:
    """按固定长度切块，相邻两块留一段重叠。"""
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")
    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            break
        start += size - overlap
    return chunks
