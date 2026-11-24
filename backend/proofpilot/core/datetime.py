"""统一时区处理：数据库以 UTC 存储，业务自然日以 Asia/Shanghai 展示与分账。"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = dt.UTC
try:
    SHANGHAI_TZ: dt.tzinfo = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8), name="Asia/Shanghai")
_ISO_Z_SUFFIX = "+00:00"


def utc_now() -> dt.datetime:
    return dt.datetime.now(UTC)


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
