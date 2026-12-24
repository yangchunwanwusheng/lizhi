"""起一个子进程：任务从标准输入给，结果从标准输出收。超时或输出过大时，连同它起的进程一起结束。"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ChildFailed(RuntimeError):
    """why取值：missing 没有可用的Python，timeout 超时，output 输出过大。"""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def interpreter() -> str:
    """子进程只用标准库，直接用基础解释器，读不到已安装的第三方包。"""
    if not getattr(sys, "frozen", False):
        return getattr(sys, "_base_executable", "") or sys.executable
    for name in ("python3", "python"):  # 桌面版里sys.executable是程序本身，再启动它等于又开一个程序
        found = shutil.which(name)
        if found and _fits(found):
            return found
    raise ChildFailed("missing")


def _fits(path: str) -> bool:
    try:
        done = subprocess.run([path, "-I", "-c", "import sys; print(sys.version_info >= (3, 11))"], capture_output=True, timeout=10, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.stdout.strip() == b"True"


class Child:
    """只能用一次。stop可以从别的线程调用。"""

    def __init__(self, script: str | Path, *rest: str | Path, seconds: float, most: int, leader: bool = False) -> None:
        self.args = [interpreter(), "-s", "-P", "-S", "-B", "-X", "utf8", str(script), *map(str, rest)]
        self.seconds, self.most, self.leader = seconds, most, leader
        self.process: subprocess.Popen | None = None
        self.stopped = False

    def run(self, payload: bytes) -> tuple[int, bytes]:
        """返回退出码和标准输出。"""
        # 环境变量从空的开始给，密钥带不进去。固定哈希种子，同一份代码每次给出同样的结果
        env = {"PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8", "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
        own = {"creationflags": NO_WINDOW} if os.name == "nt" else {"start_new_session": self.leader}
        process = self.process = subprocess.Popen(
            self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=str(Path(self.args[0]).parent), **own,
        )
        if self.stopped:  # 还没起来就被取消了
            self.stop()
        blocks: list[bytes] = []
        spilled = threading.Event()

        def feed() -> None:
            with contextlib.suppress(OSError, ValueError):
                process.stdin.write(payload)
            with contextlib.suppress(OSError, ValueError):
                process.stdin.close()

        def drain() -> None:
            room = self.most
            while block := process.stdout.read1(65536):
                room -= len(block)
                if room < 0:
                    spilled.set()
                    self.stop()
                    return
                blocks.append(block)

        helpers = [threading.Thread(target=job, daemon=True) for job in (feed, drain)]
        for helper in helpers:
            helper.start()
        late = False
        try:
            process.wait(self.seconds)
        except subprocess.TimeoutExpired:
            late = True
            self.stop()
            process.wait()
        for helper in helpers:
            helper.join(5)
        process.stdout.close()
        if spilled.is_set():
            raise ChildFailed("output")
        if late:
            raise ChildFailed("timeout")
        return process.returncode, b"".join(blocks)

    def stop(self) -> None:
        self.stopped = True
        process = self.process
        if process is None or process.poll() is not None:
            return
        with contextlib.suppress(OSError):
            if self.leader and os.name != "nt":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
