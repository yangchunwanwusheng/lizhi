"""统一时区处理：数据库以 UTC 存储，业务自然日以 Asia/Shanghai 展示与分账。"""

from __future__ import annotations

import datetime as dt
import threading
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = dt.UTC
try:
    SHANGHAI_TZ: dt.tzinfo = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8), name="Asia/Shanghai")
_ISO_Z_SUFFIX = "+00:00"
_SET_BACK = dt.timedelta(seconds=10)
_last, _reading = dt.datetime.min.replace(tzinfo=UTC), threading.Lock()


def utc_now() -> dt.datetime:
    """同一个进程里只往前走。记录按时间排先后，Docker的虚拟机对时会把钟往回拨两三秒，落在那一小段里的新记录会排到旧记录前面。

    往回差得多，是有人改了系统时间，照新的来。
    """
    global _last
    with _reading:
        now = dt.datetime.now(UTC)
        if dt.timedelta(0) <= _last - now < _SET_BACK:
            now = _last + dt.timedelta(microseconds=1)
        _last = now
        return now


def shanghai_now() -> dt.datetime:
    return utc_now().astimezone(SHANGHAI_TZ)


def ensure_utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=SHANGHAI_TZ)
    return value.astimezone(UTC)


def ensure_shanghai(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=SHANGHAI_TZ)
    return value.astimezone(SHANGHAI_TZ)


def utc_isoformat(value: dt.datetime | None = None) -> str:
    value = ensure_utc(value or utc_now())
    iso = value.isoformat()
    return iso.replace(_ISO_Z_SUFFIX, "Z") if iso.endswith(_ISO_Z_SUFFIX) else iso


def shanghai_isoformat(value: dt.datetime | None = None) -> str:
    return ensure_shanghai(value or shanghai_now()).isoformat()


def format_utc_datetime(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return utc_isoformat(value)


def duration_ms(start: dt.datetime | None, end: dt.datetime | None) -> int | None:
    if start is None or end is None or end < start:
        return None
    return round((end - start).total_seconds() * 1000)
