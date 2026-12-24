"""记录按时间排先后。钟被往回拨一点，先后不能跟着反过来。"""

import datetime as dt
from types import SimpleNamespace

import pytest

from proofpilot.core import datetime as clock

NOON = dt.datetime(2026, 12, 25, 12, 0, 0, tzinfo=dt.UTC)


def read(monkeypatch, *seconds):
    ticks = iter(NOON + dt.timedelta(seconds=s) for s in seconds)
    monkeypatch.setattr(clock, "dt", SimpleNamespace(datetime=SimpleNamespace(now=lambda _: next(ticks)), timedelta=dt.timedelta))
    monkeypatch.setattr(clock, "_last", NOON - dt.timedelta(days=1))
    return [clock.utc_now() for _ in seconds]


@pytest.mark.parametrize("seconds", [(5.0, 2.1, 2.3, 8.5), (5.0, 5.0, 5.0)])
def test_the_order_survives_a_clock_set_back_or_standing_still(monkeypatch, seconds):
    got = read(monkeypatch, *seconds)
    assert got == sorted(set(got)) and len(got) == len(seconds)
    assert got[-1] - (NOON + dt.timedelta(seconds=max(seconds))) < dt.timedelta(milliseconds=1)


def test_a_clock_that_was_really_wrong_is_followed(monkeypatch):
    """系统时间快了一小时，后来改对了。照着旧的走，超时和到期会一直算错。"""
    assert read(monkeypatch, 3600, 0, 1)[1:] == [NOON, NOON + dt.timedelta(seconds=1)]
