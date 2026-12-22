"""从 SDK 回调采集单个内部请求的用量，不保留消息正文。"""

import time
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class ModelUsage:
    """聚合生成和检索中供应商报告的用量。"""

    calls: int = 0
    reported: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed: float = 0.0
    pending: int = 0
    pending_since: float | None = None
    model: str = ""

    def snapshot(self) -> dict:
        """未收到用量时只给出可观测的调用和耗时。"""
        if not self.calls:
            return {}
        elapsed = self.elapsed
        if self.pending_since is not None:
            elapsed += time.perf_counter() - self.pending_since
        result = {"model_calls": self.calls, "model_elapsed_ms": int(elapsed * 1000)}
        if self.reported:
            result.update(
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                complete=self.reported == self.calls,
            )
        return result


current_usage: ContextVar[ModelUsage | None] = ContextVar("proofpilot_model_usage", default=None)


async def model_input(**_):
    """开始 SDK 调用计时。"""
    current = current_usage.get()
    if current is not None:
        current.calls += 1
        # 多个听众会同时提问。耗时按“至少有一次调用在途”的墙钟时间算，不重复累加。
        if current.pending == 0:
            # Python 3.12 on Windows can use a 15.625 ms tick for monotonic().
            current.pending_since = time.perf_counter()
        current.pending += 1


async def model_output(usage=None, **_):
    """仅保留供应商报告且能对账的 token 计数。"""
    current = current_usage.get()
    if current is None or current.pending == 0:
        return
    current.pending -= 1
    if current.pending == 0:
        current.elapsed += time.perf_counter() - current.pending_since
        current.pending_since = None
    if (
        usage is not None
        and usage.input_tokens > 0
        and usage.output_tokens >= 0
        and usage.total_tokens == usage.input_tokens + usage.output_tokens
    ):
        current.reported += 1
        current.input_tokens += usage.input_tokens
        current.output_tokens += usage.output_tokens
