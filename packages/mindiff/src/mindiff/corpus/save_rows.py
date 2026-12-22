# Writes rows in batches so one huge statement never reaches the database.
def save_rows(rows: list, db, batch: int = 2) -> int:
    """攒够一批写一次，最后不足一批的也要写。"""
    pending, saved = [], 0
    for row in rows:
        pending.append(row)
        if len(pending) >= batch:
            db.insert_many(pending)
            saved += len(pending)
            pending = []
    if pending:
        db.insert_many(pending)
        saved += len(pending)
    return saved
