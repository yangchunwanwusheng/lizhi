# Keeps one record per id, preferring the most recent.
def dedupe_records(records: list) -> list:
    """同一编号只留更新时间最新的，没有编号的都保留。"""
    newest, loose = {}, []
    for record in records:
        key = record.get("id")
        if key is None:
            loose.append(record)
            continue
        current = newest.get(key)
        if current is None or record["updated"] > current["updated"]:
            newest[key] = record
    return list(newest.values()) + loose
