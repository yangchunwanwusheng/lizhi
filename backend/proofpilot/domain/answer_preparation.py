"""单个应用实例里的短时语音准备。生命周期与正式回执分开，不写数据库。"""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException


@dataclass(frozen=True)
class Submission:
    """同一人、任务、场次、版本和草稿的身份。"""

    owner: int
    mission: str
    session: str
    revision: int
    submission_id: str


@dataclass
class _Preparation:
    key: Submission
    signature: str
    task: asyncio.Task
    expiry: asyncio.TimerHandle
    claimed: bool = False


class PreparedAnswers:
    """应用事件循环内同步登记与认领。每场只保留一份结果，最多覆盖一次自动提交窗口。"""

    def __init__(self, ttl: float = 18.0, capacity: int = 32):
        self.ttl = ttl
        self.capacity = capacity
        self._pending: dict[tuple[int, str], _Preparation] = {}
        self._retired: OrderedDict[Submission, tuple[float, bool]] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()
        self._suspended_until = 0.0

    def _forget_expired(self, now: float):
        while self._retired and next(iter(self._retired.values()))[0] <= now:
            self._retired.popitem(last=False)

    def _retire(self, key: Submission, *, cancelled: bool):
        # 只保留短时标识，防止取消或提交先到、准备请求迟到后又发起一次生成。
        now = asyncio.get_running_loop().time()
        self._forget_expired(now)
        # 单个账号大量撤销时，仅暂停该账号的预备。仍保留已经登记的撤销标识。
        # 已经运行过的工作必须保留原标识，否则没有严格头的迟到确认可能再次计费。
        running = self.waiting(key)
        if not running and key not in self._retired and sum(k.owner == key.owner for k in self._retired) >= 32:
            key = Submission(key.owner, "", "", 0, "")
        if len(self._retired) >= 1024:
            # 不逐出有效标识。暂停新准备，只为在途工作留出至多capacity个额外位置。
            self._suspended_until = now + self.ttl
            if not running and key not in self._retired:
                return
        self._retired.pop(key, None)
        self._retired[key] = (now + self.ttl, cancelled)

    def waiting(self, key: Submission) -> bool:
        """未选择预备的场次不计算额外材料摘要。"""
        active = self._pending.get((key.owner, key.mission))
        return active is not None and active.key == key

    def _settled(self, task: asyncio.Task):
        self._tasks.discard(task)
        if not task.cancelled():
            # 客户端可能已经离开。保留异常供正式提交读取，不能在回调里触发重试。
            task.exception()

    def start(self, key: Submission, signature: str, run: Callable[[], Coroutine[Any, Any, dict]]) -> bool:
        """只把已授权、无持久化副作用的推理放入后台；过载时保留普通交卷能力。"""
        loop = asyncio.get_running_loop()
        self._forget_expired(loop.time())
        if (key in self._retired or loop.time() < self._suspended_until
                or Submission(key.owner, "", "", 0, "") in self._retired):
            return False
        slot = (key.owner, key.mission)
        current = self._pending.get(slot)
        if current:
            if current.key == key:
                return not current.claimed and current.signature == signature
            if current.key.revision >= key.revision:
                return False
            self._discard(current.key)
        if max(len(self._pending), len(self._tasks)) >= self.capacity:
            return False
        # 续说可能产生多份新的终稿。同一版本短时间内只允许三次未确认的准备：
        # 停两次又接着说各废一份，真说完时还剩一份，不用从头等。
        if sum(k.owner == key.owner and k.mission == key.mission and k.session == key.session
               and k.revision == key.revision for k in self._retired) >= 3:
            return False
        task = loop.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._settled)
        expiry = loop.call_later(self.ttl, self.cancel, key)
        self._pending[slot] = _Preparation(key, signature, task, expiry)
        return True

    def cancel(self, key: Submission) -> bool:
        """先撤销认领权再尝试取消推理，防止迟到结果重新进入候选。"""
        active = self._pending.get((key.owner, key.mission))
        if active and active.key == key and active.claimed:
            return False
        return self._discard(key)

    def _discard(self, key: Submission) -> bool:
        slot = (key.owner, key.mission)
        active = self._pending.get(slot)
        self._retire(key, cancelled=True)
        if not active or active.key != key:
            return False
        self._pending.pop(slot)
        active.expiry.cancel()
        active.task.cancel()
        return True

    def withdraw(self, owner: int, mission: str, sessions: list[str]):
        """撤回来源后只淘汰相关场次的预备，跨实例迟到结果仍由库内版本拒绝。"""
        current = self._pending.get((owner, mission))
        if current and current.key.session in sessions:
            self._discard(current.key)

    def invalidate(self, owner: int, mission: str, revision: int):
        """场次推进、暂停和结束时淘汰旧版本，不能误伤刚开始的下一题。"""
        current = self._pending.get((owner, mission))
        if current and current.key.revision < revision:
            self._discard(current.key)

    def claim(self, key: Submission, signature: str) -> asyncio.Task | None:
        """正式提交只可接手完全一致的任务，包括它已经发生的失败。"""
        self._forget_expired(asyncio.get_running_loop().time())
        retired = self._retired.get(key)
        if retired and retired[1]:
            raise HTTPException(409, "这份语音草稿已取消，请核对当前回答后重新提交。")
        current = self._pending.get((key.owner, key.mission))
        if not current or current.key != key:
            self._retire(key, cancelled=False)
            if current and current.key.session == key.session and current.key.revision == key.revision:
                self._discard(current.key)
            return None
        if current.signature != signature:
            self._discard(key)
            raise HTTPException(409, "回答或题面已更新，请按当前内容重新提交。",
                                headers={"X-Preparation-State": "missing"})
        if not current.claimed:
            current.claimed = True
            current.expiry.cancel()
            # 确认断线不改变推理所有权。成功落库即释放，否则结果和失败都只留一个重连窗口。
            current.task.add_done_callback(lambda _: self._expire_claim(current))
        return current.task

    def _expire_claim(self, current: _Preparation):
        key = current.key
        if self._pending.get((key.owner, key.mission)) is current:
            current.expiry = asyncio.get_running_loop().call_later(self.ttl, self._discard, key)

    async def release(self):
        """应用退出时收拢预备请求及其取消动作。"""
        for pending in list(self._pending.values()):
            self._discard(pending.key)
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._retired.clear()
