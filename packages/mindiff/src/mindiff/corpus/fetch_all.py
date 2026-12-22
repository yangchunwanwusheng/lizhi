# Follows the cursor until there is no next page.
def fetch_all(client, limit: int = 100, max_pages: int = 5) -> list:
    """跟着游标一直翻页，最多翻固定页数。"""
    rows = []
    cursor = None
    for _ in range(max_pages):
        page = client.list(cursor=cursor, limit=limit)
        rows.extend(page["items"])
        cursor = page.get("next")
        if not cursor:
            break
    return rows
