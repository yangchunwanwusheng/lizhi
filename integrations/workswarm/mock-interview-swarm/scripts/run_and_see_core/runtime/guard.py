"""先把自己锁好，再运行探查器。被核验的代码只在这个进程里执行。

用法：python guard.py <探查器>。任务从标准输入给，结果写到标准输出。

三道限制：系统给的上限（内存、处理器时间、不能再起进程）；下面这个钩子，不许联网、不许写文件、只能读Python自带的库；
探查器自己的语法检查和替身，代码里的import、open和网络客户端拿到的都不是真东西。
"""

import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import limits  # noqa: E402

sys.path.remove(HERE)

MEMORY = 512 * 1024 * 1024
SECONDS = 20
BLOCKED_EXIT, UNLIMITED_EXIT = 77, 78

# 对外面没有影响的动作。没列出来的一律不许做，新版本Python里多出来的动作也一样
QUIET = frozenset(
    "import compile exec marshal.loads marshal.load marshal.dumps code.__new__ function.__new__ object.__getattr__ object.__setattr__ object.__delattr__ "
    "array.__new__ builtins.id sys._getframe sys._getframemodulename sys.settrace sys.excepthook sys.unraisablehook sys.set_asyncgen_hooks_firstiter "
    "sys.set_asyncgen_hooks_finalizer cpython._PySys_ClearAuditHooks cpython.PyInterpreterState_Clear".split()
)
WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
blocked: list[str] = []


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(os.fsdecode(path)))


def _hook(roots: tuple[str, ...]):
    def inside(path) -> bool:
        return isinstance(path, (str, bytes, os.PathLike)) and (_key(path) + os.sep).startswith(roots)

    def watch(event: str, args: tuple) -> None:
        if event in QUIET and not (event == "import" and args[0] in {"ctypes", "_ctypes"}):
            return
        if event == "open":
            path, mode, flags = args
            if inside(path) and not set(mode or "") & set("wax+") and not (flags or 0) & WRITES:
                return
        elif event in {"os.listdir", "os.scandir"} and inside(args[0]):
            return
        blocked.append(event)
        raise PermissionError(f"blocked: {event}")

    return watch


def main() -> int:
    runner = os.path.abspath(sys.argv[1])
    try:
        limits.apply(MEMORY, SECONDS, alone=True)
    except limits.Unlimited:
        return UNLIMITED_EXIT
    for name in [n for n in sys.modules if n.partition(".")[0] in {"ctypes", "_ctypes"}]:
        del sys.modules[name]  # 加上限时用过它。留着的话，代码可以拿它直接改内存
    readable = [*sys.path, os.path.dirname(runner)]  # 启动时没有带上第三方目录，这里只剩标准库
    sys.addaudithook(_hook(tuple(_key(p).rstrip(os.sep) + os.sep for p in readable)))
    try:
        runpy.run_path(runner, run_name="__main__")
    except BaseException:
        if not blocked:
            raise
    if not blocked:
        return 0
    sys.stdout.flush()  # 代码自己打印的先写出去，最后一行才是拦下的动作
    sys.stdout.buffer.write(b"\n" + blocked[0].encode())
    return BLOCKED_EXIT


if __name__ == "__main__":
    sys.exit(main())
