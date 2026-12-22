"""在隔离进程中运行的行为探查器，只依赖标准库。

输入是一段Python源码和若干改动版本。未知的外部依赖（数据库、HTTP客户端、配置）换成会记录动作的替身，
程序走到需要具体值的地方时，再决定这个值，并记下还值得试的其他取值。这样不必准备真实环境，也能看到
“什么条件下，返回什么、抛出什么、先后对外做了什么”。

所有版本在同一组场景下由CPython真实执行。本文件不判断对错，只回报观察到的行为。
"""

import ast
import json
import re
import sys
import types

STEP_LIMIT = 2500
LINE_LIMIT = 12000
MAX_SCENARIOS = 260
TEXT_LIMIT = 160
DETAIL_LIMIT = 260
VALUE_LIMIT = 420

BANNED_ATTRS = frozenset(
    "gi_frame gi_code gi_yieldfrom cr_frame cr_code cr_await cr_origin ag_frame ag_code ag_await f_back f_globals f_locals "
    "f_builtins f_code tb_frame tb_next tb_lasti func_globals func_code mro".split()
)
ALLOWED_DUNDER = frozenset({"__init__", "__name__", "__dict__"})
QUIET = frozenset({"logger", "logging", "log", "_logger", "_log", "LOGGER", "LOG", "tracer", "metrics", "console"})
CLOCKS = frozenset({"time.time", "time.monotonic", "time.perf_counter"})
STR_METHODS = frozenset(
    "strip lstrip rstrip lower upper title split rsplit splitlines startswith endswith replace encode isdigit isalpha "
    "isalnum isspace format partition rpartition removeprefix removesuffix zfill casefold find".split()
)
LIST_METHODS = frozenset("append extend insert sort reverse popleft appendleft".split())
BOX_METHODS = frozenset("pop remove clear index count copy add discard".split())
SERVICES = ("client", "session", "http", "request", "redis", "cache", "db", "conn", "api", "store", "queue", "repo", "pool", "counter", "tokenizer", "encoder", "bus", "broker",
            "ledger", "mailer", "primary", "secondary", "backup", "fallback", "remote", "upstream", "replica", "provider", "gateway")
LOOKUPS = ("get", "find", "fetch", "query", "load", "lookup", "select", "search", "read", "scalar", "first", "one", "peek", "next", "pop", "receive")
FLAG = re.compile(r"^(is|has|can|should|may|must|allow|enable|need|use|dry|skip)(_|$)|.(ed|able|ible|_only)$|^(ok|success|done|valid|ready|active|empty|public|private|dangerous|admin|force|verbose|strict|partial)$")


def is_service(name):
    """名字像外部服务：client、user_repo、httpclient。report和feedback不算。"""
    return any(part.endswith(SERVICES) for part in name.lower().split("_"))


class Stop(BaseException):
    """执行步数用完。不继承Exception，避免被业务代码的except吞掉。"""


class Hang(BaseException):
    """外部调用一直没有响应，而调用方又没有设置超时。"""


class Unsupported(Exception):
    """参数依次为原因键、行号、名称。"""


WORDS = {"zh": {"other": "other", "now": "现在时间", "fail": "模拟失败", "task": "任务"}, "en": {"other": "other", "now": "now", "fail": "simulated failure", "task": "task"}}
SAY = dict(WORDS["zh"])


MODE = {"values": False}


class World:
    """一次场景。knobs是指定取值，其余取值在用到时按固定规则补上并登记。"""

    def __init__(self, knobs, hints, handled, limit=STEP_LIMIT):
        self.limit = limit
        self.knobs = dict(knobs)
        self.hints = hints
        self.handled = handled
        self.used = {}
        self.wants = {}
        self.events = []
        self.cache = {}
        self.calls = {}
        self.ticks = 0
        self.clock = 1000.0
        self.lines = []
        self.quiet = False
        self.me = None
        self.notes = []
        self.born = {}
        self.peak, self.beside = {}, set()

    trace = gap = None
    over = False

    def begin(self):
        """模块载入和构造函数里的动作不算在这次调用里。"""
        self.events.clear()
        self.calls.clear()
        self.ticks = 0

    def drive(self, job):
        return drive(job)

    def tick(self, line=0):
        self.ticks += 1
        if self.ticks > self.limit:
            raise Stop()

    def lookup(self, path):
        if path in self.knobs:
            return path, self.knobs[path]
        if "#" in path:
            plain = _plain(path)
            if plain in self.knobs:
                if self.knobs[plain] == {"v": None}:
                    self.want(path, {"o": 1})  # 第一次查不到，写入之后第二次能查到，是最常见的先后
                return plain, self.knobs[plain]
        return None, None

    def want(self, path, *specs):
        bucket = self.wants.setdefault(path, [])
        for spec in specs:
            if spec not in bucket and len(bucket) < 9:
                bucket.append(spec)

    def get(self, path):
        """取一个路径的当前对象。有指定值就给具体值，否则给替身。"""
        if path in self.cache:
            return self.cache[path]
        found, spec = self.lookup(path)
        value = self.build(path, spec) if found is not None else self.hinted(path)
        self.cache[path] = value
        return value

    def hinted(self, path):
        plain = _plain(path)
        kind = self.hints.get(plain)
        if kind is None and plain.endswith("]"):
            kind = self.hints.get(plain[: plain.rindex("[")] + "[*]")
        if kind is None:
            return Probe(path, self)
        if isinstance(kind, dict) and "literal" in kind:
            self.want(path, *({"v": v} for v in kind["literal"][:4]))
            return self.settle(path, {"v": kind["literal"][0]})
        if kind == "int":
            return self.settle(path, {"v": 2})
        if kind == "float":
            return self.settle(path, {"v": 2.0})
        if kind == "bool":
            self.want(path, {"v": True}, {"v": False})
            return self.settle(path, {"v": True})
        if kind == "str":
            return self.settle(path, {"v": _sample_text(path)})
        if kind == "digits":
            self.want(path, *({"v": v} for v in ("12.5", "-3", "1,200", "", "abc")))
            return self.settle(path, {"v": "12"})
        if kind == "list":
            return self.settle(path, {"n": 2})
        if kind == "set":
            return self.settle(path, {"n": 2, "as": "set"})
        if kind == "dict":
            return self.settle(path, {"d": 1})
        if kind == "entries":
            return self.settle(path, {"d": 1, "size": 2})
        if kind == "service":
            return Probe(path, self, service=True)
        if kind == "optional":
            self.want(path, {"v": None}, {"o": 1})
        return Probe(path, self)

    def settle(self, path, spec):
        self.used.setdefault(path, spec)
        return self.build(path, spec)

    def build(self, path, spec):
        self.used.setdefault(path, spec)
        if "v" in spec:
            return track(_fresh(spec["v"]), path, self)
        if spec.get("as") == "set":
            self.want(path, {"n": 0, "as": "set"}, {"n": 2, "as": "set"})
            return TSet([self.get(f"{path}[{i}]") for i in range(spec["n"])], path, self)
        if "n" in spec:
            self.want(path, {"n": 0}, {"n": 1}, {"n": 2})
            return TList([self.get(f"{path}[{i}]") for i in range(spec["n"])], path, self)
        if "d" in spec:
            names = [f"key{i + 1}" for i in range(spec.get("size", 0))]
            return TDict({name: self.get(f"{path}[{short(name)}]") for name in names}, path, self)
        return Probe(path, self, present=True)

    def event(self, kind, path, detail=""):
        if self.quiet or _root(path) in QUIET:
            return
        if len(self.events) < 40:
            self.events.append([kind, path, clip(detail, DETAIL_LIMIT)])


def _plain(path):
    if "#" not in path:
        return path
    out = []
    i = 0
    while i < len(path):
        if path[i] == "#":
            i += 1
            while i < len(path) and path[i].isdigit():
                i += 1
            continue
        out.append(path[i])
        i += 1
    return "".join(out)


def _root(path):
    for i, ch in enumerate(path):
        if ch in ".([":
            return path[:i]
    return path


def _leaf(path):
    tail = _plain(path)
    while tail.endswith("()"):
        tail = tail[:-2]
    return tail.rsplit(".", 1)[-1]


def _index_of(path):
    digits = "".join(ch for ch in path if ch.isdigit())
    return int(digits[-3:]) if digits else 0


def _sample_text(path):
    """随手编一个像样的文本：question1，列表里第二条的text2。"""
    key = re.search(r"\[(['\"])(.+?)\1\]$", path)
    leaf = key.group(2) if key else re.sub(r"(\[\d+\])+$", "", _leaf(path))
    rows = re.findall(r"\[(\d+)\]", path)
    return ("".join(ch for ch in leaf if ch.isalnum() or ch == "_") or "text")[:12] + str(int(rows[-1]) + 1 if rows else 1)


class Bag(dict):
    """情形里直接给出的字典。代码写成x["k"]还是x.k都能读到。"""

    def __getattr__(self, name):
        if name.startswith("_") or name not in self:
            raise AttributeError(f"'dict' object has no attribute '{name}'")
        return self[name]

    def __setattr__(self, name, value):
        self[name] = value


def _fresh(value):
    """每次执行都用新的一份，上一个版本改动过的列表不会带到下一个。"""
    if isinstance(value, list):
        return [_fresh(v) for v in value]
    if isinstance(value, dict):
        return Bag({k: _fresh(v) for k, v in value.items()})
    return value


def track(value, path, world):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return _tint(value, path, world)
    if isinstance(value, float):
        return _tfloat(value, path, world)
    if isinstance(value, str):
        out = TStr(value)
        out._pp_path, out._pp_world = path, world
        return out
    return value


class Probe:
    """未知对象的替身。取属性得到新的替身，调用会登记一次对外动作。"""

    def __init__(self, path, world, present=False, service=False):
        object.__setattr__(self, "_pp_path", path)
        object.__setattr__(self, "_pp_world", world)
        object.__setattr__(self, "_pp_value", _MISSING)
        object.__setattr__(self, "_pp_present", present)
        object.__setattr__(self, "_pp_service", service)

    def _pp_resolve(self, spec, *others):
        """第一次需要具体值时定下来，并登记其他值得试的取值。"""
        world, path = self._pp_world, self._pp_path
        world.want(path, spec, *others)
        if self._pp_value is _MISSING:
            object.__setattr__(self, "_pp_value", world.settle(path, spec))
        return self._pp_value

    def _pp_number(self):
        if self._pp_value is not _MISSING and isinstance(self._pp_value, (int, float)):
            return self._pp_value
        base = _index_of(self._pp_path) + 1 if self._pp_path.endswith("]") else 2
        return self._pp_resolve({"v": base}, {"v": 0}, {"v": 1}, {"v": base + 1})

    def _pp_text(self):
        if isinstance(self._pp_value, str):
            return self._pp_value
        return self._pp_resolve({"v": _sample_text(self._pp_path)}, {"v": ""})

    def _pp_items(self):
        if isinstance(self._pp_value, (list, dict, str)):
            return self._pp_value
        if self._pp_value is None:
            raise TypeError("'NoneType' object is not iterable")
        return self._pp_resolve({"n": 2 if "(" not in self._pp_path else 1}, {"n": 0}, {"n": 1}, {"n": 2})

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        world, path = self._pp_world, self._pp_path
        if self._pp_value is None:
            raise AttributeError(f"'NoneType' object has no attribute '{name}'")
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return getattr(self._pp_value, name)
        if not self._pp_service and _root(path) not in QUIET:
            bare = "." not in path and "(" not in path
            if name in STR_METHODS and bare:
                return getattr(self._pp_text(), name)
            if name in LIST_METHODS and (bare or name != "insert"):
                return self._pp_method(name)
            if name in BOX_METHODS and not is_service(_leaf(path)):
                return _BoxCall(self, name)
        full = f"{path}.{name}"
        if full in CLOCKS:
            return lambda: _tfloat(world.clock, SAY["now"], world)
        return world.get(full)

    def _pp_method(self, name):
        """已经当成列表来用了，从这一刻起它就是一个真的列表。"""
        items = self._pp_items()
        if name == "popleft":
            return lambda: items.pop(0)
        return (lambda item: items.insert(0, item)) if name == "appendleft" else getattr(items, name)

    def __setattr__(self, name, value):
        full = f"{self._pp_path}.{name}"
        self._pp_world.cache[full] = value
        self._pp_world.event("set", full, short(value))

    def __delattr__(self, name):
        self._pp_world.event("del", f"{self._pp_path}.{name}")

    def __call__(self, *args, **kwargs):
        world, path = self._pp_world, self._pp_path
        world.tick()
        count = world.calls[path] = world.calls.get(path, 0) + 1
        shown = ", ".join([*(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())])
        leaf = _leaf(path)
        constructor = leaf[:1].isupper() and "." not in path
        noisy = _root(path) in QUIET
        call = f"{path}()" + (f"#{count}" if count > 1 else "")
        if noisy and not world.quiet and len(world.notes) < 20:
            world.notes.append([leaf, clip(shown, TEXT_LIMIT)])
        if not constructor and not noisy:
            world.event("call", path, shown)
            fault_key = f"!{_plain(path)}"
            found = None
            for key in (f"{fault_key}#{count}", fault_key):
                if key in world.knobs:
                    found = key
                    break
            specs = [] if leaf in {"json", "text", "content", "keys", "items", "values", "lower", "strip", "format"} else [{"raise": name} for name in world.handled]
            world.want(fault_key, *specs)
            if count <= 2:
                world.want(f"{fault_key}#{count}", *specs)  # 只有某一次失败：先失败后恢复，或者做到一半才失败
            if len(world.events) <= 6 and specs:
                world.want(fault_key, {"hang": 1})
            if found:
                spec = world.knobs[found]
                world.used[found] = spec
                if "raise" in spec:
                    raise make_exception(spec["raise"], world)
                if "hang" in spec:
                    if "timeout" in kwargs and kwargs["timeout"] is not None:
                        raise make_exception("TimeoutError", world)
                    raise Hang(_plain(path))
        result_path = f"{leaf}(…)" if constructor and shown else call
        value = world.get(result_path)
        return value

    def __getitem__(self, key):
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return self._pp_value[key]
        if isinstance(key, slice):
            return self._pp_items()[key]
        if isinstance(key, int) and not isinstance(key, bool):
            need = key + 1 if key >= 0 else -key
            return self._pp_resolve({"n": max(2, int(need))}, {"n": int(need) - 1}, {"n": int(need)})[key]
        path = f"{self._pp_path}[{short(key)}]"
        found, spec = self._pp_world.lookup(path)
        if found and "absent" in spec:
            self._pp_world.used[path] = spec
            raise KeyError(_raw(key))
        return self._pp_world.get(path)

    def __setitem__(self, key, value):
        full = f"{self._pp_path}[{short(key)}]"
        self._pp_world.cache[full] = value
        self._pp_world.event("set", full, short(value))

    def __delitem__(self, key):
        self._pp_world.event("del", f"{self._pp_path}[{short(key)}]")

    def __contains__(self, item):
        if self._pp_value is not _MISSING and self._pp_value is not None and not isinstance(self._pp_value, Probe):
            return item in self._pp_value
        path = f"{short(item)} in {self._pp_path}"
        self._pp_world.want(path, {"v": False}, {"v": True})
        found, spec = self._pp_world.lookup(path)
        self._pp_world.used.setdefault(path, spec or {"v": False})
        return bool(spec["v"]) if spec else False

    def __bool__(self):
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return bool(self._pp_value)
        if self._pp_present:
            self._pp_world.want(self._pp_path, {"o": 1}, {"v": None}, *_hollow(self._pp_path))
            return True
        flag = _leaf(self._pp_path).startswith(("is_", "has_", "enable", "should_", "can_", "allow", "need"))
        if flag:
            return bool(self._pp_resolve({"v": True}, {"v": False}))
        self._pp_world.want(self._pp_path, {"o": 1}, {"v": None}, *_hollow(self._pp_path))
        self._pp_world.used.setdefault(self._pp_path, {"o": 1})
        return True

    def __len__(self):
        return len(self._pp_items())

    def __iter__(self):
        return iter(self._pp_items())

    def __aiter__(self):
        return _AsyncItems(self._pp_items())

    def __next__(self):
        raise StopIteration

    def __await__(self):
        return _done(self)

    def __enter__(self):
        self._pp_world.event("enter", self._pp_path)
        return self

    def __exit__(self, kind, value, trace):
        self._pp_world.event("exit", self._pp_path, "出错离开" if kind else "")
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, kind, value, trace):
        return self.__exit__(kind, value, trace)

    def __hash__(self):
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, (Probe, list, dict)):
            return hash(self._pp_value)
        return hash(self._pp_path)

    def __eq__(self, other):
        if other is self:
            return True
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return self._pp_value == other
        if isinstance(other, Probe):
            if other._pp_value is _MISSING:
                pair = sorted([self._pp_path, other._pp_path])
                target = self if self._pp_path == pair[1] else other
                base = self if target is other else other
                base_value = base._pp_resolve({"v": "A"})
                return target._pp_resolve({"v": "B"}, {"v": str(base_value)}) == base_value
            return other == self
        if other is None:
            self._pp_world.want(self._pp_path, {"o": 1}, {"v": None}, *_hollow(self._pp_path))
            self._pp_world.used.setdefault(self._pp_path, {"o": 1})
            return False
        if isinstance(other, bool):
            return self._pp_resolve({"v": other}, {"v": not other}) == other
        if isinstance(other, (int, float)):
            status = _leaf(self._pp_path) in {"status_code", "status", "code"} and other >= 100
            different = (200 if other != 200 else 500) if status else _raw(other) + 1
            return self._pp_resolve({"v": _raw(other)}, {"v": different}) == other
        if isinstance(other, str):
            return self._pp_resolve({"v": str(other)}, {"v": SAY["other"]}) == other
        return False

    def __ne__(self, other):
        return not self == other

    def _pp_compare(self, other, op):
        if isinstance(other, Probe) and self._pp_value is _MISSING and other._pp_value is _MISSING and self._pp_path[-1:] == other._pp_path[-1:] == "]" \
                and self._pp_path.rpartition("[")[0] == other._pp_path.rpartition("[")[0]:
            return op(_index_of(self._pp_path), _index_of(other._pp_path))  # 同一个列表里的两项在排队，先不定它们是什么
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return op(self._pp_value, other)
        if isinstance(other, Probe):
            return op(self._pp_number(), other._pp_number())
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            c = _raw(other)
            step = 1 if isinstance(c, int) or float(c).is_integer() else 0.1
            above, below = _tidy(c + step), _tidy(c - step)
            return op(self._pp_resolve({"v": above}, {"v": c}, {"v": below}), other)
        if isinstance(other, str):
            return op(self._pp_text(), other)
        return op(self._pp_number(), other)

    def __lt__(self, other):
        return self._pp_compare(other, lambda a, b: a < b)

    def __le__(self, other):
        return self._pp_compare(other, lambda a, b: a <= b)

    def __gt__(self, other):
        return self._pp_compare(other, lambda a, b: a > b)

    def __ge__(self, other):
        return self._pp_compare(other, lambda a, b: a >= b)

    def _pp_binary(self, other, op, name, swap=False):
        mine = self._pp_value
        if mine is _MISSING or isinstance(mine, Probe):
            mine = self._pp_text() if isinstance(other, str) and name in {"+", "%"} else self._pp_number()
        theirs = other
        if isinstance(other, Probe):
            theirs = other._pp_value if other._pp_value is not _MISSING else other._pp_number()
        return op(theirs, mine) if swap else op(mine, theirs)

    def __add__(self, o):
        return self._pp_binary(o, lambda a, b: a + b, "+")

    def __radd__(self, o):
        return self._pp_binary(o, lambda a, b: a + b, "+", True)

    def __sub__(self, o):
        return self._pp_binary(o, lambda a, b: a - b, "-")

    def __rsub__(self, o):
        return self._pp_binary(o, lambda a, b: a - b, "-", True)

    def __mul__(self, o):
        return self._pp_binary(o, lambda a, b: a * b, "*")

    def __rmul__(self, o):
        return self._pp_binary(o, lambda a, b: a * b, "*", True)

    def __truediv__(self, o):
        return self._pp_binary(o, lambda a, b: a / b, "/")

    def __rtruediv__(self, o):
        return self._pp_binary(o, lambda a, b: a / b, "/", True)

    def __floordiv__(self, o):
        return self._pp_binary(o, lambda a, b: a // b, "//")

    def __rfloordiv__(self, o):
        return self._pp_binary(o, lambda a, b: a // b, "//", True)

    def __mod__(self, o):
        return self._pp_binary(o, lambda a, b: a % b, "%")

    def __rmod__(self, o):
        return self._pp_binary(o, lambda a, b: a % b, "%", True)

    def __pow__(self, o):
        return self._pp_binary(o, lambda a, b: a**b, "**")

    def __rpow__(self, o):
        return self._pp_binary(o, lambda a, b: a**b, "**", True)

    def __or__(self, o):
        return self

    def __neg__(self):
        return -self._pp_number()

    def __abs__(self):
        return abs(self._pp_number())

    def __int__(self):
        return int(self._pp_number())

    def __float__(self):
        return float(self._pp_number())

    def __index__(self):
        return int(self._pp_number())

    def __round__(self, digits=None):
        return round(self._pp_number(), digits) if digits is not None else round(self._pp_number())

    def __str__(self):
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return str(self._pp_value)
        return f"‹{self._pp_path}›"

    def __format__(self, spec):
        if spec and self._pp_value is _MISSING:
            try:
                return format(self._pp_number(), spec)
            except (TypeError, ValueError):
                return str(self)
        return format(str(self) if self._pp_value is _MISSING or isinstance(self._pp_value, Probe) else self._pp_value, spec)

    __repr__ = __str__

    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self


def _hollow(path):
    """空而不是None的取值：读回来的缓存、查到的记录是空字典，数出来的个数是0。"""
    leaf = _leaf(path).lower()
    if path.endswith("]") or not path.endswith(")") and "." in path:
        return ({"v": 0},) if re.search(r"count|num|size|total|score|amount|price|age|len|limit|index|offset|ttl|seconds", leaf) else ({"v": ""},)
    return ({"v": {}},) if "(" in path else ()


class _BoxCall:
    """pop、remove、add这些方法，看参数和用法才知道说的是列表、集合还是字典。"""

    def __init__(self, probe, name):
        self._pp_probe, self._pp_name = probe, name

    def __call__(self, *args, **kwargs):
        probe, name = self._pp_probe, self._pp_name
        world, path = probe._pp_world, probe._pp_path
        if name in {"add", "discard"}:
            box = probe._pp_resolve({"n": 2, "as": "set"}, {"n": 0, "as": "set"})
        elif name == "pop" and args and not (isinstance(args[0], int) and not isinstance(args[0], bool)):
            child = f"{path}[{short(args[0])}]"
            world.want(child, {"o": 1}, {"absent": 1})
            found, spec = world.lookup(child)
            if not found or "absent" not in spec:
                return world.get(child)
            world.used[child] = spec
            if len(args) > 1:
                return args[1]
            raise KeyError(_raw(args[0]))
        else:
            box = probe._pp_items()
        return getattr(box, name)(*args, **kwargs)


class _Missing:
    def __repr__(self):
        return "未定"


_MISSING = _Missing()


class _AsyncItems:
    def __init__(self, items):
        self._pp_items_iter = iter(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._pp_items_iter)
        except StopIteration:
            raise StopAsyncIteration from None


def _done(value):
    return value
    yield


def _raw(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    return value


def _tidy(value):
    if isinstance(value, float):
        value = round(value, 6)
    return value


def _demand_number(mine, other):
    """比较发生时，反推哪些输入值会落在边界两侧。"""
    path, world = mine._pp_path, mine._pp_world
    scale, offset = mine._pp_scale, mine._pp_offset
    if world is None or path is None or not isinstance(other, (int, float)) or isinstance(other, bool) or not scale:
        return
    if len(world.wants.get(path, ())) >= 9:
        return
    target = (_raw(other) - offset) / scale
    whole = mine._pp_whole
    if whole:
        near = round(target) if abs(target) < 1e12 else 0
        values = [near - 1, near, near + 1]
    else:
        step = 1 if float(target).is_integer() else 0.1
        values = [_tidy(target - step), _tidy(target), _tidy(target + step)]
    if mine._pp_len:
        world.want(path, *({"n": v} for v in values if 0 <= v <= 8))
    elif path != SAY["now"]:
        world.want(path, *({"v": v} for v in values if abs(v) < 1e12))


class _Tracked:
    _pp_path = None
    _pp_world = None
    _pp_scale = 1
    _pp_offset = 0
    _pp_whole = True
    _pp_len = False

    def _pp_derive(self, value, scale=1, offset=0):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return value
        out = TInt(value) if isinstance(value, int) else TFloat(value)
        out._pp_path, out._pp_world = self._pp_path, self._pp_world
        out._pp_scale = self._pp_scale * scale
        out._pp_offset = self._pp_offset * scale + offset
        out._pp_whole, out._pp_len = self._pp_whole, self._pp_len
        return out

    def _pp_look(self, other):
        _demand_number(self, other)
        if isinstance(other, _Tracked):
            _demand_number(other, self)

    def __lt__(self, other):
        self._pp_look(other)
        return self._pp_base.__lt__(self, other)

    def __le__(self, other):
        self._pp_look(other)
        return self._pp_base.__le__(self, other)

    def __gt__(self, other):
        self._pp_look(other)
        return self._pp_base.__gt__(self, other)

    def __ge__(self, other):
        self._pp_look(other)
        return self._pp_base.__ge__(self, other)

    def __eq__(self, other):
        self._pp_look(other)
        return self._pp_base.__eq__(self, other)

    def __ne__(self, other):
        self._pp_look(other)
        return self._pp_base.__ne__(self, other)

    def __hash__(self):
        return self._pp_base.__hash__(self)

    def __bool__(self):
        self._pp_look(0)
        return self._pp_base.__bool__(self)

    def __add__(self, other):
        value = self._pp_base.__add__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, 1, _raw(other))

    def __radd__(self, other):
        value = self._pp_base.__radd__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, 1, _raw(other))

    def __sub__(self, other):
        value = self._pp_base.__sub__(self, other)
        if value is NotImplemented:
            return value
        if self._pp_path == SAY["now"] and isinstance(other, _Tracked) and other._pp_path != SAY["now"]:
            return other._pp_derive(value, -1, _raw(self))
        return self._pp_derive(value, 1, -_raw(other))

    def __rsub__(self, other):
        value = self._pp_base.__rsub__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, -1, _raw(other))

    def __mul__(self, other):
        value = self._pp_base.__mul__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, _raw(other), 0)

    def __rmul__(self, other):
        value = self._pp_base.__rmul__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, _raw(other), 0)

    def __mod__(self, other):
        value = self._pp_base.__mod__(self, other)
        if value is not NotImplemented and isinstance(other, int) and self._pp_world and other and self._pp_scale == 1:
            base = int(other)
            specs = [base - 1 - self._pp_offset, base - self._pp_offset, base + 1 - self._pp_offset]
            self._pp_world.want(self._pp_path, *({"n" if self._pp_len else "v": int(v)} for v in specs if v >= 0 and (not self._pp_len or v <= 8)))
        return value

    def __floordiv__(self, other):
        value = self._pp_base.__floordiv__(self, other)
        if value is not NotImplemented and isinstance(other, int) and other and self._pp_world and self._pp_scale == 1:
            specs = [int(other) - 1 - self._pp_offset, int(other) - self._pp_offset]
            self._pp_world.want(self._pp_path, *({"n" if self._pp_len else "v": int(v)} for v in specs if v >= 0 and (not self._pp_len or v <= 8)))
        return value


class TInt(_Tracked, int):
    _pp_base = int


class TFloat(_Tracked, float):
    _pp_base = float


def _tint(value, path, world, *, length=False):
    out = TInt(value)
    out._pp_path, out._pp_world, out._pp_len = path, world, length
    return out


def _tfloat(value, path, world):
    out = TFloat(value)
    out._pp_path, out._pp_world, out._pp_whole = path, world, False
    return out


class TStr(str):
    """来自输入的文本。切出来的片段记得前后还有什么，这样对片段的要求能还原成对整段输入的要求。"""

    _pp_path = None
    _pp_world = None
    _pp_head = ""
    _pp_tail = ""

    def _pp_want(self, *values):
        if self._pp_world is not None and self._pp_path is not None:
            self._pp_world.want(self._pp_path, *({"v": f"{self._pp_head}{v}{self._pp_tail}"} for v in values if len(v) <= 200))

    def _pp_part(self, value, head="", tail=""):
        out = TStr(value)
        out._pp_path, out._pp_world = self._pp_path, self._pp_world
        out._pp_head, out._pp_tail = self._pp_head + head, tail + self._pp_tail
        return out

    def _pp_numeric(self):
        return str.lstrip(self, "-")[:1].isdigit()

    def _pp_cut(self, sep):
        """还没有分隔符时，登记一个带分隔符的取值。像数字的仍然像数字。"""
        if self._pp_numeric() and not str.__contains__(self, sep):
            at = max(1, len(self) - 1)
            self._pp_want(str.__getitem__(self, slice(None, at)) + sep + str.__getitem__(self, slice(at, None)))

    def _pp_pieces(self, pieces, sep):
        return [
            self._pp_part(piece, sep.join(pieces[:i]) + (sep if i else ""), (sep if i + 1 < len(pieces) else "") + sep.join(pieces[i + 1:]))
            for i, piece in enumerate(pieces)
        ] if len(pieces) <= 8 else pieces

    def partition(self, sep):
        self._pp_cut(sep)
        if not self._pp_numeric():
            self._pp_want("a" + sep + "b", "a")
        left, mark, right = str.partition(self, sep)
        return (self._pp_part(left, "", mark + right), mark, self._pp_part(right, left + mark)) if mark else (self._pp_part(left), "", "")

    def rpartition(self, sep):
        self._pp_cut(sep)
        if not self._pp_numeric():
            self._pp_want("a" + sep + "b", "a")
        left, mark, right = str.rpartition(self, sep)
        return (self._pp_part(left, "", mark + right), mark, self._pp_part(right, left + mark)) if mark else ("", "", self._pp_part(right))

    def replace(self, old, new, count=-1):
        if isinstance(old, str) and old:
            self._pp_cut(old)
        return self._pp_part(str.replace(self, old, new, count))

    def rsplit(self, sep=None, maxsplit=-1):
        if sep is None:
            return str.rsplit(self, sep, maxsplit)
        self._pp_cut(sep)
        if not self._pp_numeric():
            self._pp_want("a" + sep + "b", "a")
        return self._pp_pieces(str.rsplit(self, sep, maxsplit), sep)

    def __eq__(self, other):
        if isinstance(other, str):
            self._pp_want(other, SAY["other"])
        return str.__eq__(self, other)

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return str.__hash__(self)

    def __bool__(self):
        self._pp_want("", str(self) or "text")
        return str.__len__(self) > 0

    def __contains__(self, item):
        if isinstance(item, str):
            self._pp_want(str(item), SAY["other"])
        return str.__contains__(self, item)

    def startswith(self, prefix, *rest):
        for p in prefix if isinstance(prefix, tuple) else (prefix,):
            self._pp_want(str(p) + "x", SAY["other"])
        return str.startswith(self, prefix, *rest)

    def endswith(self, suffix, *rest):
        for s in suffix if isinstance(suffix, tuple) else (suffix,):
            self._pp_want("x" + str(s), SAY["other"])
        return str.endswith(self, suffix, *rest)

    def split(self, sep=None, maxsplit=-1):
        mark = " " if sep is None else str(sep)
        if self._pp_numeric():
            self._pp_cut(mark)
        else:
            self._pp_want("a" + mark + "b", "a" + mark + mark + "b", "a", "")
        return self._pp_pieces(str.split(self, sep, maxsplit), mark)

    def strip(self, chars=None):
        self._pp_want(" " + str(self).strip() + " ", "")
        return self._pp_same(str.strip(self, chars))

    def lower(self):
        self._pp_want(str(self).upper(), str(self).lower())
        return self._pp_same(str.lower(self))

    def upper(self):
        self._pp_want(str(self).upper(), str(self).lower())
        return self._pp_same(str.upper(self))

    def isdigit(self):
        self._pp_want("12", "a1", "")
        return str.isdigit(self)

    def _pp_same(self, value):
        return self._pp_part(value)


class TList(list):
    def __init__(self, items, path, world):
        list.__init__(self, items)
        self._pp_path, self._pp_world = path, world

    def __bool__(self):
        self._pp_world.want(self._pp_path, {"n": 0}, {"n": 1}, {"n": 2})
        return list.__len__(self) > 0

    def __getitem__(self, key):
        if isinstance(key, slice) and isinstance(key.stop, int) and 0 <= key.stop <= 6:
            self._pp_world.want(self._pp_path, {"n": int(key.stop)}, {"n": int(key.stop) + 1})
        if isinstance(key, int) and not isinstance(key, bool):
            need = key + 1 if key >= 0 else -key
            self._pp_world.want(self._pp_path, *({"n": v} for v in (need - 1, need) if 0 <= v <= 6))
        return list.__getitem__(self, key)

    def copy(self):
        return list(self)

    __hash__ = None


class TDict(dict):
    """状态容器。查不到的键会登记“已经存在”这种情形，供后续场景使用。"""

    def __init__(self, items, path, world, make=None):
        dict.__init__(self, items)
        self._pp_path, self._pp_world, self._pp_make = path, world, make

    def _pp_walk(self):
        self._pp_world.want(self._pp_path, {"d": 1}, {"d": 1, "size": 1}, {"d": 1, "size": 2})

    def __iter__(self):
        self._pp_walk()
        return dict.__iter__(self)

    def __len__(self):
        self._pp_walk()
        return dict.__len__(self)

    def keys(self):
        self._pp_walk()
        return dict.keys(self)

    def values(self):
        self._pp_walk()
        return dict.values(self)

    def items(self):
        self._pp_walk()
        return dict.items(self)

    def _pp_seed(self, key, sample=None):
        """已经存在的值，形态和代码自己会放进去的一致。"""
        try:
            if dict.__contains__(self, key):
                return
        except TypeError:
            return
        path = f"{self._pp_path}[{short(key)}]"
        world = self._pp_world
        found, spec = world.lookup(path)
        sample = self._pp_make() if sample is None and self._pp_make else sample
        world.want(path, {"absent": 1}, *_like(sample, path))
        if found and "absent" not in spec:
            dict.__setitem__(self, key, world.get(path))
        else:
            world.used.setdefault(path, {"absent": 1})

    def __contains__(self, key):
        self._pp_seed(key)
        return dict.__contains__(self, key)

    def __getitem__(self, key):
        self._pp_seed(key)
        if self._pp_make and not dict.__contains__(self, key):
            dict.__setitem__(self, key, self._pp_make())
        return dict.__getitem__(self, key)

    def get(self, key, default=None):
        self._pp_seed(key, default)
        return dict.get(self, key, default)

    def pop(self, key, *default):
        self._pp_seed(key, *default)
        return dict.pop(self, key, *default)

    def setdefault(self, key, default=None):
        self._pp_seed(key, default)
        return dict.setdefault(self, key, default)

    def __bool__(self):
        self._pp_walk()
        return dict.__len__(self) > 0

    __hash__ = None


def _like(sample, path):
    """和样本同一种形态的几个取值。"""
    if isinstance(sample, bool) or sample is None or isinstance(sample, Probe):
        return ({"o": 1},)
    if isinstance(sample, (set, frozenset)):
        return ({"n": 2, "as": "set"},)
    if isinstance(sample, (list, tuple)) or _kind_name(sample) == "deque":
        return ({"n": 2}, {"n": 1})
    if isinstance(sample, dict):
        return ({"d": 1, "size": 2},)
    if isinstance(sample, (int, float)):
        return ({"v": _raw(sample) + 1}, {"v": _raw(sample) + 2})
    return ({"v": _sample_text(path)},) if isinstance(sample, str) else ({"o": 1},)


class TSet(set):
    """集合。查一个元素在不在时，登记“已经在里面”这种情形。"""

    def __init__(self, items, path, world):
        set.__init__(self, items)
        self._pp_path, self._pp_world, self._pp_asked = path, world, set()

    def __contains__(self, item):
        if not set.__contains__(self, item) and short(item) not in self._pp_asked:
            self._pp_asked.add(short(item))
            flag, world = f"{short(item)} in {self._pp_path}", self._pp_world
            world.want(flag, {"v": False}, {"v": True})
            found, spec = world.lookup(flag)
            world.used.setdefault(flag, spec or {"v": False})
            if spec and spec["v"]:
                set.add(self, item)
        return set.__contains__(self, item)

    __hash__ = None


# ---------- 给被测代码使用的内置函数与标准库外观 ----------


def _isinstance(value, kinds):
    kinds = kinds if isinstance(kinds, tuple) else (kinds,)
    if isinstance(value, Probe) and value._pp_value is _MISSING:
        world, path = value._pp_world, value._pp_path
        specs = []
        for kind in kinds:
            specs += {int: [{"v": 2}], str: [{"v": _sample_text(path)}], list: [{"n": 2}], dict: [{"d": 1}], float: [{"v": 2.0}],
                      bool: [{"v": True}]}.get(kind, []) if isinstance(kind, type) else []
        if specs:
            world.want(path, *specs, {"o": 1}, {"v": None})
            world.used.setdefault(path, {"o": 1})
            return False
        faulty = all(isinstance(kind, type) and issubclass(kind, BaseException) for kind in kinds)
        if faulty and "(" in path:
            return False  # 外部调用出错会抛异常，不会把异常当结果给回来
        flag = f"{_plain(path)} 是 {'/'.join(_type_name(k) for k in kinds)}"
        found, spec = world.lookup(flag)
        world.want(flag, {"v": True}, {"v": False})
        spec = spec or ({"v": False} if faulty else None)
        world.used.setdefault(flag, spec or {"v": True})
        return bool(spec["v"]) if spec else True
    if isinstance(value, Probe):
        value = value._pp_value
    real = tuple(k for k in kinds if isinstance(k, type))
    return isinstance(value, real) if real else False


def _type_name(kind):
    if isinstance(kind, type):
        return kind.__name__
    return _plain(kind._pp_path) if isinstance(kind, Probe) else str(kind)


def _name_of(value):
    if isinstance(value, Probe):
        return _leaf(value._pp_path)
    return getattr(value, "__name__", type(value).__name__)


def _type(value):
    return value.__class__ if not isinstance(value, Probe) else Probe(f"type({_plain(value._pp_path)})", value._pp_world)


def _getattr(obj, name, *default):
    if not isinstance(name, str) or name.startswith("__") or name in BANNED_ATTRS or name.startswith("_pp_"):
        raise AttributeError(name)
    if isinstance(obj, Probe) and default and obj._pp_value is _MISSING:
        path = f"{obj._pp_path}.{name}"
        obj._pp_world.want(path, {"o": 1}, {"absent": 1})
        found, spec = obj._pp_world.lookup(path)
        if found and "absent" in spec:
            obj._pp_world.used[path] = spec
            return default[0]
    return getattr(obj, name, *default)


def _hasattr(obj, name):
    marker = object()
    return _getattr(obj, name, marker) is not marker


def _setattr(obj, name, value):
    if not isinstance(name, str) or name.startswith("_pp_") or name.startswith("__"):
        raise AttributeError(name)
    setattr(obj, name, value)


class _Runtime:
    """每次执行重新创建，避免上一个版本留下状态。"""

    def __init__(self, world):
        self.world = world

    def tick(self, line=0):
        self.world.tick(line)

    def is_(self, value, other):
        if other is None and isinstance(value, Probe) and (value._pp_value is _MISSING or isinstance(value._pp_value, Probe)):
            self.world.want(value._pp_path, {"o": 1}, {"v": None}, *_hollow(value._pp_path))
            self.world.used.setdefault(value._pp_path, {"o": 1})
            return False
        if isinstance(value, Probe) and value._pp_value is not _MISSING:
            value = value._pp_value
        if isinstance(other, bool) and isinstance(value, Probe):
            return bool(value) is other
        return value is other

    def in_(self, item, box):
        if isinstance(box, Probe):
            return item in box
        if isinstance(box, (TDict, TSet)):
            return item in box
        if isinstance(item, (Probe, TStr, TInt)) and isinstance(box, (list, tuple, set, frozenset, dict)):
            members = [m for m in list(box)[:4] if isinstance(m, (str, int)) and not isinstance(m, bool)]
            if members:
                other = SAY["other"] if isinstance(members[0], str) else max(m for m in members if isinstance(m, int)) + 1
                specs = [{"v": _raw(m)} for m in members] + [{"v": other}]
                if isinstance(item, Probe) and item._pp_value is _MISSING:
                    item = item._pp_resolve(*specs)
                elif isinstance(item, (TStr, TInt)) and item._pp_path:
                    if not getattr(item, "_pp_len", False):
                        self.world.want(item._pp_path, *specs)
        if isinstance(item, Probe) and item._pp_value is not _MISSING:
            item = item._pp_value
        return item in box

    def item(self, box, key):
        if isinstance(box, dict) and not isinstance(box, TDict):
            self.in_(key, box)
            if isinstance(key, Probe) and key._pp_value is not _MISSING:
                key = key._pp_value
        return box[key]

    def get(self, box, *args, **kwargs):
        if isinstance(box, dict) and not isinstance(box, TDict) and args:
            self.in_(args[0], box)
            key = args[0]
            if isinstance(key, Probe) and key._pp_value is not _MISSING:
                key = key._pp_value
            return box.get(key, *args[1:])
        return box.get(*args, **kwargs)

    def number(self, kind, value=0, *rest):
        """int()和float()。文本要能转成数字才有意义，所以登记几个数字写法。"""
        if isinstance(value, TStr) and not rest:
            value._pp_want("12", "0", "-3")
        return value if isinstance(value, TInt) and kind is int else kind(value, *rest)

    def range_(self, *parts):
        """循环几轮由参数决定时，一轮都不做和只做一轮也值得看。"""
        for part in parts:
            if isinstance(part, _Tracked):
                _demand_number(part, 1)
        return range(*(int(p) for p in parts))

    def atoms(self, kind, items=()):
        """放进集合的元素要能比较相等。不同列表里同一位置的元素默认相同，交集才有内容可看。"""
        out = []
        for item in items:
            if isinstance(item, Probe) and item._pp_value is _MISSING and item._pp_path.endswith("]"):
                item = item._pp_resolve({"v": "abcdefgh"[_index_of(item._pp_path) % 8]}, {"v": "z"})
            out.append(item)
        return kind(out)

    def dig(self, box, key, default=None):
        """把替身当字典查。没有这个键就给默认值，不登记成对外调用。"""
        if not isinstance(box, Probe) or (box._pp_value is not _MISSING and not isinstance(box._pp_value, Probe)):
            return self.get(box, key, default)
        world, path = box._pp_world, f"{box._pp_path}[{short(key)}]"
        world.want(path, {"o": 1}, {"absent": 1})
        found, spec = world.lookup(path)
        if found and "absent" in spec:
            world.used[path] = spec
            return default
        return world.get(path)

    def await_(self, value):
        if isinstance(value, (types.CoroutineType, _Task, Probe)):
            return value
        return _Ready(value)

    def unpack(self, value, size):
        """解包外部结果时，按左侧变量个数给出对应的元素。"""
        if isinstance(value, Probe) and value._pp_value is _MISSING:
            self.world.used.setdefault(value._pp_path, {"o": 1})
            return [self.world.get(f"{value._pp_path}[{i}]") for i in range(size)]
        return value

    def each(self, value):
        """async for既能读替身，也能读情形里直接给出的列表。"""
        return _AsyncItems(value) if isinstance(value, (list, tuple)) else value

    def mapping(self, value):
        if isinstance(value, Probe):
            return {} if value._pp_value is _MISSING or isinstance(value._pp_value, Probe) else value._pp_value
        return value

    def join(self, sep, items):
        if isinstance(sep, Probe):
            return sep.join(items)
        if isinstance(sep, str):
            return str(sep).join(x._pp_text() if isinstance(x, Probe) else x for x in items)
        return sep.join(items)

    def len_(self, value):
        if isinstance(value, Probe):
            value = value._pp_items()
        size = len(value)
        if isinstance(value, TList):
            return _tint(size, value._pp_path, self.world, length=True)
        if isinstance(value, TStr) and value._pp_path:
            world, path = self.world, value._pp_path
            world.want(path, {"v": ""}, {"v": "ab"}, {"v": "abcdef"})
        return size

    def sleep(self, seconds=0, result=None):
        self.world.tick()
        self.world.clock += float(seconds)
        self.world.event("sleep", "sleep", short(seconds))
        return result

    def semaphore(self, count=1):
        """名额只有一个时，同时发起的事其实是逐个做的，值得一试。"""
        if isinstance(count, TInt):
            self.world.want(count._pp_path, {"v": 1}, {"v": 2})
        return Probe("semaphore", self.world)

    def print_(self, *args, **kwargs):
        self.world.event("print", "print", " ".join(str(a) for a in args)[:TEXT_LIMIT])


class Namespace:
    """标准库的有限外观，只放纯函数。没列出来的，例如os.replace，按外部调用处理。"""

    def __init__(self, name, **items):
        self.__dict__.update(items)
        self.__dict__["_pp_label"] = name

    def __getattr__(self, name):
        if name.startswith("_") or MODE.get("world") is None:
            raise AttributeError(name)
        return MODE["world"].get(f"{self._pp_label}.{name}")


_STATIC = {}


def static_facades():
    """与场景无关的纯函数模块，整个进程只建一次。"""
    if _STATIC:
        return _STATIC
    import bisect
    import contextlib
    import copy
    import dataclasses
    import datetime
    import enum
    import heapq
    import itertools
    import math
    import operator
    import string
    import typing

    fixed = datetime.datetime(2026, 1, 15, 9, 0, 0)

    class FixedDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.replace(tzinfo=tz) if tz else fixed

        @classmethod
        def utcnow(cls):
            return fixed

        @classmethod
        def today(cls):
            return fixed

    typing_names = ("Any Optional Union List Dict Set Tuple Iterable Iterator Sequence Mapping Callable Awaitable AsyncIterator Generator "
                    "AsyncGenerator Literal TypedDict NamedTuple TypeVar Generic Protocol Annotated ClassVar Final cast").split()
    _STATIC.update({
        "math": Namespace("math", **{n: getattr(math, n) for n in dir(math) if not n.startswith("_")}),
        "itertools": Namespace("itertools", **{n: getattr(itertools, n) for n in dir(itertools) if not n.startswith("_")}),
        "operator": Namespace("operator", itemgetter=operator.itemgetter, add=operator.add, mul=operator.mul, sub=operator.sub,
                              attrgetter=lambda *names: (lambda o: _getattr(o, names[0]) if len(names) == 1 else tuple(_getattr(o, n) for n in names))),
        "heapq": Namespace("heapq", heappush=heapq.heappush, heappop=heapq.heappop, heapify=heapq.heapify, nlargest=heapq.nlargest,
                           nsmallest=heapq.nsmallest, heappushpop=heapq.heappushpop, heapreplace=heapq.heapreplace),
        "bisect": Namespace("bisect", bisect=bisect.bisect, bisect_left=bisect.bisect_left, bisect_right=bisect.bisect_right, insort=bisect.insort),
        "string": Namespace("string", ascii_letters=string.ascii_letters, digits=string.digits, punctuation=string.punctuation,
                            ascii_lowercase=string.ascii_lowercase, ascii_uppercase=string.ascii_uppercase),
        "copy": Namespace("copy", copy=copy.copy, deepcopy=copy.deepcopy),
        "dataclasses": Namespace("dataclasses", dataclass=dataclasses.dataclass, field=dataclasses.field, asdict=dataclasses.asdict,
                                 replace=dataclasses.replace),
        "enum": Namespace("enum", Enum=enum.Enum, IntEnum=enum.IntEnum, StrEnum=enum.StrEnum, auto=enum.auto),
        "datetime": Namespace("datetime", datetime=FixedDatetime, timedelta=datetime.timedelta, date=datetime.date, timezone=datetime.timezone,
                              UTC=datetime.UTC),
        "typing": Namespace("typing", **{n: getattr(typing, n) for n in typing_names}),
        "abc": Namespace("abc", ABC=object, abstractmethod=lambda f: f),
        "contextlib": Namespace("contextlib", suppress=contextlib.suppress),
        "__future__": Namespace("__future__", annotations=None),
    })
    return _STATIC


def facades(world, runtime):
    import collections
    import functools
    import re

    counter = {"uuid": 0}

    def settled(value):
        if isinstance(value, Probe):
            return value._pp_value if value._pp_value is not _MISSING else str(value)
        return str(value) if isinstance(value, Fake) else value

    def dumps(value, **options):
        return json.dumps(plain(value), ensure_ascii=options.get("ensure_ascii", True), sort_keys=options.get("sort_keys", False))

    def loads(value, **_):
        if isinstance(value, (Probe, Fake)):
            key = f"json.loads({_plain(value._pp_path)})"
            world.want("!" + key, {"raise": "json.JSONDecodeError"})
            if "!" + key in world.knobs:
                world.used["!" + key] = world.knobs["!" + key]
                raise make_exception("json.JSONDecodeError", world)
            return world.get(key)
        return json.loads(value)

    async def asleep(seconds=0, result=None):
        return runtime.sleep(seconds, result)

    async def gather(*jobs, return_exceptions=False):
        if len(jobs) > 1:
            world.event("together", "", str(len(jobs)))
        out = []
        for job in jobs:
            try:
                out.append(await _as_awaitable(job))
            except Exception as error:
                if not return_exceptions:
                    raise
                out.append(error)
        return out

    async def wait_for(job, timeout=None):
        try:
            return await _as_awaitable(job)
        except Hang:
            if timeout is None:
                raise
            raise TimeoutError() from None

    def create_task(job, **_):
        world.event("call", "asyncio.create_task", getattr(job, "__name__", SAY["task"]))
        return _Task(job)

    def uuid4():
        counter["uuid"] += 1
        return f"uuid-{counter['uuid']}"

    def digest(name):
        class Hash:
            def __init__(self, data=b""):
                self.data = [data]

            def update(self, data):
                self.data.append(data)

            def hexdigest(self):
                return f"{name}({'+'.join(short(d) for d in self.data if d not in (b'', ''))})"

        return Hash

    def pure(function, label):
        def run(*args, **kwargs):
            if any(isinstance(a, Fake) or (isinstance(a, Probe) and a._pp_value is _MISSING) for a in args):
                return world.get(f"{label}({', '.join(short(a) for a in args)})")
            return function(*(settled(a) for a in args), **kwargs)

        return run

    def passthrough(*args, **kwargs):
        if len(args) == 1 and callable(args[0]) and not kwargs and not isinstance(args[0], (Probe, Fake)):
            return functools.lru_cache(maxsize=None)(args[0])
        return lambda fn: functools.lru_cache(maxsize=None)(fn)

    re_names = "match search fullmatch findall sub split compile escape".split()
    flags = {n: getattr(re, n) for n in "IGNORECASE I MULTILINE M DOTALL S VERBOSE X".split()}
    return {
        **static_facades(),
        "json": Namespace("json", dumps=dumps, loads=loads, JSONDecodeError=json.JSONDecodeError,
                          dump=lambda value, file, **options: file.write(dumps(value, **options)), load=lambda file, **_: loads(file.read())),
        "re": Namespace("re", **{n: pure(getattr(re, n), f"re.{n}") for n in re_names}, **flags),
        "time": Namespace("time", time=lambda: _tfloat(world.clock, SAY["now"], world), monotonic=lambda: _tfloat(world.clock, SAY["now"], world),
                          perf_counter=lambda: _tfloat(world.clock, SAY["now"], world), sleep=runtime.sleep,
                          strftime=lambda *a: "2026-01-15 09:00:00"),
        "asyncio": Namespace("asyncio", sleep=asleep, gather=gather, wait_for=wait_for, create_task=create_task, ensure_future=create_task,
                             TimeoutError=TimeoutError, CancelledError=make_class("asyncio.CancelledError"), Lock=lambda: Probe("lock", world),
                             Semaphore=getattr(runtime, "semaphore", None), Queue=lambda *a: Probe("queue", world),
                             Event=lambda: Probe("event", world), run=drive),
        "collections": Namespace("collections", defaultdict=collections.defaultdict, Counter=collections.Counter, deque=collections.deque,
                                 OrderedDict=collections.OrderedDict, namedtuple=collections.namedtuple),
        "functools": Namespace("functools", partial=functools.partial, reduce=functools.reduce, wraps=functools.wraps,
                               lru_cache=passthrough, cache=passthrough, cmp_to_key=functools.cmp_to_key),
        "random": Namespace("random", random=lambda: _tfloat(0.5, "random.random()", world), uniform=lambda a, b: (a + b) / 2,
                            randint=lambda a, b: a, choice=lambda s: s[0], shuffle=lambda s: s.reverse(), sample=lambda s, k: list(s)[:k],
                            seed=lambda *a: None),
        "uuid": Namespace("uuid", uuid4=uuid4, uuid1=uuid4),
        "hashlib": Namespace("hashlib", sha256=digest("sha256"), md5=digest("md5"), sha1=digest("sha1")),
    }


async def _as_awaitable(job):
    if isinstance(job, (types.CoroutineType, _Task, Probe)):
        return await job
    return job


class _Ready:
    """已经取得具体值的外部结果，等待后原样返回。"""

    def __init__(self, value):
        self._pp_result = value

    def __await__(self):
        return _done(self._pp_result)


class _Task:
    def __init__(self, job):
        self._pp_job = job

    def __await__(self):
        return self._pp_job.__await__()

    def cancel(self):
        return True

    def add_done_callback(self, fn):
        return None


def drive(job):
    """外部等待都会立即完成，因此协程可以同步推进到底。"""
    if not isinstance(job, (types.CoroutineType, types.GeneratorType)):
        return job
    try:
        while True:
            job.send(None)
    except StopIteration as done:
        return done.value


EXCEPTION_CLASSES = {}


def make_class(name):
    """未知异常按名字建立真实的异常类，同名保持同一个类。"""
    known = getattr(__import__("builtins"), name, None)
    if isinstance(known, type) and issubclass(known, BaseException):
        return known
    if name in {"asyncio.TimeoutError", "socket.timeout", "concurrent.futures.TimeoutError"}:
        return TimeoutError
    if name in {"json.JSONDecodeError", "JSONDecodeError"}:
        return json.JSONDecodeError
    leaf = name.rsplit(".", 1)[-1]
    if leaf not in EXCEPTION_CLASSES:
        EXCEPTION_CLASSES[leaf] = type(leaf, (Exception,), {"__getattr__": _error_detail})
    return EXCEPTION_CLASSES[leaf]


def _error_detail(self, name):
    """异常上附带的内容，例如error.response.status_code，和别的外部取值一样由情形决定。"""
    world = vars(self).get("_pp_world")
    if world is None or name.startswith("_"):
        raise AttributeError(name)
    return world.get(f"{_kind_name(self)}.{name}")


def make_exception(name, world):
    kind = world.classes.get(name) or make_class(name)
    if name in {"asyncio.CancelledError", "CancelledError"} and isinstance(world, Stage):
        kind = __import__("asyncio").CancelledError
    if kind is json.JSONDecodeError:
        return kind("无效JSON", "x", 0)
    if issubclass(kind, (UnicodeError,)):
        return ValueError("编码错误")
    try:
        error = kind(SAY["fail"])
    except Exception:
        error = Exception.__new__(kind)
    if kind is EXCEPTION_CLASSES.get(kind.__name__):
        vars(error)["_pp_world"] = world
    return error


SAFE_NAMES = (
    "abs all any bin bool bytearray bytes callable chr complex dict divmod enumerate filter float format frozenset hash hex int iter "
    "list map max min next object oct ord pow range repr reversed round set slice sorted str sum tuple zip property staticmethod classmethod super"
).split()


_SAFE = {}


def safe_builtins(world, runtime):
    import builtins

    if not _SAFE:
        _SAFE.update({n: getattr(builtins, n) for n in SAFE_NAMES})
        _SAFE.update({n: v for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException)
                      and n not in {"KeyboardInterrupt", "SystemExit", "GeneratorExit", "BaseException"}})
    names = dict(_SAFE)
    names.update(isinstance=_isinstance, issubclass=lambda a, b: False, type=_type, getattr=_getattr, hasattr=_hasattr, setattr=_setattr,
                 len=runtime.len_, range=runtime.range_, print=runtime.print_, NotImplemented=NotImplemented, Ellipsis=Ellipsis, BaseException=Exception,
                 __build_class__=builtins.__build_class__, __name__="module", open=Probe("open", world), input=Probe("input", world))
    return names


# ---------- 源码检查与插桩 ----------


def check(tree):
    """拒绝能接触解释器内部的写法。其余未知依赖由替身承接。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            name = node.attr
            if name in BANNED_ATTRS or name.startswith("_pp_"):
                raise Unsupported("internal", node.lineno, name)
            if name.startswith("__") and name.endswith("__") and name not in ALLOWED_DUNDER:
                raise Unsupported("internal", node.lineno, name)
        elif isinstance(node, ast.Name):
            if node.id.startswith("_pp_") or (node.id.startswith("__") and node.id.endswith("__") and node.id not in {"__name__", "__file__", "__all__"}):
                raise Unsupported("special", node.lineno, node.id)
            if node.id in {"eval", "exec", "compile", "globals", "locals", "vars", "breakpoint", "__import__", "memoryview"} and isinstance(node.ctx, ast.Load):
                raise Unsupported("dynamic", node.lineno, node.id)


def looks_like_dict(call):
    """x.get(键)更像查字典，而不是发请求。键是网址、带冒号的缓存键，或对象名像服务时，按请求处理。"""
    if call.keywords or not 1 <= len(call.args) <= 2 or any(isinstance(a, ast.Starred) for a in call.args):
        return False
    key = call.args[0]
    if isinstance(key, ast.JoinedStr) or (isinstance(key, ast.Constant) and isinstance(key.value, str) and ("/" in key.value or ":" in key.value)):
        return False
    owner = call.func.value
    if isinstance(owner, ast.Call):
        return True
    name = owner.attr if isinstance(owner, ast.Attribute) else owner.id if isinstance(owner, ast.Name) else ""
    return not is_service(name)


class Handlers(ast.NodeTransformer):
    """except:和except BaseException不许接住执行器自己的停止信号，其余照旧。"""

    def visit_ExceptHandler(self, node):
        self.generic_visit(node)
        if node.type is None or isinstance(node.type, ast.Name) and node.type.id == "BaseException":
            node.type = ast.copy_location(ast.Name(id="_pp_any", ctx=ast.Load()), node)
        return node


def only_tested(tree):
    """只出现在条件里的外部调用和开关字段：除了真假，它们的取值没有别的用处，给True和False最自然。"""
    tests, uses = {}, {}

    def collect(node):
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            collect(node.operand)
        elif isinstance(node, ast.BoolOp):
            for part in node.values:
                collect(part)
        else:
            tests[id(node)] = node

    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
            collect(node.test)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            collect(node.operand)
        for part in getattr(node, "ifs", ()) if isinstance(node, ast.comprehension) else ():
            collect(part)
        if isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
            key = ast.dump(node)
            uses[key] = uses.get(key, 0) + 1
    tested = [ast.dump(node) for node in tests.values()]
    found = set()
    for key, node in tests.items():
        call = node.value if isinstance(node, ast.Await) else node
        name = _tail(call.func).lower() if isinstance(call, ast.Call) else ""
        if name and name.startswith(LOOKUPS) and not (name == "get" and call.args):
            continue
        if isinstance(call, ast.Call) and name != "get":
            found.add(key)
            continue
        part = call.args[0] if name == "get" else node.slice if isinstance(node, ast.Subscript) else None
        word = node.attr if isinstance(node, ast.Attribute) else part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else ""
        if FLAG.search(word.strip("_").lower()) and uses.get(ast.dump(call), 0) == tested.count(ast.dump(node)):
            found.add(key)
    return found


def asked_only(tree):
    """返回值只用来判断真假的外部调用。"""
    wanted = only_tested(tree)
    calls = [n.value if isinstance(n, ast.Await) else n for n in ast.walk(tree) if id(n) in wanted]
    return {_dotted(n.func) for n in calls if isinstance(n, ast.Call)} - {""}


class Instrument(ast.NodeTransformer):
    def __init__(self, tree):
        self.awaited, self.tested = set(), only_tested(tree)

    def visit(self, node):
        wanted, out = id(node) in self.tested, super().visit(node)
        return ast.fix_missing_locations(ast.copy_location(self._call("_pp_truth", out), node)) if wanted else out

    def _call(self, name, *args):
        return ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=list(args), keywords=[])

    def _tick(self, node):
        stmt = ast.Expr(value=self._call("_pp_tick", ast.Constant(value=getattr(node, "lineno", 0))))
        return ast.copy_location(stmt, node)

    def visit_Compare(self, node):
        self.generic_visit(node)
        if len(node.ops) == 1:
            left, op, right = node.left, node.ops[0], node.comparators[0]
            if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(right, ast.Constant):
                call = self._call("_pp_is", left, right)
            elif isinstance(op, (ast.In, ast.NotIn)):
                call = self._call("_pp_in", left, right)
            else:
                return node
            out = ast.UnaryOp(op=ast.Not(), operand=call) if isinstance(op, (ast.IsNot, ast.NotIn)) else call
            return ast.fix_missing_locations(ast.copy_location(out, node))
        return node

    def visit_Subscript(self, node):
        self.generic_visit(node)
        if isinstance(node.ctx, ast.Load) and not isinstance(node.slice, ast.Slice):
            return ast.fix_missing_locations(ast.copy_location(self._call("_pp_item", node.value, node.slice), node))
        return node

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if node.attr == "__name__" and isinstance(node.ctx, ast.Load):
            return ast.fix_missing_locations(ast.copy_location(self._call("_pp_name", node.value), node))
        return node

    def visit_Await(self, node):
        self.awaited.add(id(node.value))
        self.generic_visit(node)
        node.value = self._call("_pp_await", node.value)
        return ast.fix_missing_locations(node)

    def visit_Assign(self, node):
        self.generic_visit(node)
        if len(node.targets) == 1 and isinstance(node.targets[0], (ast.Tuple, ast.List)):
            names = node.targets[0].elts
            if not any(isinstance(n, ast.Starred) for n in names) and not isinstance(node.value, (ast.Tuple, ast.List)):
                node.value = self._call("_pp_unpack", node.value, ast.Constant(value=len(names)))
        return ast.fix_missing_locations(node)

    def visit_Call(self, node):
        self.generic_visit(node)
        for keyword in node.keywords:
            if keyword.arg is None:
                keyword.value = self._call("_pp_map", keyword.value)
        ast.fix_missing_locations(node)
        func = node.func
        if isinstance(func, ast.Name) and func.id in {"int", "float"} and node.args and not node.keywords and not isinstance(node.args[0], ast.Starred):
            return ast.fix_missing_locations(ast.copy_location(self._call("_pp_num", func, *node.args), node))
        if isinstance(func, ast.Name) and func.id in {"set", "frozenset"} and len(node.args) == 1 and not isinstance(node.args[0], ast.Starred):
            return ast.fix_missing_locations(ast.copy_location(self._call("_pp_atoms", func, *node.args), node))
        if isinstance(func, ast.Attribute) and func.attr in {"get", "join"} and not any(isinstance(a, ast.Starred) for a in node.args):
            if func.attr == "join" and (len(node.args) != 1 or node.keywords):
                return node
            name = "_pp_join" if func.attr == "join" else "_pp_dig" if id(node) not in self.awaited and looks_like_dict(node) else "_pp_get"
            call = self._call(name, func.value, *node.args)
            call.keywords = node.keywords
            return ast.fix_missing_locations(ast.copy_location(call, node))
        return node

    def visit_AnnAssign(self, node):
        """去掉函数内的类型标注，避免标注表达式被当成下标求值。"""
        node.value = self.visit(node.value) if node.value else None
        return node

    def _function(self, node):
        args = node.args
        node.returns = None
        for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
            if a is not None:
                a.annotation = None
        self.generic_visit(node)
        body = node.body
        head = 1 if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str) else 0
        node.body = [*body[:head], self._tick(node), *body[head:]]
        return node

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def _loop(self, node):
        self.generic_visit(node)
        node.body = [self._tick(node), *node.body]
        if isinstance(node, ast.AsyncFor):
            node.iter = self._call("_pp_each", node.iter)
            ast.fix_missing_locations(node)
        return node

    def visit_comprehension(self, node):
        self.generic_visit(node)
        if node.is_async:
            node.iter = self._call("_pp_each", node.iter)
        return node

    visit_For = visit_AsyncFor = visit_While = _loop


KEEP_DECORATORS = {"staticmethod", "classmethod", "property", "dataclass", "dataclasses.dataclass", "lru_cache", "functools.lru_cache",
                   "cache", "functools.cache", "functools.cached_property", "contextmanager"}


def _dotted(node):
    if isinstance(node, ast.Call):
        node = node.func
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def exception_names(tree):
    """出现在raise或except里的名字必须是真正的异常类。"""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is not None:
            parts = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
            found.update(_dotted(p) for p in parts)
        elif isinstance(node, ast.Raise) and node.exc is not None:
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = _dotted(target)
            if name and name.rsplit(".", 1)[-1][:1].isupper():
                found.add(name)
        elif isinstance(node, ast.ClassDef):
            for base in node.bases:
                name = _dotted(base)
                if name.endswith(("Error", "Exception")):
                    found.add(name)
    found.discard("")
    return found


class Program:
    """一个版本的源码。编译一次，按场景反复建立全新的命名空间来运行。"""

    def __init__(self, source, entry):
        tree = ast.parse(source)
        check(tree)
        self.entry = entry
        self.exceptions = exception_names(tree)
        self.skipped = []
        self.imports = []
        self.units = []
        self.modules = set()
        self.awaited, self.plainly, self.entered, self.streams = waits(tree)
        self.asks = asked_only(tree)
        self.queues = any(isinstance(n, ast.Attribute) and n.attr in {"popleft", "appendleft"} for n in ast.walk(tree))
        self._collect(tree.body)

    def follow(self, original):
        """改动版去掉了await的调用，仍然是要等待的调用。"""
        self.awaited, self.entered, self.streams = self.awaited | original.awaited, self.entered | original.entered, self.streams | original.streams
        self.plainly, self.asks = original.plainly, self.asks | original.asks
        return self

    def later(self, path):
        """这个外部调用要不要等待。同名方法有的要等有的不用等时，按全名区分。"""
        leaf, name = _leaf(path), _plain(path)
        if leaf not in {a.rpartition(".")[2] for a in self.awaited}:
            return False
        return name in self.awaited or leaf not in {p.rpartition(".")[2] for p in self.plainly} or name not in self.plainly

    def _collect(self, body):
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.imports.append(node)
                self.modules |= {a.name.split(".")[0] for a in node.names} if isinstance(node, ast.Import) else {(node.module or "").split(".")[0]}
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._strip(node)
                plain = self._compile(node, raw=True)
                self.units.append((node.name, self._compile(node), True, plain))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if len(targets) == 1 and isinstance(targets[0], ast.Name) and node.value is not None:
                    plain_node = ast.copy_location(ast.Assign(targets=targets, value=node.value), node)
                    plain = self._compile(plain_node, raw=True)
                    self.units.append((targets[0].id, self._compile(plain_node), False, plain))
            elif isinstance(node, (ast.Try, ast.If)):
                self._collect([n for n in node.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef))])

    def _strip(self, node):
        for item in ast.walk(node):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                keep = []
                for d in item.decorator_list:
                    name = _dotted(d)
                    if name in KEEP_DECORATORS or name.endswith((".setter", ".getter")):
                        keep.append(d)
                    else:
                        self.skipped.append(f"{item.name}: @{ast.unparse(d)[:60]}")
                item.decorator_list = keep

    def _compile(self, node, raw=False):
        """raw为真时一字不改，供实跑使用；否则插桩，供探查使用。"""
        node = Handlers().visit(node)
        tree = ast.Module(body=[node if raw else Instrument(node).visit(node)], type_ignores=[])
        return compile(ast.fix_missing_locations(tree), "<学生代码>", "exec", dont_inherit=True, flags=__import__("__future__").annotations.compiler_flag)

    def namespace(self, world, plain=False):
        if plain:
            def make(name):
                return Fake(name, world)

            shims = stage_modules(world, self.modules) if self.imports else {}
            given = {**safe_builtins(world, world), "isinstance": _stage_isinstance(world), "len": len, "type": _stage_type, "open": make("open"), "input": make("input")}
            ns = {"__builtins__": given, "__name__": "module", "__file__": "main.py", "_pp_any": (Exception, sys.modules["asyncio"].CancelledError) if "asyncio" in sys.modules else Exception}
            return self._load(world, shims, ns, make, 3)
        runtime = _Runtime(world)
        shims = facades(world, runtime) if self.imports else {}
        ns = {
            "__builtins__": safe_builtins(world, runtime), "__name__": "module", "__file__": "main.py",
            "_pp_tick": runtime.tick, "_pp_is": runtime.is_, "_pp_in": runtime.in_, "_pp_item": runtime.item,
            "_pp_get": runtime.get, "_pp_dig": runtime.dig, "_pp_num": runtime.number, "_pp_atoms": runtime.atoms, "_pp_join": runtime.join, "_pp_name": _name_of,
            "_pp_await": runtime.await_, "_pp_unpack": runtime.unpack, "_pp_map": runtime.mapping, "_pp_each": runtime.each, "_pp_any": Exception, "_pp_truth": _truth,
        }
        return self._load(world, shims, ns, lambda name: Probe(name, world), 1)

    def _load(self, world, shims, ns, make, which):
        MODE["world"] = world
        world.classes = {}
        world.quiet = True
        for node in self.imports:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    module = alias.name if alias.asname else alias.name.split(".")[0]
                    ns[bound] = shims.get(module) or _module(make(bound))
            else:
                for alias in node.names:
                    bound = alias.asname or alias.name
                    shim = shims.get(node.module or "")
                    if shim is not None and alias.name in vars(shim):
                        ns[bound] = getattr(shim, alias.name)
                    else:
                        ns[bound] = make(bound)
        for name in self.exceptions:
            root, _, rest = name.partition(".")
            if not rest:
                if root not in vars(__import__("builtins")) and not any(u[0] == root and u[2] for u in self.units):
                    ns[root] = make_class(root)
            else:
                target = ns.get(root)
                if isinstance(target, (Probe, Fake)):
                    world.cache[f"{target._pp_path}.{rest}"] = make_class(name)
        env = _Fallback(ns, make)
        for unit in self.units:
            name, is_def = unit[0], unit[2]
            try:
                exec(unit[which], env)
            except (Stop, Hang):
                raise
            except Exception:
                env[name] = make(name)
            value = env.get(name)
            if isinstance(value, (Probe, Fake)) and not is_def:
                env[name] = make(name)
            elif not is_def and which == 1 and tracked(value, name, world) is not None:
                env[name] = tracked(value, name, world)
            if isinstance(value, type) and issubclass(value, BaseException):
                world.classes[name] = value
        world.quiet = False
        world.begin()
        return env


def tracked(value, path, world):
    """空容器换成会登记线索的同类容器：里面已经有东西时会怎样，也值得一试。"""
    if not isinstance(value, (dict, list, set)) or value:
        return None
    if isinstance(value, dict):
        return TDict({}, path, world, getattr(value, "default_factory", None) or (int if _kind_name(value) == "Counter" else None))
    if isinstance(value, set):
        return TSet((), path, world)
    world.want(path, {"n": 1}, {"n": 2})
    world.used.setdefault(path, {"n": 0})
    return TList([], path, world)


def waits(tree):
    """外部调用里哪些要等待。返回四组名字：要等待的、直接用结果的、放进async with的、用async for逐条读的。"""
    calls = {id(n): n for n in ast.walk(tree) if isinstance(n, ast.Call)}
    awaited, entered, streams, later = set(), set(), set(), set()

    def inside(node):
        for item in ast.walk(node):
            if isinstance(item, ast.Call):
                awaited.add(id(item))
            elif isinstance(item, ast.Starred) and isinstance(item.value, ast.Name):
                later.add(item.value.id)
        if isinstance(node, ast.Name):
            later.add(node.id)

    for node in ast.walk(tree):
        if isinstance(node, ast.Await):
            if isinstance(node.value, ast.Call):
                awaited.add(id(node.value))
            elif isinstance(node.value, ast.Name):
                later.add(node.value.id)
        elif isinstance(node, ast.Call) and _tail(node.func) in GATHERS:
            for part in (*node.args, *(k.value for k in node.keywords)):
                inside(part)
        elif isinstance(node, ast.AsyncWith):
            entered |= {_tail(i.context_expr.func) for i in node.items if isinstance(i.context_expr, ast.Call)}
        elif isinstance(node, ast.AsyncFor) or isinstance(node, ast.comprehension) and node.is_async:
            streams.add(_tail(node.iter.func if isinstance(node.iter, ast.Call) else node.iter))
    for node in ast.walk(tree):  # 先放进列表，之后一起等
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in later for t in node.targets):
            inside(node.value)
        elif isinstance(node, ast.Call) and _tail(node.func) == "append" and isinstance(node.func, ast.Attribute) and _tail(node.func.value) in later:
            for part in node.args:
                inside(part)
    names = {k: _dotted(n.func) or _tail(n.func) for k, n in calls.items()}
    return {names[k] for k in awaited} - {""}, {v for k, v in names.items() if k not in awaited} - {""}, entered - {""}, streams - {""}


GATHERS = frozenset({"gather", "create_task", "ensure_future", "wait_for", "shield", "as_completed"})


def _tail(node):
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _truth(value):
    """只用来判断真假的取值直接定成True或False。"""
    if isinstance(value, Probe) and value._pp_value is _MISSING:
        return value._pp_resolve({"v": True}, {"v": False})
    return value


def _module(value):
    """导入的模块不是文本也不是列表，os.replace这样的方法都是对外调用。"""
    if isinstance(value, Probe):
        object.__setattr__(value, "_pp_service", True)
    return value


class _Fallback(dict):
    """找不到的全局名按外部依赖处理。"""

    def __init__(self, items, make):
        dict.__init__(self, items)
        self._pp_make = make

    def __missing__(self, name):
        builtin = self["__builtins__"]
        if name in builtin:
            return builtin[name]
        if name.startswith("_pp_"):
            raise NameError(name)
        value = self._pp_make(name)
        self[name] = value
        return value


# ---------- 实跑：原样的代码，按剧本回应的外部依赖，虚拟的时间 ----------


class Unscripted(BaseException):
    """剧本里没写到的取值。args是(路径, 需要什么样的值, 参考值)。不继承Exception，避免被业务代码接住。"""


WRITES = frozenset({"set", "put", "save", "store", "write", "setex", "cache_set"})
READS = frozenset({"get", "load", "read", "fetch", "lookup", "cache_get", "peek"})
DROPS = frozenset({"delete", "remove", "invalidate", "evict", "discard"})
SHAPED = frozenset(
    "append extend popleft appendleft sort reverse items keys values setdefault strip lstrip rstrip lower upper split rsplit splitlines startswith endswith "
    "encode isdigit isalpha isalnum isspace casefold zfill removeprefix removesuffix partition rpartition".split()
)


class Fake:
    """外部对象。只能取属性、调用、等待、传来传去和判断有没有；要参与计算的值必须是剧本给出的真实Python对象。"""

    def __init__(self, path, stage):
        vars(self).update(_pp_path=path, _pp_stage=stage, _pp_own={})

    __name__ = property(lambda self: _leaf(self._pp_path))

    def _pp_need(self, kind, like=None):
        self._pp_stage.miss(self._pp_path, kind, like)

    def __getattr__(self, name):
        if name.startswith(("__", "_pp_")):
            raise AttributeError(name)
        if name in self._pp_own:
            return self._pp_own[name]
        path, stage = self._pp_path, self._pp_stage
        full = f"{path}.{name}"
        if full in CLOCKS:
            return lambda: stage.clock
        stage.asked.add(full)
        spec = stage.spec(full)
        if spec is not None and "absent" in spec:
            raise AttributeError(name)
        if spec is None and name in SHAPED and _root(path) not in QUIET and not stage.called(full):
            self._pp_need("text" if name in STR_METHODS else "names" if name == "keys" else "key" if name in {"items", "values", "setdefault"} else "items")
        return stage.give(full)

    def __setattr__(self, name, value):
        self._pp_own[name] = value
        self._pp_stage.event("set", f"{self._pp_path}.{name}", short(value))

    def __delattr__(self, name):
        self._pp_own.pop(name, None)
        self._pp_stage.event("del", f"{self._pp_path}.{name}")

    def __call__(self, *args, **kwargs):
        return self._pp_stage.answer(self._pp_path, args, kwargs)

    def __await__(self):
        yield
        return self

    def __enter__(self):
        self._pp_stage.event("enter", self._pp_path)
        return self

    def __exit__(self, kind, value, trace):
        self._pp_stage.event("exit", self._pp_path, "出错离开" if kind else "")
        return False

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, kind, value, trace):
        return self.__exit__(kind, value, trace)

    def __bool__(self):
        path, stage = self._pp_path, self._pp_stage
        stage.spec(path)
        stage.tested.add(path)
        word = re.search(r"(\w+)['\"\]]*$", path)
        asks = _plain(path)[:-2] in stage.program.asks if path.endswith(")") or "#" in path else bool(word and FLAG.search(word.group(1).strip("_").lower()) and not path.isidentifier())
        if asks and path not in stage.facts and not any(p.startswith((path + ".", path + "[", path + "(")) for p in (*stage.facts, *stage.touched)):
            self._pp_need("yes")
        return True

    def __hash__(self):
        return hash(self._pp_path)

    def __eq__(self, other):
        if other is self or other is None or isinstance(other, Fake):
            return other is self
        self._pp_need("like", other)

    def __ne__(self, other):
        return not self == other

    def __contains__(self, item):
        spec = self._pp_stage.spec(f"{short(item)} in {self._pp_path}")
        if spec is None:
            self._pp_need("items")
        return bool(spec["v"])

    def __getitem__(self, key):
        self._pp_need("items" if isinstance(key, (int, slice)) and not isinstance(key, bool) else "key", key)

    def __setitem__(self, key, value):
        self._pp_need("key", key)

    def _pp_count(self, *_):
        self._pp_need("number")

    def _pp_order(self, other):
        self._pp_need("above" if isinstance(other, (int, float)) else "text" if isinstance(other, str) else "number", other)

    __lt__ = __le__ = __gt__ = __ge__ = _pp_order
    __int__ = __float__ = __index__ = __neg__ = __abs__ = __round__ = _pp_count
    __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = __floordiv__ = __rfloordiv__ = __mod__ = __rmod__ = __pow__ = __rpow__ = _pp_count

    def __add__(self, other):
        self._pp_need("text" if isinstance(other, str) else "items" if isinstance(other, (list, tuple)) else "number")

    __radd__ = __add__

    def __len__(self):
        self._pp_need("items")

    def __iter__(self):
        self._pp_need("items")

    def __aiter__(self):
        self._pp_need("items")

    def __str__(self):
        return f"‹{self._pp_path}›"

    __repr__ = __str__

    def __format__(self, spec):
        if spec:
            self._pp_need("number")
        return str(self)

    def __deepcopy__(self, memo):
        return self

    def __copy__(self):
        return self


class Page(dict):
    """外部给回来的字典。剧本没写到的键不许当成没有，要停下来问。"""

    def _pp_ask(self, key):
        me = vars(self)
        me["_pp_stage"].asked.add(f"{me['_pp_path']}[{short(key)}]")
        if key in me["_pp_first"]:
            me["_pp_stage"].mark(f"{me['_pp_path']}[{short(key)}]")
        elif key in me["_pp_gone"]:
            me["_pp_stage"].spec(f"{me['_pp_path']}[{short(key)}]")
        elif not dict.__contains__(self, key):
            me["_pp_stage"].miss(f"{me['_pp_path']}[{short(key)}]", "key", None)

    def __getattr__(self, name):
        if name.startswith("_") or not dict.__contains__(self, name):
            raise AttributeError(f"'dict' object has no attribute '{name}'")
        return self[name]

    def __bool__(self):
        return True

    def __getitem__(self, key):
        self._pp_ask(key)
        return dict.__getitem__(self, key)

    def __setitem__(self, key, value):
        me = vars(self)
        if _root(me["_pp_path"]) not in me["_pp_stage"].owned:
            me["_pp_stage"].event("set", f"{me['_pp_path']}[{short(key)}]", short(value))
        dict.__setitem__(self, key, value)

    def __contains__(self, key):
        self._pp_ask(key)
        return dict.__contains__(self, key)

    def get(self, key, default=None):
        self._pp_ask(key)
        return dict.get(self, key, default)

    def pop(self, key, *default):
        self._pp_ask(key)
        vars(self)["_pp_gone"].add(key)
        return dict.pop(self, key, *default)

    def setdefault(self, key, default=None):
        self._pp_ask(key)
        return dict.setdefault(self, key, default)

    def __delitem__(self, key):
        self._pp_ask(key)
        vars(self)["_pp_gone"].add(key)
        dict.__delitem__(self, key)

    def copy(self):
        me = vars(self)
        return page(dict(self), me["_pp_path"], me["_pp_gone"], me["_pp_stage"])

    __copy__ = copy


def page(items, path, gone, stage):
    out = Page(items)
    vars(out).update(_pp_path=path, _pp_stage=stage, _pp_gone=set(gone), _pp_first={k: id(v) for k, v in items.items()})
    return out


def _untouched(value):
    """外部给的字典原样交了回去。"""
    return isinstance(value, Page) and {k: id(v) for k, v in dict.items(value)} == vars(value)["_pp_first"]


class Line(list):
    """代码把它当队列用时，补上从左边取的两个方法。"""

    def popleft(self):
        return self.pop(0)

    def appendleft(self, item):
        self.insert(0, item)


class Rows:
    """能用async for逐条读的一串结果。"""

    def __init__(self, items):
        self._pp_rows = list(items)

    async def __aiter__(self):
        for item in self._pp_rows:
            await _Breath()
            yield item


class Reply:
    """既能await又能放进async with的调用结果。"""

    def __init__(self, job):
        self._pp_job, self._pp_result = job, None

    def __await__(self):
        return self._pp_job.__await__()

    async def __aenter__(self):
        value = self._pp_result = await self._pp_job
        return await value.__aenter__() if hasattr(value, "__aenter__") else value

    async def __aexit__(self, kind, value, trace):
        return await self._pp_result.__aexit__(kind, value, trace) if hasattr(self._pp_result, "__aexit__") else False


class _Breath:
    """让出一次执行权。同时发起的几件事因此真的会交错。"""

    def __await__(self):
        yield


class Stage:
    """一次实跑。facts是剧本：每个路径取什么值、哪次调用失败。时间是虚拟的，等待不占真实时间。"""

    len_, range_ = staticmethod(len), range
    sleep = None
    used = property(lambda self: {})
    knobs = property(lambda self: self.facts)

    def __init__(self, program, facts, fixed, touched, handled, limit):
        self.program, self.facts, self.fixed, self.touched, self.handled = program, facts, fixed, touched, handled  # touched按读到的先后排列
        self.limit, self.steps, self.lines = limit, 0, []
        self.events, self.notes, self.cache, self.calls, self.saved = [], [], {}, {}, {}
        self.flying, self.peak, self.beside, self.classes, self.born = {}, {}, set(), {}, {}
        self.clock, self.quiet, self.me, self.owned = 1000.0, False, None, set()
        self.hit, self.offered, self.muted, self.gap, self.stuck, self.loop, self.over = set(), {}, 0, None, "", None, False
        self.asked, self.told, self.tested, self.params = set(), [], set(), []

    def begin(self):
        """模块载入和构造函数里的动作不算在这次调用里。"""
        for box in (self.events, self.notes, self.calls, self.saved, self.flying, self.peak, self.beside, self.told):
            box.clear()
        self.clock, self.steps = 1000.0, 0

    def miss(self, path, kind, like=None):
        self.gap = self.gap or Unscripted(path, kind, like)
        raise self.gap

    def want(self, *_):
        """探查时用来登记线索，实跑不需要。"""

    def get(self, path):
        return self.give(path)

    def print_(self, *args, **_):
        self.event("print", "print", " ".join(str(a) for a in args)[:TEXT_LIMIT])

    def event(self, kind, path, detail=""):
        if not self.quiet and _root(path) not in QUIET and len(self.events) < 40:
            self.events.append([kind, path, clip(detail, DETAIL_LIMIT)])

    def spec(self, path):
        key = path if path in self.facts else _plain(path)
        found = self.facts.get(key)
        if found is not None:
            if self.muted:
                self.offered[key] = 1
            else:
                self.hit.add(key)
        return found

    def mark(self, path):
        """字典里的这一项真的被读到了。"""
        for base in {path, _plain(path)}:
            self.hit.update(k for k in self.offered if k.startswith(base) and not re.sub(r"\[\d+\]", "", k[len(base):]))

    def called(self, path):
        """剧本里这条路径是被当作外部调用的。"""
        return path + "()" in self.touched or any(p.startswith((path + "(", "!" + path)) for p in self.facts)

    def _children(self, path):
        """剧本里提到过的下一层下标：键 → 完整路径。"""
        plain, out = _plain(path), {}
        for p in (*self.facts, *self.touched):
            for base in {path, plain}:
                if p.startswith(base + "[") and p.endswith("]") and "]" not in (inner := p[len(base) + 1: -1]):
                    key = self._key(inner)
                    if key is not _MISSING:
                        out[key] = f"{path}[{inner}]"
        return out

    def _key(self, text):
        """路径里的下标还原成真的键。键本身可以是另一个外部对象。"""
        refs = []

        def hold(found):
            refs.append(found.group(1))
            return f"_{len(refs) - 1}"

        def read(node):
            if isinstance(node, ast.Constant):
                return node.value
            if isinstance(node, ast.Tuple):
                return tuple(read(n) for n in node.elts)
            if isinstance(node, ast.Name):
                return self.give(refs[int(node.id[1:])])
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                return -read(node.operand)
            raise ValueError(text)

        try:
            return read(ast.parse(re.sub("‹([^‹›]*)›", hold, text), mode="eval").body)
        except (ValueError, SyntaxError, IndexError):
            return _MISSING

    def give(self, path):
        if path not in self.cache:
            self.cache[path] = self.build(path, self.spec(path) or {})
        return self.cache[path]

    def build(self, path, spec):
        if "v" in spec:
            value = _fresh(spec["v"])
        elif "n" in spec:
            value = self._row([f"{path}[{i}]" for i in range(spec["n"])])
        else:
            children = self._children(path)
            names = {k: p for k, p in children.items() if isinstance(k, (str, tuple, Fake))}
            if "d" in spec or names:
                for i in range(spec.get("size", 0)):
                    names.setdefault(f"key{i + 1}", f"{path}[{f'key{i + 1}'!r}]")
                there = {k: p for k, p in names.items() if self._there(k, p, path)}
                self.muted += 1
                try:
                    value = page({k: self.give(p) for k, p in there.items()}, path, set(names) - set(there), self)
                finally:
                    self.muted -= 1
                if "d" in spec:
                    for p in there.values():
                        self.mark(p)
                    return {**value}  # 内容完全由剧本给定
            elif children:
                value = self._row([f"{path}[{i}]" for i in range(max(children) + 1)])
            else:
                value = Fake(path, self)
        if isinstance(value, list):
            return set(value) if spec.get("as") == "set" else Rows(value) if _leaf(path) in self.program.streams else Line(value) if self.program.queues else value
        return value

    def _row(self, paths):
        """列表里的各项写成同一个样子：没说明的那几项，照着说明得最全的一项来。"""
        def told(path):
            return [k for k in (*self.facts, *self.touched) if k.startswith(path) and (k[len(path):][:1] in {".", "["} or k == path and self.facts.get(k, {"o": 1}) != {"o": 1})]

        model = max(paths, key=lambda p: len(told(p)), default="")
        keys = told(model) if model else []
        for path in paths:
            if keys and not told(path):
                for key in keys:
                    mine = path + key[len(model):]
                    if key in self.touched:
                        self.touched[mine] = 1
                    if key in self.facts:
                        made_up = self.facts[key] == {"v": _sample_text(key)}
                        self.facts[mine] = {"v": _sample_text(mine)} if made_up else self.facts[key]
        return [self.give(p) for p in paths]

    def _there(self, key, child, path):
        said = self.facts.get(f"{short(key)} in {_plain(path)}")
        return "absent" not in (self.facts.get(child) or self.facts.get(_plain(child)) or {}) and said != {"v": False}

    def answer(self, path, args, kwargs):
        """外部调用：按剧本回应。要等待的调用在真正开始执行时才算发生。"""
        leaf = _leaf(path)
        shown = ", ".join([*(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())])
        if _root(path) in QUIET:
            if not self.quiet and len(self.notes) < 20:
                self.notes.append([leaf, clip(shown, TEXT_LIMIT)])
            return Fake(path + "()", self)
        if self.quiet or not self.program.later(path):
            return self._respond(path, leaf, shown, args, kwargs, False)[0]
        job = self._run(path, leaf, shown, args, kwargs)
        return Reply(job) if leaf in self.program.entered else job

    def _respond(self, path, leaf, shown, args, kwargs, soon):
        count = self.calls[path] = self.calls.get(path, 0) + 1
        nth = f"{path}()#{count}" if count > 1 else f"{path}()"
        plain = _plain(path)
        if leaf[:1].isupper() and "." not in path:
            return self.give(f"{leaf}(…)" if shown else nth), None, False
        self.event("call", path, shown)
        key = next((k for k in (f"!{plain}#{count}", f"!{plain}") if k in self.facts), None)
        spec = self.facts[key] if key else {}
        if key:
            self.hit.add(key)
        error = make_exception(spec["raise"], self) if "raise" in spec else None
        hang = "hang" in spec
        self.told.append([path, count, spec if key else None])
        if hang and kwargs.get("timeout") is not None:
            error, hang = make_exception(next((h for h in self.handled if "timeout" in h.lower()), "TimeoutError"), self), False
        if soon:
            return (None if error or hang else self._recall(path, nth, leaf, args, kwargs)), error, hang
        if error is not None:
            raise error
        if hang:
            raise Hang(plain)
        return self._recall(path, nth, leaf, args, kwargs), None, False

    def _recall(self, path, nth, leaf, args, kwargs):
        """写进去的东西读得回来。剧本单独说了这一次读到什么时听剧本的。"""
        owner = path.rpartition(".")[0]
        if owner and args:
            key = (owner, short(args[0]))
            if leaf in WRITES and (len(args) > 1 or "value" in kwargs):
                self.saved[key] = args[-1] if leaf == "setex" else args[1] if len(args) > 1 else kwargs["value"]
            elif leaf in DROPS:
                self.saved[key] = None
            elif leaf in READS and key in self.saved and nth not in self.fixed:
                self.told[-1][2] = {"kept": encode(self.saved[key])}
                return self.saved[key]
        return self.give(nth)

    async def _run(self, path, leaf, shown, args, kwargs):
        name = _plain(path)
        value, error, hang = self._respond(path, leaf, shown, args, kwargs, True)
        self.flying[name] = self.flying.get(name, 0) + 1
        self.peak[name] = max(self.peak.get(name, 0), self.flying[name])
        self.beside |= {(*sorted((name, other)),) for other, n in self.flying.items() if n and other != name}
        try:
            await _Breath()
            if hang:
                self.stuck = name
                await self.loop.create_future()
            if error is not None:
                raise error
            return value
        finally:
            self.flying[name] -= 1

    def trace(self, frame, event, arg):
        if frame.f_code.co_filename != "<学生代码>":
            return None
        if event == "line":
            self.steps += 1
            if len(self.lines) < 200 and frame.f_lineno != frame.f_code.co_firstlineno:
                self.lines.append(frame.f_lineno)
            if self.steps > self.limit:
                self.over = True
                raise Stop()
        return self.trace

    def drive(self, job):
        """协程交给标准库的事件循环去跑，结束后收走没人等的任务。"""
        if not isinstance(job, types.CoroutineType):
            return job
        import asyncio

        loop = self.loop = virtual_loop(self)
        watch = sys.gettrace()
        try:
            return loop.run_until_complete(job)
        except Hang:
            _LOOP.clear()
            raise
        finally:
            sys.settrace(None)
            if _LOOP and (left := asyncio.all_tasks(loop)):
                self.quiet = True
                for task in left:
                    task.cancel()
                loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
                self.quiet = False
            sys.settrace(watch)


def guess(path, kind, like):
    """剧本里缺的取值按固定规则补上，和探查时用的是同一套规则。"""
    if kind == "above":
        step = 1 if isinstance(like, int) or float(like).is_integer() else 0.1
        return {"v": _tidy(_raw(like) + step)}
    if kind == "like":
        return {"v": _raw(like)} if isinstance(like, (bool, int, float, str)) else {"o": 1}
    if kind == "number":
        return {"v": _index_of(path) + 1 if path.endswith("]") else 2}
    if kind == "yes":
        return {"v": True}
    if kind == "text":
        return {"v": _sample_text(path)}
    if kind == "items":
        need = like + 1 if isinstance(like, int) and not isinstance(like, bool) and like >= 0 else 1
        return {"n": max(need, 1 if "(" in path else 2)}
    return {"d": 1} if kind == "names" else {"d": 1, "size": 2}


_LOOP = []


def virtual_loop(stage):
    """事件循环是标准库自己的，只有时钟是假的：没有别的事可做时，时间直接跳到下一个定时点；连定时点都没有，就是永远等下去。"""
    if not _LOOP:
        import asyncio
        import logging
        import warnings

        class Clock:
            stage = None

            def select(self, timeout=None):
                if timeout is None:
                    raise Hang(self.stage.stuck)
                self.stage.clock += max(0, timeout)
                return ()

            def close(self):
                """没有真的占用系统资源。"""

        class Loop(asyncio.BaseEventLoop):
            def time(self):
                return self._selector.stage.clock

            def _process_events(self, events):
                """没有真实的网络事件。"""

            def _write_to_self(self):
                """只有一个线程，不需要唤醒。"""

        logging.getLogger("asyncio").disabled = True
        warnings.simplefilter("ignore")
        loop = Loop()
        loop._selector = Clock()
        _LOOP.append(loop)
    _LOOP[0]._selector.stage = stage
    return _LOOP[0]


ASYNC_NAMES = (
    "wait_for wait ensure_future Lock Semaphore BoundedSemaphore Event Queue PriorityQueue LifoQueue Condition TaskGroup timeout shield as_completed iscoroutine "
    "iscoroutinefunction CancelledError TimeoutError QueueEmpty QueueFull FIRST_COMPLETED ALL_COMPLETED FIRST_EXCEPTION current_task get_running_loop"
).split()


def stage_modules(stage, names):
    """和真实模块同名同义，只有时间、随机数和标识符固定下来。"""
    base = facades(stage, stage)
    now = lambda: stage.clock  # noqa: E731

    def pause(seconds=0):
        stage.event("sleep", "sleep", short(seconds))
        stage.clock += float(seconds)

    base["time"] = Namespace("time", time=now, monotonic=now, perf_counter=now, sleep=pause, strftime=lambda *a: "2026-01-15 09:00:00")
    if "asyncio" not in names:
        return base
    import asyncio

    async def asleep(seconds=0, result=None):
        stage.event("sleep", "sleep", short(seconds))
        return await asyncio.sleep(seconds, result)

    async def to_thread(function, *args, **kwargs):
        await _Breath()
        return function(*args, **kwargs)

    def create_task(job, **_):
        stage.event("call", "asyncio.create_task", getattr(job, "__name__", SAY["task"]))
        return asyncio.create_task(job)

    base["asyncio"] = Namespace("asyncio", sleep=asleep, run=stage.drive, to_thread=to_thread, gather=asyncio.gather, create_task=create_task,
                                **{n: getattr(asyncio, n) for n in ASYNC_NAMES})
    return base


def _stage_isinstance(stage):
    def test(value, kinds):
        kinds = kinds if isinstance(kinds, tuple) else (kinds,)
        real = tuple(k for k in kinds if isinstance(k, type))
        if real and isinstance(value, real):
            return True
        if not isinstance(value, Fake):
            return False
        said = stage.spec(f"{_plain(value._pp_path)} 是 {'/'.join(_type_name(k) for k in kinds)}")
        return bool(said["v"]) if said else len(real) < len(kinds)

    return test


def _stage_type(value):
    if isinstance(value, Fake):
        return Fake(f"type({_plain(value._pp_path)})", value._pp_stage)
    return dict if isinstance(value, (Page, Bag)) else list if isinstance(value, Line) else type(value)


def furnish(box, path, stage):
    """给已有的空容器放上剧本里说好的内容。"""
    make = getattr(box, "default_factory", None)
    whole = stage.spec(path) or {}
    if isinstance(whole.get("v"), dict):
        box.clear()
        box.update({k: make(v) if isinstance(make, type) and isinstance(v, list) else v for k, v in _fresh(whole["v"]).items()})
        return
    children = stage._children(path)
    for i in range(whole.get("size", 0)):
        children.setdefault(f"key{i + 1}", f"{path}[{f'key{i + 1}'!r}]")
    for key, child in children.items():
        if "absent" in (stage.spec(child) or {}) or dict.__contains__(box, key):
            continue
        value = stage.give(child)
        if isinstance(value, Fake) and make is not None:
            value = make()
        dict.__setitem__(box, key, make(value) if isinstance(make, type) and isinstance(value, list) and not isinstance(value, make) else value)


def seat(program, env, stage):
    """准备调用。参数、对象状态和模块级变量都按剧本布置成真实的Python对象。"""
    for unit in program.units:
        if not unit[2]:
            settle_box(env, unit[0], unit[0], stage)
    owner, _, name = program.entry.rpartition(".")
    if not owner:
        fn = env[name]
        args, kwargs, params = _inputs(getattr(fn, "__wrapped__", fn), stage)
        return (lambda: fn(*args, **kwargs)), params
    cls = env[owner]
    if not isinstance(cls, type):
        raise Unsupported("no_class")

    def missing(self, attr):
        if attr.startswith(("__", "_pp_")) or "absent" in (stage.spec(f"self.{attr}") or {}):
            raise AttributeError(attr)
        value = vars(self)[attr] = stage.give(f"self.{attr}")
        stage.born[attr] = shape(value)
        return value

    if "__getattr__" not in vars(cls):
        cls.__getattr__ = missing
    me = cls.__new__(cls) if issubclass(cls, dict) else object.__new__(cls)
    init = vars(cls).get("__init__")
    if init is not None:
        stage.quiet = True
        args, kwargs, _ = _inputs(init, stage, skip=1, prefix="self.")
        try:
            init(me, *args, **kwargs)
        except Exception:  # noqa: S110 构造函数走不完时，用到的属性再按剧本补
            pass
        stage.begin()
        stage.quiet = False
    for key in list(vars(me)):
        settle_box(vars(me), key, f"self.{key}", stage)
    stage.me = me
    raw = vars(cls).get(name)
    if isinstance(raw, property):
        return (lambda: raw.fget(me)), {}
    fn = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
    args, kwargs, params = _inputs(getattr(fn, "__wrapped__", fn), stage, skip=0 if isinstance(raw, staticmethod) else 1)
    lead = [] if isinstance(raw, staticmethod) else [cls if isinstance(raw, classmethod) else me]
    return (lambda: fn(*lead, *args, **kwargs)), params


def settle_box(space, key, path, stage):
    """已有的变量按剧本换成指定的值，容器的种类不变。"""
    value = space.get(key)
    spec = stage.facts.get(path)
    if isinstance(value, dict) and not (spec and "n" in spec):
        furnish(value, path, stage)
    elif isinstance(value, Fake):
        if value._pp_path != path:
            space[key] = stage.give(path)
    elif spec is not None and "default" not in spec and "o" not in spec and not callable(value):
        given = stage.give(path)
        kind = _kind_name(value)
        space[key] = type(value)(given, value.maxlen) if kind == "deque" and isinstance(given, list) else type(value)(given) if kind in {"set", "tuple"} else given


def _inputs(fn, stage, skip=0, prefix=""):
    """有默认值又没有特别说明的参数不传，让代码自己的默认值生效。"""
    code = fn.__code__
    names = code.co_varnames[: code.co_argcount][skip:]
    extra = code.co_varnames[code.co_argcount: code.co_argcount + code.co_kwonlyargcount]
    count = len(fn.__defaults__ or ())
    optional = {*(names[len(names) - count:] if count else ()), *(fn.__kwdefaults__ or {})}
    args, kwargs, params = [], {}, {}
    for name in (*names, *extra):
        spec = stage.facts.get(prefix + name)
        if name in optional and (spec is None or "default" in spec):
            stage.spec(prefix + name)
            continue
        value = params[name] = stage.give(prefix + name)
        if name in extra or name in optional or kwargs:
            kwargs[name] = value
        else:
            args.append(value)
    if not prefix:
        stage.params = [*names, *extra]
        stage.owned = {n for n, v in params.items() if isinstance(v, (list, dict, set))}
    return args, kwargs, params


def _read(value, asked):
    """代码读过这个外部对象的哪些属性，或者这个字典的哪些键。"""
    if isinstance(value, Fake):
        path, stage = value._pp_path, value._pp_stage
        return {p[len(path) + 1:] for p in asked if p.startswith(path + ".") and p[len(path) + 1:].isidentifier() and not stage.called(p)}
    if isinstance(value, Page):
        me = vars(value)
        return {k for k in (*me["_pp_first"], *me["_pp_gone"]) if f"{me['_pp_path']}[{short(k)}]" in asked}
    return set()


def sketch(value, asked, depth=0, kin=frozenset()):
    """情形里的一个取值。外部对象只写代码读过的那几项，同一个列表里的几条写得一样全。"""
    if isinstance(value, Fake) and depth < 5:
        path, stage = value._pp_path, value._pp_stage
        names = sorted(_read(value, asked) | {k for k in kin if isinstance(k, str) and k.isidentifier() and f"{path}.{k}" in stage.touched})
        there = {n: sketch(stage.give(f"{path}.{n}"), asked, depth + 1) for n in names if "absent" not in (stage.spec(f"{path}.{n}") or {})}
        return {"~": path, **({"f": there} if there else {"t": 1} if path in stage.tested else {})}
    if isinstance(value, Page) and depth < 5:
        me = vars(value)
        read = _read(value, asked) | {k for k in kin if k in me["_pp_first"] or k in me["_pp_gone"]}
        rows = [(k, sketch(v, asked, depth + 1)) for k, v in dict.items(value) if k in read]
        rows += [(k, {"~": f"{me['_pp_path']}[{short(k)}]"}) for k in sorted(kin, key=short) if k not in read and rows]
        gone = [short(k) for k in me["_pp_gone"] if k in read]
        if not rows and not gone:
            return {"~": me["_pp_path"]}
        plain_keys = all(isinstance(k, str) and not k.startswith("~") for k, _ in rows)
        out = {"~at": me["_pp_path"], **(dict(rows) if plain_keys else {"~d": [[encode(k), v] for k, v in rows]})}
        return {**out, "~gone": sorted(gone)} if gone else out
    if isinstance(value, Rows):
        value = value._pp_rows
    if isinstance(value, (list, tuple, set)) and depth < 5:
        items = sorted(value, key=short) if isinstance(value, set) else list(value)
        same = frozenset().union(*(_read(v, asked) for v in items))
        rows = [sketch(v, asked, depth + 1, same) for v in items]
        return {"~s": rows} if isinstance(value, set) else {"~t": rows} if isinstance(value, tuple) else rows
    return encode(value)


def setup(program, stage, others):
    """把情形写成一份布置清单：参数和状态各是什么，每个外部调用依次给回什么。只写真的会用到的。"""
    runs = (stage, *others)
    facts = {k: v for s in reversed(runs) for k, v in s.facts.items()}
    fresh = Stage(program, facts, stage.fixed, dict.fromkeys(p for s in runs for p in s.touched), stage.handled, 0)
    fresh.tested = set().union(*(s.tested for s in runs))
    asked, hit = set().union(*(s.asked for s in runs)), set().union(*(s.hit for s in runs))
    # 对象状态和模块级变量是真的字典，读它们没有登记，所以整个列出来
    asked |= {k for k in facts if k.startswith("self.") or k.split("[")[0] in {u[0] for u in program.units if not u[2]}}
    fresh.quiet = True
    rows, seen, calls = [], set(), {}

    def put(path, value):
        """外部对象按读过的属性逐条列，其余整个列出。"""
        shown = sketch(value, asked)
        if path.startswith("self.") and isinstance(shown, dict):
            shown.pop("~gone", None)
        if isinstance(shown, dict) and "~" in shown and "t" not in shown:
            for name in shown.get("f", ()):
                put(f"{path}.{name}", fresh.give(f"{path}.{name}"))
        else:
            rows.append({"k": "arg", "p": path, "v": shown})

    for key, spec in facts.items():
        if key.startswith(("!", "@")) or key not in hit or "default" in spec:
            continue
        if " in " in key or " 是 " in key:
            rows.append({"k": "flag", "p": key, "v": bool(spec.get("v"))})
        elif "(" not in key and (root := key.split("[")[0]) not in seen:
            top = ".".join(root.split(".")[:2]) if root.startswith("self.") else root.split(".")[0]
            seen.add(root)
            if top not in seen or root == top:
                seen.add(top)
                put(top, fresh.give(top))
    for path in sorted(p for p in fresh.tested | asked if "(" not in p and not p.startswith("self.")):
        if (top := _root(path)) not in seen and top in stage.params:
            seen.add(top)
            put(top, fresh.give(top))
    for run in runs:
        for path, count, special in run.told:
            answers = calls.setdefault(path, [])
            if count == len(answers) + 1 and len(answers) < 12:
                answers.append({"~" + next(iter(special)): next(iter(special.values()))} if special else sketch(fresh.give(f"{path}()#{count}" if count > 1 else f"{path}()"), asked))
    place = {name: i for i, name in enumerate(stage.params)}
    rows.sort(key=lambda r: (r["k"] == "flag", place.get(_root(r["p"]), len(place))))
    return rows + [{"k": "call", "p": path, "a": answers} for path, answers in calls.items()]


def play(program, facts, touched, handled, *, fixed=(), repeat=False, memo=False, limit=LINE_LIMIT):
    """按剧本原样执行一遍。中途要用到剧本没写的取值时，补上再从头来。"""
    facts, touched = dict(facts), dict.fromkeys(touched)
    stage = None
    for _ in range(40):
        stage = Stage(program, facts, fixed, touched, handled, limit)
        try:
            env = program.namespace(stage, plain=True)
            call, params = seat(program, env, stage)
            shared = {u[0]: env.get(u[0]) for u in program.units if not u[2]}
            result = act(call, {**shared, **params}, stage, repeat, memo)
            if stage.gap is None:
                return result, stage
            gap = stage.gap
        except Unscripted as error:
            gap = error
        except Unsupported as error:
            return {"o": "unsupported", "v": list(error.args), "e": []}, stage
        except (Stop, Hang):
            break
        path, kind, like = gap.args
        child = f"{path}[{short(like)}]" if kind == "key" and like is not None else path if kind == "key" and path.endswith("]") else ""
        if child:
            if child in touched:
                break
            touched[child] = 1
        elif path in facts and "o" not in facts[path] and "default" not in facts[path]:
            break
        else:
            facts[path] = guess(path, kind, like)
    return {"o": "unsupported", "v": ["no_scenario"], "e": []}, stage


# ---------- 结果整理 ----------


def clip(text, size):
    return text if len(text) <= size else text[: size - 1] + "…"


def patience(ticks):
    """改动版允许的步数。跑到原代码的25倍还没结束，就按停不下来处理。"""
    return min(STEP_LIMIT, max(400, ticks * 25))


def short(value, depth=0):
    """只读地描述一个值，不触发新的取值决定。"""
    if isinstance(value, Probe):
        if value._pp_value is not _MISSING and not isinstance(value._pp_value, Probe):
            return short(value._pp_value, depth)
        return f"‹{value._pp_path}›"
    if isinstance(value, Fake) or _untouched(value):
        return f"‹{vars(value)['_pp_path']}›"
    if isinstance(value, Rows):
        value = value._pp_rows
    if value is None or isinstance(value, bool):
        return repr(value)
    if isinstance(value, float):
        return repr(round(float(value), 6))
    if isinstance(value, int):
        return repr(int(value)) if abs(value) < 10**24 else "很大的整数"
    if isinstance(value, str):
        text = str(value)
        return repr(text if len(text) <= 80 else text[:77] + "...")
    if isinstance(value, bytes):
        return repr(value[:60])
    if depth > 3:
        return "…"
    if isinstance(value, dict):
        rows = [f"{short(k, depth + 1)}: {short(v, depth + 1)}" for k, v in list(dict.items(value))[:8]]
        return "{" + ", ".join(rows + (["…"] if dict.__len__(value) > 8 else [])) + "}"
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if isinstance(value, (set, frozenset)):
            items = sorted(items, key=lambda x: short(x))
        body = ", ".join([short(v, depth + 1) for v in items[:12]] + (["…"] if len(items) > 12 else []))
        if isinstance(value, tuple):
            return f"({body},)" if len(items) == 1 else f"({body})"
        if isinstance(value, (set, frozenset)):
            return "{" + body + "}" if items else "set()"
        return f"[{body}]"
    kind = type(value).__name__
    if isinstance(value, type):
        return value.__name__
    if isinstance(value, BaseException):
        return f"{kind}({', '.join(short(a, depth + 1) for a in value.args)})"
    if kind in {"deque", "zip", "map", "filter", "enumerate", "reversed", "range", "dict_keys", "dict_values", "dict_items", "chain", "islice"}:
        try:
            return f"{kind}({short(list(value), depth + 1)})"
        except Exception:
            return kind
    if kind in {"datetime", "timedelta", "date", "FixedDatetime"}:
        return str(value)
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and depth < 3:
        body = ", ".join(f"{k}={short(v, depth + 1)}" for k, v in list(state.items())[:6] if not k.startswith("_pp_"))
        return f"{kind}({body})"
    if callable(value):
        return f"函数 {getattr(value, '__name__', kind)}"
    return kind


def plain(value, depth=0):
    if isinstance(value, Probe):
        return plain(value._pp_value) if value._pp_value is not _MISSING and not isinstance(value._pp_value, Probe) else str(value)
    if isinstance(value, Fake):
        return str(value)
    if value is None or isinstance(value, (bool, str, int, float)):
        return _raw(value)
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in dict.items(value)}
    if isinstance(value, (list, tuple, set)):
        return [plain(v, depth + 1) for v in value]
    return short(value)


def encode(value, left=None, depth=0):
    """把真实取值写成JSON，留给之后的核对。替身写成{"~": 路径}，太大的部分写成{"~cut": 1}。"""
    left = [400] if left is None else left
    left[0] -= 1
    if left[0] < 0 or depth > 6:
        return {"~cut": 1}
    if isinstance(value, Probe):
        if value._pp_value is not _MISSING and not isinstance(value._pp_value, Probe):
            return encode(value._pp_value, left, depth)
        return {"~": value._pp_path}
    if isinstance(value, Fake) or _untouched(value):
        return {"~": vars(value)["_pp_path"]}
    if isinstance(value, Rows):
        value = value._pp_rows
    if value is None or isinstance(value, (bool, int, float, str)):
        value = _raw(value)
        if isinstance(value, str):
            return value[:2000]
        return value if value is None or abs(value) < 10**24 else {"~o": short(value)}
    if isinstance(value, dict):
        rows = [(_raw(k), encode(v, left, depth + 1)) for k, v in list(dict.items(value))[:120]]
        if all(isinstance(k, str) and not k.startswith("~") for k, _ in rows):
            return dict(rows)
        return {"~d": [[encode(k, left, depth + 1), v] for k, v in rows]}
    if isinstance(value, (set, frozenset)):
        return {"~s": [encode(v, left, depth + 1) for v in sorted(value, key=short)[:200]]}
    if isinstance(value, (list, tuple)) or _kind_name(value) in LISTLIKE:
        rows = [encode(v, left, depth + 1) for v in list(value)[:200]]
        return {"~t": rows} if isinstance(value, tuple) else rows
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and not isinstance(value, type) and not callable(value) and not isinstance(value, BaseException):
        return {"~o": _kind_name(value), "f": {k: encode(v, left, depth + 1) for k, v in list(state.items())[:30] if not k.startswith("_pp_")}}
    return {"~o": short(value)}


LISTLIKE = frozenset({"deque", "dict_keys", "dict_values", "dict_items", "range"})


def _kind_name(value):
    return type(value).__name__


def shape(value, depth=0):
    """判断有没有被改动时用。替身按身份比较，执行途中才定下取值不算改动。"""
    if isinstance(value, (Probe, Fake)):
        return "p", id(value)
    if depth > 6:
        return "…", id(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return "v", _kind_name(_raw(value)), _raw(value)
    if isinstance(value, dict):
        return "d", tuple((shape(k, depth + 1), shape(v, depth + 1)) for k, v in dict.items(value))
    if isinstance(value, (list, tuple)) or _kind_name(value) == "deque":
        return "l", tuple(shape(v, depth + 1) for v in value)
    if isinstance(value, (set, frozenset)):
        return "s", frozenset(shape(v, depth + 1) for v in value)
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and not isinstance(value, type) and not callable(value):
        return "o", id(value), tuple((k, shape(v, depth + 1)) for k, v in state.items() if not k.startswith("_pp_"))
    return "o", id(value)


async def _collect_async(gen):
    out = []
    async for item in gen:
        out.append(item)
        if len(out) >= 60:
            break
    return out


def observe(call, world):
    """执行一次调用，记录返回、异常、对外动作。"""
    start = len(world.events)
    world.peak.clear()
    world.beside.clear()
    if world.trace:
        sys.settrace(world.trace)
    try:
        value = call()
        if isinstance(value, types.CoroutineType):
            value = world.drive(value)
        kind = "return"
        if isinstance(value, types.AsyncGeneratorType):
            kind, value = "yield", world.drive(_collect_async(value))
        elif isinstance(value, types.GeneratorType):
            items = []
            for item in value:
                items.append(item)
                if len(items) >= 60:
                    break
            kind, value = "yield", items
        out = {"o": kind, "v": clip(short(value), VALUE_LIMIT)}
        if MODE["values"]:
            out["r"] = encode(value)
    except Unscripted:
        raise
    except Stop:
        out = {"o": "loop", "v": ""}
    except Hang as error:
        out = {"o": "hang", "v": str(error)}
    except RecursionError:
        out = {"o": "loop", "v": "递归没有尽头"}
    except BaseException as error:
        message = ""
        if error.args and not isinstance(error, (TypeError, AttributeError, NameError)):
            message = short(error.args[0])
        out = {"o": "raise", "v": type(error).__name__, "m": message[:TEXT_LIMIT]}
        if isinstance(error, (TypeError, AttributeError, NameError)) and any(name in str(error) for name in ("Probe", "Fake", "_BoxCall", "Reply", "Rows")):
            out["unsupported"] = str(error)[:TEXT_LIMIT]
    finally:
        if world.trace:
            sys.settrace(None)
    if world.over:
        out = {"o": "loop", "v": ""}
    out["e"] = [list(e) for e in world.events[start:]]
    busy = {k: n for k, n in world.peak.items() if n > 1}
    if busy:
        out["p"] = busy  # 同一个外部调用最多有几次同时在进行
    if world.beside:
        out["t"] = sorted(map(list, world.beside))  # 哪些不同的外部调用同时在进行，两两一组
    return out


def act(call, boxes, world, repeat, memo):
    """执行一次，并比较传进去的容器、对象状态和模块级变量前后有没有变化。"""
    me = world.me
    before = {k: shape(v) for k, v in boxes.items() if isinstance(v, (list, dict, set))}
    state = _state(me)
    result = observe(call, world)
    stopped = result["o"] in {"loop", "hang"}
    if not stopped:
        moved = {k: boxes[k] for k, v in before.items() if shape(boxes[k]) != v}
        moved.update({f"self.{k}": getattr(me, k, None) for k, v in _state(me).items() if state.get(k, world.born.get(k)) != v})
        if moved:
            result["changed"] = {k: short(v) for k, v in moved.items()}
            if MODE["values"]:
                result["after"] = {k: encode(v) for k, v in moved.items()}
    if MODE["values"] and world.notes:
        result["l"] = [list(n) for n in world.notes]
    if repeat and not stopped:
        result["again"] = {"o": result["o"], "v": result["v"], "e": []} if memo else observe(call, world)
    return result


def execute(program, knobs, hints, handled, *, memo=False, limit=STEP_LIMIT):
    """探查：用替身走一遍，找出这段代码在意哪些取值。它只负责提出情形，结论一律以实跑为准。"""
    world = World({k: v for k, v in knobs.items() if k != "@repeat"}, hints, handled, limit)
    try:
        env = program.namespace(world)
        call, params = bind(program, env, world)
    except (Stop, Hang, Unsupported) as error:
        return {"o": "unsupported", "v": list(error.args) if isinstance(error, Unsupported) else ["no_scenario"], "e": []}, world
    return act(call, params, world, knobs.get("@repeat") == 2, memo), world


def script(program, knobs, hints, handled):
    """把一个情形写成完整的剧本：指定的取值，加上探查时用到的默认取值。"""
    _, world = execute(program, knobs, hints, handled)
    told = {k: v for k, v in knobs.items() if k != "@repeat"}
    return {"facts": {**world.used, **told}, "touched": list(world.cache), "handled": handled, "fixed": told, "repeat": knobs.get("@repeat") == 2}, world


def _state(me):
    """对象自己记下的状态。空字典由替身接管，写入时已经登记过，不再重复。"""
    if me is None or isinstance(me, dict):
        return {}
    return {k: shape(v) for k, v in vars(me).items() if not k.startswith("_pp_") and not isinstance(v, (Probe, TDict, Fake))}


def bind(program, env, world):
    """准备调用参数。有默认值的参数使用默认值，其余交给替身或类型提示。"""
    owner, _, name = program.entry.rpartition(".")
    if owner:
        cls = env[owner]
        if not isinstance(cls, type):
            raise Unsupported("no_class")

        def missing(self, attr):
            if attr.startswith("__") or attr.startswith("_pp_"):
                raise AttributeError(attr)
            return world.get(f"self.{attr}")

        if "__getattr__" not in vars(cls):
            cls.__getattr__ = missing
        world.me = self_obj = object.__new__(cls) if not issubclass(cls, dict) else cls.__new__(cls)
        world.quiet = True
        init = vars(cls).get("__init__")
        if init is not None:
            try:
                args, kwargs = arguments(init, world, skip=1, prefix="self.")
                init(self_obj, *args, **kwargs)
            except (Stop, Hang):
                raise
            except Exception:
                pass
        world.quiet = False
        world.begin()
        for key, value in list(vars(self_obj).items()):
            path = f"self.{key}"
            found, spec = world.lookup(path)
            if found:
                vars(self_obj)[key] = world.get(path)
            elif type(value) in (int, float, str):
                vars(self_obj)[key] = track(value, path, world)
            elif tracked(value, path, world) is not None:
                vars(self_obj)[key] = tracked(value, path, world)
            elif isinstance(value, Probe) and value._pp_value is _MISSING:
                vars(self_obj)[key] = world.get(path)
        raw = vars(cls).get(name)
        fn = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
        if isinstance(raw, property):
            return (lambda: raw.fget(self_obj)), {}
        skip = 0 if isinstance(raw, staticmethod) else 1
        args, kwargs, params = arguments(fn, world, skip=skip, named=True)
        lead = [] if isinstance(raw, staticmethod) else [cls if isinstance(raw, classmethod) else self_obj]
        return (lambda: fn(*lead, *args, **kwargs)), params
    fn = env[name]
    target = getattr(fn, "__wrapped__", fn)
    args, kwargs, params = arguments(target, world, named=True)
    return (lambda: fn(*args, **kwargs)), params


def arguments(fn, world, skip=0, prefix="", named=False):
    code = fn.__code__
    names = code.co_varnames[: code.co_argcount][skip:]
    defaults = fn.__defaults__ or ()
    optional = dict(zip(names[len(names) - len(defaults):] if defaults else (), defaults, strict=False))
    args, params = [], {}
    kwargs = {}
    use_keywords = False
    for name in names:
        path = prefix + name
        found, spec = world.lookup(path)
        if name in optional and not found:
            default = optional[name]
            if type(default) in (int, float, str, bool):
                world.used.setdefault(path, {"v": default, "default": 1})
                value = track(default, path, world)
            elif default is None:
                world.want(path, {"v": None}, {"o": 1})
                world.used.setdefault(path, {"v": None, "default": 1})
                use_keywords = True
                continue
            else:
                use_keywords = True
                continue
        else:
            value = world.get(path)
        params[name] = value
        if use_keywords:
            kwargs[name] = value
        else:
            args.append(value)
    for name in code.co_varnames[code.co_argcount: code.co_argcount + code.co_kwonlyargcount]:
        path = prefix + name
        found, _ = world.lookup(path)
        if name in (fn.__kwdefaults__ or {}) and not found:
            default = fn.__kwdefaults__[name]
            if type(default) in (int, float, str, bool):
                world.used.setdefault(path, {"v": default, "default": 1})
                kwargs[name] = track(default, path, world)
            continue
        params[name] = kwargs[name] = world.get(path)
    return (args, kwargs, params) if named else (args, kwargs)


def explore(program, hints, handled, limit, variants=()):
    """从默认场景出发，每次改动一个取值，直到没有新的分歧线索或达到上限。"""
    seen, queue, found, shapes, usual = set(), [({}, 0)], [], {}, set()
    programs = [program, *variants]
    while queue and len(found) < limit:
        knobs, depth = queue.pop(0)
        key = json.dumps(knobs, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        result, world = execute(program, knobs, hints, handled)
        if result["o"] == "unsupported":
            return [], result["v"]
        used = {k: v for k, v in world.used.items() if k not in knobs}
        if not any(k.startswith("!") for k in knobs):
            usual |= {_plain(e[1]) for e in result["e"] if e[0] == "call"}
        found.append({"knobs": knobs, "assumed": used, "steps": world.ticks, "depth": depth})
        if depth >= 5:
            continue
        # 行为一样的场景只深入前几个，把次数留给没见过的走法。
        shape = json.dumps([result["o"], result["v"], result["e"], "again" in result], ensure_ascii=False)
        shapes[shape] = shapes.get(shape, 0) + 1
        if depth and shapes[shape] > 8:
            continue
        wants = dict(world.wants)
        if depth <= 1:
            for other in programs[1:]:
                _, w = execute(other, knobs, hints, handled, limit=patience(world.ticks))
                for path, specs in w.wants.items():
                    bucket = wants.setdefault(path, [])
                    bucket.extend(s for s in specs if s not in bucket)
        if "@repeat" in knobs:
            # 第一次查不到、写入之后第二次能查到，是最常见的先后，不等排队直接看
            settled = {p + "#2": {"o": 1} for p, s in knobs.items() if s == {"v": None} and p.endswith("()") and "#" not in p}
            remembered = {p: s for p, s in settled.items() if s in world.wants.get(p, ()) and p not in knobs}
            if remembered:
                queue.insert(0, ({**knobs, **remembered}, depth + 1))
        passed = result["v"] if result["o"] == "return" else ""
        if passed.startswith("‹") and passed.endswith("()›") and passed[1:-1] not in wants:
            wants[passed[1:-1]] = [{"v": None}]  # 原样交回的结果从没被检查过，看看它是空的会怎样
        for path, specs in wants.items():
            current = knobs.get(path, world.used.get(path))
            for spec in specs[:9]:
                bare = {k: v for k, v in (current or {}).items() if k != "default"}
                if spec == bare:
                    continue
                # 两处同时出错太少见。后一处本来就是为前一处出错准备的，才两处一起看，例如备用服务也挂了
                if path.startswith("!") and (faults := [k for k in knobs if k.startswith("!")]) and (len(faults) > 1 or "#" in path or _plain(path[1:]) in usual):
                    continue
                if "absent" in spec and "[" not in path and "." not in path:
                    continue
                queue.append(({**knobs, path: spec}, depth + 1))
        if depth == 0:
            queue.append(({**knobs, "@repeat": 2}, 1))
    return found, ""


def cost(knobs, hints=None):
    """场景越简单越好懂。改动越多、取值越怪，代价越高。"""
    total = 0.0
    for path, spec in knobs.items():
        total += 1.0
        if isinstance(spec, dict) and spec.get("v", 0) is None and path.isidentifier() and (hints or {}).get(path) != "optional":
            total += 1.2  # 必填参数传None，很少有人这样调用
        if path == "@repeat":
            total += 0.4
        elif "#" in path:
            total += 0.6
        if "hang" in spec if isinstance(spec, dict) else False:
            total += 0.2
        if isinstance(spec, dict) and type(spec.get("v")) in (int, float) and spec["v"] < 0:
            total += 1.5
        if isinstance(spec, dict) and spec.get("n", 0) >= 3:
            total += 0.3
    return round(total, 2)


def _misfit(result, stage, source):
    """类型对不上而报错，又不是因为给了None或缺了键，多半是探查时配错了输入，不能算这段代码的表现。"""
    if result["o"] != "raise" or result["v"] not in {"TypeError", "AttributeError"} or result["v"] in source:
        return False
    return not any(spec.get("v", 0) is None or "absent" in spec for path, spec in stage.facts.items() if path in stage.hit)


def main():
    import time

    sys.setrecursionlimit(400)
    begin = time.perf_counter()
    task = json.loads(sys.stdin.read())
    out = {"ok": True}
    SAY.update(WORDS.get(task.get("lang"), WORDS["en"]) if task.get("lang") else WORDS["zh"])
    try:
        original = Program(task["source"], task["entry"])
    except Unsupported as error:
        return {"ok": False, "why": list(error.args)}
    except (SyntaxError, ValueError, RecursionError):
        return {"ok": False, "why": ["unparsable"]}
    hints, handled = task.get("hints", {}), task.get("handled", [])
    MODE["values"] = bool(task.get("values"))
    if task.get("trace") is not None:
        setting, _ = script(original, task["trace"], hints, handled)
        result, stage = play(original, **setting)
        return {"ok": True, "trace": {"lines": stage.lines, "result": result}, "skipped": original.skipped}
    variants = []
    for row in task.get("variants", [])[:90]:
        try:
            variants.append((row["id"], Program(row["source"], task["entry"]).follow(original), row.get("memo", False)))
        except (Unsupported, SyntaxError, ValueError, RecursionError):
            continue
    if task.get("scenarios") is None:
        scenarios, reason = explore(original, hints, handled, task.get("limit", MAX_SCENARIOS), [v[1] for v in variants])
        if not scenarios:
            return {"ok": False, "why": reason or ["no_scenario"]}
    else:
        scenarios = [{"knobs": k, "assumed": {}, "steps": 0, "depth": 0} for k in task["scenarios"]]
    pool, index = [], {}

    def intern(result):
        key = json.dumps(result, sort_keys=True, ensure_ascii=False)
        if key not in index:
            index[key] = len(pool)
            pool.append(result)
        return index[key]

    kept, groups, unsupported, known = [], {}, 0, set()
    scenarios.sort(key=lambda s: cost(s["knobs"], hints))
    keep_all = task.get("scenarios") is not None or task.get("keep_all", False)
    for item in scenarios:
        if time.perf_counter() - begin > task.get("seconds", 7.0):
            out["truncated"] = True
            break
        knobs = item["knobs"]
        setting, world = script(original, knobs, hints, handled)
        result, stage = play(original, **setting)
        if result["o"] == "unsupported" or "unsupported" in result:
            unsupported += 1
            if not keep_all:
                continue
        if task.get("scenarios") is None and _misfit(result, stage, task["source"]):
            unsupported += 1
            continue
        setting.update(facts=stage.facts, touched=stage.touched)
        base = intern(result)
        cells, hit, others = {}, set(stage.hit), []
        for vid, program, memo in variants:
            other, seen = play(program, **setting, memo=memo, limit=min(LINE_LIMIT, max(1500, stage.steps * 25)))
            if other["o"] == "unsupported" or "unsupported" in other:
                continue
            cell = intern(other)
            if cell != base:
                cells[vid] = cell
                hit |= seen.hit
                others.append(seen)
        if not keep_all:
            # 从没被读到的条件不写进情形，免得题面里出现和结果无关、甚至互相矛盾的话
            knobs = {k: v for k, v in knobs.items() if k in hit or k == "@repeat"}
            key = json.dumps(knobs, sort_keys=True, ensure_ascii=False)
            if key in known or not cells:
                continue
            known.add(key)
        story = setup(original, stage, others)
        # 分组只看哪些版本彼此不同，同一种分法保留最简单的几个场景。布置得一样的只留一个。
        shape = json.dumps([sorted(k for k, c in cells.items() if c == value) for value in sorted(set(cells.values()))])
        if not keep_all:
            told = json.dumps([story, "@repeat" in knobs, base, cells], sort_keys=True, ensure_ascii=False)
            if told in known or groups.get(shape, 0) >= 3:
                continue
            known.add(told)
            groups[shape] = groups.get(shape, 0) + 1
        kept.append({
            "knobs": knobs, "assumed": {k: v for k, v in stage.facts.items() if k in stage.hit and k not in knobs},
            "asked": sorted(world.wants), "idle": [k for k in knobs if k != "@repeat" and k not in stage.hit],
            "cost": cost(knobs, hints), "base": base, "cells": cells, "setup": story,
        })
    out.update(scenarios=kept, outcomes=pool, explored=len(scenarios), unsupported=unsupported,
               variants=[v[0] for v in variants], skipped=original.skipped, ms=round((time.perf_counter() - begin) * 1000))
    return out


if __name__ == "__main__":
    answer = main()
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace"))
