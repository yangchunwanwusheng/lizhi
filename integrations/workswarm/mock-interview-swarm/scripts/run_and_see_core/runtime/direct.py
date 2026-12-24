"""不经过分析代码，照原样把几次调用直接跑一遍，用来和它给出的结果对账。由guard.py锁好之后启动。

只跑一看就无害的代码：只用下面这些标准库里公开的名字，不碰解释器内部。认不准的一律不跑，少对一次账，好过放它出去。
"""

import ast
import builtins
import importlib
import json
import sys

MODULES = frozenset("math re json datetime collections itertools functools decimal fractions string statistics dataclasses typing enum textwrap bisect heapq copy".split())
OFF = frozenset("open eval exec compile input breakpoint globals locals vars getattr setattr delattr memoryview help exit quit __import__".split())
STEPS = 50_000


class TooLong(BaseException):
    """步数到了还没跑完。"""


def _public(module: str, name: str) -> bool:
    known = importlib.import_module(module)
    return not name.startswith("_") and name in getattr(known, "__all__", dir(known)) and not isinstance(getattr(known, name, known), type(sys))


def harmless(source: str) -> bool:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    held, dotted = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name not in MODULES for a in node.names):
                return False
            held |= {a.asname or a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            if node.level or node.module not in MODULES or not all(_public(node.module, a.name) for a in node.names):
                return False
    names = {a.asname or a.name: a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr[:3] in {"gi_", "cr_", "ag_", "tb_", "co_"} or node.attr[:2] == "f_":
                return False
            if isinstance(node.value, ast.Name) and node.value.id in held:
                if not _public(names[node.value.id], node.attr):
                    return False
                dotted.add(id(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and (node.id in OFF or node.id.startswith("__") and node.id != "__name__" or node.id in held and id(node) not in dotted):
            return False
    return True


def _tracer():
    left = STEPS

    def step(_frame, event, _arg):
        nonlocal left
        left -= event == "line"
        if left < 0:
            raise TooLong
        return step

    return step


def once(function, given: dict) -> dict:
    sys.settrace(_tracer())
    try:
        value = function(**given)
        sys.settrace(None)
        text = repr(value)
        return {"o": "return", "v": text} if len(text) <= 20_000 else {"o": "long"}
    except (TooLong, MemoryError):
        return {"o": "long"}
    except Exception as error:  # noqa: BLE001 代码抛什么就记什么
        return {"o": "raise", "v": type(error).__name__}
    finally:
        sys.settrace(None)


def main() -> list[dict]:
    task = json.loads(sys.stdin.buffer.read())
    if not harmless(task["source"]):
        return []
    space = {"__builtins__": {k: v for k, v in vars(builtins).items() if k not in OFF} | {"__import__": __import__, "print": lambda *_, **__: None}, "__name__": "checked"}
    sys.modules["checked"] = type(sys)("checked")  # dataclass要按名字找到自己所在的模块
    exec(compile(task["source"], "checked.py", "exec", dont_inherit=True), space)  # noqa: S102 已经在锁好的进程里，而且上面看过
    return [once(space[task["entry"]], given) for given in json.loads(task["calls"])]


if __name__ == "__main__":
    out = json.dumps(main(), ensure_ascii=True)
    sys.stdout.write(out)
