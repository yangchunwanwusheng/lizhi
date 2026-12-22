# Finds the first gap that is long enough for a meeting.
def find_slot(busy: list, start: int, end: int, minutes: int = 30):
    """返回第一个放得下的开始时间，没有就返回None。"""
    cursor = start
    for begin, finish in sorted(busy):
        if begin - cursor >= minutes:
            return cursor
        cursor = max(cursor, finish)
    if end - cursor >= minutes:
        return cursor
    return None
