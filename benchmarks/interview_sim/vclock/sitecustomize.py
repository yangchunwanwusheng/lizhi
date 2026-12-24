"""评测用的虚拟时钟，随Python启动加载：只把后端的 utc_now 往后拨 SIM_CLOCK 文件里写的秒数，不改任何产品代码。

模拟候选人瞬间就能"答完"，不拨时间的话环节永远不会到点。SIM_CLOCK 没设置时什么都不做。
"""
import datetime as _dt
import importlib.abc
import importlib.util
import os
import sys

_PATH = os.environ.get("SIM_CLOCK")
_TARGET = "proofpilot.core.datetime"


_seen = 0.0


def _offset():
    """写的人先清空再写，读到空的就沿用上一次的，不然时间会突然跳回去。"""
    global _seen
    try:
        with open(_PATH, encoding="ascii") as f:
            _seen = float(f.read())
    except (OSError, ValueError):
        pass
    return _seen


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != _TARGET:
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        original = spec.loader.exec_module

        def exec_module(module):
            original(module)
            real = module.utc_now
            module.utc_now = lambda: real() + _dt.timedelta(seconds=_offset())

        spec.loader.exec_module = exec_module
        return spec


if _PATH:
    sys.meta_path.insert(0, _Finder())
