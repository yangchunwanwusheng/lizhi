"""单进程并发提交保护，数据库约束仍负责最终确认。"""

from contextlib import contextmanager

from fastapi import HTTPException

# 请求进入模型或沙盒之前就拦下同一进程的重复执行；落库仍由任务与版本唯一约束裁决。
_active_interviews: set[tuple[str, str]] = set()


@contextmanager
def interview_slot(mission_id: str, identity: str):
    key = (mission_id, identity)
    if key in _active_interviews:
        raise HTTPException(409, "本轮仍在处理，请稍候查看记录，不要重复提交。")
    _active_interviews.add(key)
    try:
        yield
    finally:
        _active_interviews.discard(key)
