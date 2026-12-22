# Rejects an answer that cites a passage nobody retrieved.
def check_citations(reply: dict, passages: list) -> dict:
    """引用了没检索到的段落，就退回重写。"""
    known = {item["id"] for item in passages}
    cited = reply.get("cites") or []
    unknown = [key for key in cited if key not in known]
    if unknown:
        return {"ok": False, "reason": "unknown_source", "ids": unknown}
    if not cited and passages:
        return {"ok": False, "reason": "no_citation", "ids": []}
    return {"ok": True, "reason": "", "ids": cited}
