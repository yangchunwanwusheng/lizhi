"""仅合成文件，验证快照的并发、顺序与错误传播。"""
import asyncio
from collections import Counter

import pytest

from proofpilot.domain.repository_reads import read_selected


class Fake:
    def __init__(self):
        self.active = Counter()
        self.peak = Counter()
        self.total = 0

    async def read_blob(self, reader, owner, name, item, commit):
        self.active[reader] += 1
        self.peak[reader] = max(self.peak[reader], self.active[reader])
        self.total = max(self.total, self.active.total())
        try:
            await asyncio.sleep(.002 * (4 - item % 4))
            return f"{name}/{commit}/{item}"
        finally:
            self.active[reader] -= 1


async def test_files_stay_ordered_and_share_limits():
    f = Fake()
    hosts = ("a", "a", "b", "c")
    out = await asyncio.gather(*(
        read_selected(f, host, host, "o", str(n), "pin", list(range(10)))
        for n, host in enumerate(hosts)
    ))
    assert f.total == 8 and f.peak["a"] == 4
    assert f.active.total() == 0
    assert out == [[f"{i}/pin/{k}" for k in range(10)] for i in range(4)]


async def test_error_does_not_publish_a_partial_snapshot_or_leak_a_reader():
    class Unavailable(Fake):
        async def read_blob(self, reader, owner, name, item, commit):
            if item == 2:
                raise OSError("rate limited")
            return await super().read_blob(reader, owner, name, item, commit)
    f = Unavailable()
    with pytest.raises(OSError, match="rate limited"):
        await read_selected(f, "a", "a", "u", "n", "pin", list(range(15)))
    assert not f.active.total()


async def test_cancel_drains_pending_reads():
    f = Fake()
    job = asyncio.create_task(read_selected(f, "a", "a", "o", "n", "v1", list(range(25))))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert f.active.total()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert not f.active.total()
