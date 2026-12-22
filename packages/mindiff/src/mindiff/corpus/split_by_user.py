# Splits rows so that no user appears on both sides.
def split_by_user(rows: list, ratio: float = 0.8) -> tuple:
    """同一个用户的数据只能出现在一边。"""
    users = sorted({row["user"] for row in rows})
    cut = int(len(users) * ratio)
    train_users = set(users[:cut])
    train = [row for row in rows if row["user"] in train_users]
    test = [row for row in rows if row["user"] not in train_users]
    return train, test
