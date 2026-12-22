"""在隔离进程中运行的行为探查器，只依赖标准库。

输入是一段Python源码和若干改动版本。未知的外部依赖（数据库、HTTP客户端、配置）换成会记录动作的替身，
程序走到需要具体值的地方时，再决定这个值，并记下还值得试的其他取值。这样不必准备真实环境，也能看到
“什么条件下，返回什么、抛出什么、先后对外做了什么”。

所有版本在同一组场景下由CPython真实执行。本文件不判断对错，只回报观察到的行为。
"""

import ast
import json
import sys
import types

STEP_LIMIT = 2500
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
LIST_METHODS = frozenset("append extend insert sort reverse".split())
SERVICES = ("client", "session", "http", "request", "redis", "cache", "db", "conn", "api", "store", "queue", "repo", "pool")


class Stop(BaseException):
    """执行步数用完。不继承Exception，避免被业务代码的except吞掉。"""


class Hang(BaseException):
    """外部调用一直没有响应，而调用方又没有设置超时。"""


class Unsupported(Exception):
    """参数依次为原因键、行号、名称。"""


WORDS = {"zh": {"other": "其他值", "now": "现在时间", "fail": "模拟失败", "task": "任务"}, "en": {"other": "something else", "now": "now", "fail": "simulated failure", "task": "task"}}
SAY = dict(WORDS["zh"])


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
        if kind == "list":
            return self.settle(path, {"n": 2})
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
            return track(spec["v"], path, self)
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
    leaf = "".join(ch for ch in _leaf(path) if ch.isalnum() or ch == "_") or "text"
    n = _index_of(path) if path.endswith("]") else None
    return leaf[:12] + (str(n + 1) if n is not None else "1")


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
        if not self._pp_service and "." not in path and "(" not in path and _root(path) not in QUIET:
            if name in STR_METHODS:
                return getattr(self._pp_text(), name)
            if name in LIST_METHODS and "[" not in path:
                return getattr(self._pp_items(), name)
        full = f"{path}.{name}"
        if full in CLOCKS:
            return lambda: _tfloat(world.clock, SAY["now"], world)
        return world.get(full)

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
        if not constructor and not noisy:
            world.event("call", _plain(path), shown)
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
        return self._pp_world.get(f"{self._pp_path}[{short(key)}]")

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
            self._pp_world.want(self._pp_path, {"o": 1}, {"v": None})
            return True
        flag = _leaf(self._pp_path).startswith(("is_", "has_", "enable", "should_", "can_", "allow", "need"))
        if flag:
            return bool(self._pp_resolve({"v": True}, {"v": False}))
        self._pp_world.want(self._pp_path, {"o": 1}, {"v": None})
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
        self._pp_world.event("enter", _plain(self._pp_path))
        return self

    def __exit__(self, kind, value, trace):
        self._pp_world.event("exit", _plain(self._pp_path), "出错离开" if kind else "")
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
            self._pp_world.want(self._pp_path, {"o": 1}, {"v": None})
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
        return f"‹{_plain(self._pp_path)}›"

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

    def __init__(self, items, path, world):
        dict.__init__(self, items)
        self._pp_path, self._pp_world = path, world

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

    def _pp_seed(self, key):
        try:
            if dict.__contains__(self, key):
                return
        except TypeError:
            return
        path = f"{self._pp_path}[{short(key)}]"
        world = self._pp_world
        found, spec = world.lookup(path)
        world.want(path, {"absent": 1}, {"o": 1})
        if found and "absent" not in spec:
            dict.__setitem__(self, key, world.get(path))
        else:
            world.used.setdefault(path, {"absent": 1})

    def __contains__(self, key):
        self._pp_seed(key)
        return dict.__contains__(self, key)

    def __getitem__(self, key):
        self._pp_seed(key)
        return dict.__getitem__(self, key)

    def get(self, key, default=None):
        self._pp_seed(key)
        return dict.get(self, key, default)

    def pop(self, key, *default):
        self._pp_seed(key)
        return dict.pop(self, key, *default)

    def setdefault(self, key, default=None):
        self._pp_seed(key)
        return dict.setdefault(self, key, default)

    def __bool__(self):
        self._pp_walk()
        return dict.__len__(self) > 0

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
        flag = f"{_plain(path)} 是 {'/'.join(_type_name(k) for k in kinds)}"
        found, spec = world.lookup(flag)
        world.want(flag, {"v": True}, {"v": False})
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
            self.world.want(value._pp_path, {"o": 1}, {"v": None})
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
        if isinstance(box, TDict):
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

    def mapping(self, value):
        if isinstance(value, Probe):
            return {} if value._pp_value is _MISSING or isinstance(value._pp_value, Probe) else value._pp_value
        return value

    def join(self, sep, items):
        if isinstance(sep, Probe):
            return sep.join(items)
        if isinstance(sep, str):
            return str(sep).join(str(x) if isinstance(x, Probe) else x for x in items)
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

    def print_(self, *args, **kwargs):
        self.world.event("print", "print", " ".join(str(a) for a in args)[:TEXT_LIMIT])


class Namespace:
    """标准库的有限外观，只放纯函数。"""

    def __init__(self, name, **items):
        self.__dict__.update(items)
        self.__dict__["_pp_label"] = name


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
        return value

    def dumps(value, **options):
        return json.dumps(plain(value), ensure_ascii=options.get("ensure_ascii", True), sort_keys=options.get("sort_keys", False))

    def loads(value, **_):
        if isinstance(value, Probe):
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
            if any(isinstance(a, Probe) and a._pp_value is _MISSING for a in args):
                return world.get(f"{label}({', '.join(short(a) for a in args)})")
            return function(*(settled(a) for a in args), **kwargs)

        return run

    def passthrough(*args, **kwargs):
        if len(args) == 1 and callable(args[0]) and not kwargs and not isinstance(args[0], Probe):
            return functools.lru_cache(maxsize=None)(args[0])
        return lambda fn: functools.lru_cache(maxsize=None)(fn)

    re_names = "match search fullmatch findall sub split compile escape".split()
    flags = {n: getattr(re, n) for n in "IGNORECASE I MULTILINE M DOTALL S VERBOSE X".split()}
    return {
        **static_facades(),
        "json": Namespace("json", dumps=dumps, loads=loads, JSONDecodeError=json.JSONDecodeError),
        "re": Namespace("re", **{n: pure(getattr(re, n), f"re.{n}") for n in re_names}, **flags),
        "time": Namespace("time", time=lambda: _tfloat(world.clock, SAY["now"], world), monotonic=lambda: _tfloat(world.clock, SAY["now"], world),
                          perf_counter=lambda: _tfloat(world.clock, SAY["now"], world), sleep=runtime.sleep,
                          strftime=lambda *a: "2026-01-15 09:00:00"),
        "asyncio": Namespace("asyncio", sleep=asleep, gather=gather, wait_for=wait_for, create_task=create_task, ensure_future=create_task,
                             TimeoutError=TimeoutError, CancelledError=make_class("asyncio.CancelledError"), Lock=lambda: Probe("lock", world),
                             Semaphore=lambda n=1: Probe("semaphore", world), Queue=lambda *a: Probe("queue", world),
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
        EXCEPTION_CLASSES[leaf] = type(leaf, (Exception,), {"response": None, "status_code": 500})
    return EXCEPTION_CLASSES[leaf]


def make_exception(name, world):
    kind = world.classes.get(name) or make_class(name)
    if kind is json.JSONDecodeError:
        return kind("无效JSON", "x", 0)
    if issubclass(kind, (UnicodeError,)):
        return ValueError("编码错误")
    try:
        error = kind(SAY["fail"])
    except Exception:
        error = Exception.__new__(kind)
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
                 len=runtime.len_, print=runtime.print_, NotImplemented=NotImplemented, Ellipsis=Ellipsis, BaseException=Exception,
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
    return not any(word in name.lower() for word in SERVICES)


class Instrument(ast.NodeTransformer):
    def __init__(self):
        self.awaited = set()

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
        self._collect(tree.body)

    def _collect(self, body):
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.imports.append(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._strip(node)
                self.units.append((node.name, self._compile(node), True))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if len(targets) == 1 and isinstance(targets[0], ast.Name) and node.value is not None:
                    plain_node = ast.copy_location(ast.Assign(targets=targets, value=node.value), node)
                    self.units.append((targets[0].id, self._compile(plain_node), False))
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

    def _compile(self, node):
        tree = ast.Module(body=[Instrument().visit(node)], type_ignores=[])
        return compile(ast.fix_missing_locations(tree), "<学生代码>", "exec", dont_inherit=True, flags=__import__("__future__").annotations.compiler_flag)

    def namespace(self, world):
        runtime = _Runtime(world)
        shims = facades(world, runtime) if self.imports else {}
        world.classes = {}
        ns = {
            "__builtins__": safe_builtins(world, runtime), "__name__": "module", "__file__": "main.py",
            "_pp_tick": runtime.tick, "_pp_is": runtime.is_, "_pp_in": runtime.in_, "_pp_item": runtime.item,
            "_pp_get": runtime.get, "_pp_dig": runtime.dig, "_pp_num": runtime.number, "_pp_atoms": runtime.atoms, "_pp_join": runtime.join, "_pp_name": _name_of,
            "_pp_await": runtime.await_, "_pp_unpack": runtime.unpack, "_pp_map": runtime.mapping,
        }
        world.quiet = True
        for node in self.imports:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    module = alias.name if alias.asname else alias.name.split(".")[0]
                    ns[bound] = shims.get(module) or Probe(bound, world)
            else:
                for alias in node.names:
                    bound = alias.asname or alias.name
                    shim = shims.get(node.module or "")
                    if shim is not None and hasattr(shim, alias.name):
                        ns[bound] = getattr(shim, alias.name)
                    else:
                        ns[bound] = Probe(bound, world)
        for name in self.exceptions:
            root, _, rest = name.partition(".")
            if not rest:
                if root not in vars(__import__("builtins")) and not any(n == root and is_def for n, _, is_def in self.units):
                    ns[root] = make_class(root)
            else:
                target = ns.get(root)
                if isinstance(target, Probe):
                    world.cache[f"{target._pp_path}.{rest}"] = make_class(name)
        env = _Fallback(ns, world)
        for name, code, is_def in self.units:
            try:
                exec(code, env)
            except (Stop, Hang):
                raise
            except Exception:
                env[name] = Probe(name, world)
            value = env.get(name)
            if isinstance(value, Probe) and not is_def:
                env[name] = Probe(name, world)
            elif not is_def and type(value) is dict and not value:
                env[name] = TDict({}, name, world)
            if isinstance(value, type) and issubclass(value, BaseException):
                world.classes[name] = value
        world.quiet = False
        world.events.clear()
        world.calls.clear()
        world.ticks = 0
        return env


class _Fallback(dict):
    """找不到的全局名按外部依赖处理。"""

    def __init__(self, items, world):
        dict.__init__(self, items)
        self._pp_world = world

    def __missing__(self, name):
        builtin = self["__builtins__"]
        if name in builtin:
            return builtin[name]
        if name.startswith("_pp_"):
            raise NameError(name)
        value = Probe(name, self._pp_world)
        self[name] = value
        return value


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
        return f"‹{_plain(value._pp_path)}›"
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
    if value is None or isinstance(value, (bool, str, int, float)):
        return _raw(value)
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in dict.items(value)}
    if isinstance(value, (list, tuple, set)):
        return [plain(v, depth + 1) for v in value]
    return short(value)


def _collect_async(gen):
    async def pull():
        out = []
        async for item in gen:
            out.append(item)
            if len(out) >= 60:
                break
        return out

    return drive(pull())


def observe(call, world):
    """执行一次调用，记录返回、异常、对外动作。"""
    start = len(world.events)
    try:
        value = call()
        if isinstance(value, types.CoroutineType):
            value = drive(value)
        kind = "return"
        if isinstance(value, types.AsyncGeneratorType):
            kind, value = "yield", _collect_async(value)
        elif isinstance(value, types.GeneratorType):
            items = []
            for item in value:
                items.append(item)
                if len(items) >= 60:
                    break
            kind, value = "yield", items
        out = {"o": kind, "v": clip(short(value), VALUE_LIMIT)}
    except Stop:
        out = {"o": "loop", "v": ""}
    except Hang as error:
        out = {"o": "hang", "v": str(error)}
    except RecursionError:
        out = {"o": "loop", "v": "递归没有尽头"}
    except Exception as error:
        message = ""
        if error.args and not isinstance(error, (TypeError, AttributeError, NameError)):
            message = short(error.args[0])
        out = {"o": "raise", "v": type(error).__name__, "m": message[:TEXT_LIMIT]}
        if isinstance(error, (TypeError, AttributeError, NameError)) and "Probe" in str(error):
            out["unsupported"] = str(error)[:TEXT_LIMIT]
    out["e"] = [list(e) for e in world.events[start:]]
    return out


def execute(program, knobs, hints, handled, *, memo=False, limit=STEP_LIMIT):
    """在一个场景下运行。repeat=2表示用同样的参数再调用一次。"""
    world = World({k: v for k, v in knobs.items() if k != "@repeat"}, hints, handled, limit)
    result = {}
    try:
        env = program.namespace(world)
        call, params = bind(program, env, world)
    except (Stop, Hang, Unsupported) as error:
        return {"o": "unsupported", "v": list(error.args) if isinstance(error, Unsupported) else ["no_scenario"], "e": []}, world
    before = {k: short(v) for k, v in params.items() if isinstance(v, (list, dict, set))}
    result = observe(call, world)
    if result["o"] not in {"loop", "hang"}:
        changed = {k: short(params[k]) for k, v in before.items() if short(params[k]) != v}
        if changed:
            result["changed"] = changed
    if knobs.get("@repeat") == 2 and result["o"] not in {"loop", "hang"}:
        result["again"] = {"o": result["o"], "v": result["v"], "e": []} if memo else observe(call, world)
    return result, world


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
        self_obj = object.__new__(cls) if not issubclass(cls, dict) else cls.__new__(cls)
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
        world.events.clear()
        world.calls.clear()
        for key, value in list(vars(self_obj).items()):
            path = f"self.{key}"
            found, spec = world.lookup(path)
            if found:
                vars(self_obj)[key] = world.get(path)
            elif type(value) in (int, float, str):
                vars(self_obj)[key] = track(value, path, world)
            elif type(value) is dict and not value:
                vars(self_obj)[key] = TDict({}, path, world)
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
    seen, queue, found, shapes = set(), [({}, 0)], [], {}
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
                if spec == bare or (path.startswith("!") and any(k.startswith("!") for k in knobs)):
                    continue
                if "absent" in spec and "[" not in path and "." not in path:
                    continue
                queue.append(({**knobs, path: spec}, depth + 1))
        if depth == 0:
            queue.append(({**knobs, "@repeat": 2}, 1))
    return found, ""


def trace_lines(program, knobs, hints, handled):
    """记录走过的源码行，给讲解用。"""
    lines = []

    def tracer(frame, event, arg):
        if frame.f_code.co_filename != "<学生代码>":
            return None
        if event == "line" and len(lines) < 200 and frame.f_lineno != frame.f_code.co_firstlineno:
            lines.append(frame.f_lineno)
        return tracer

    sys.settrace(tracer)
    try:
        result, _ = execute(program, knobs, hints, handled)
    finally:
        sys.settrace(None)
    return lines, result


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
    if task.get("trace") is not None:
        lines, result = trace_lines(original, task["trace"], hints, handled)
        return {"ok": True, "trace": {"lines": lines, "result": result}, "skipped": original.skipped}
    variants = []
    for row in task.get("variants", [])[:90]:
        try:
            variants.append((row["id"], Program(row["source"], task["entry"]), row.get("memo", False)))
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

    kept, groups, unsupported = [], {}, 0
    scenarios.sort(key=lambda s: cost(s["knobs"], hints))
    keep_all = task.get("scenarios") is not None or task.get("keep_all", False)
    for item in scenarios:
        if time.perf_counter() - begin > task.get("seconds", 7.0):
            out["truncated"] = True
            break
        result, world = execute(original, item["knobs"], hints, handled)
        if result["o"] == "unsupported" or "unsupported" in result:
            unsupported += 1
            if not keep_all:
                continue
        base = intern(result)
        cells = {}
        for vid, program, memo in variants:
            other, _ = execute(program, item["knobs"], hints, handled, memo=memo, limit=patience(world.ticks))
            if other["o"] == "unsupported" or "unsupported" in other:
                continue
            cell = intern(other)
            if cell != base:
                cells[vid] = cell
        # 分组只看哪些版本彼此不同，同一种分法保留最简单的几个场景。
        shape = json.dumps([sorted(k for k, c in cells.items() if c == value) for value in sorted(set(cells.values()))])
        if not keep_all:
            if not cells or groups.get(shape, 0) >= 3:
                continue
            groups[shape] = groups.get(shape, 0) + 1
        kept.append({
            "knobs": item["knobs"], "assumed": {k: v for k, v in world.used.items() if k not in item["knobs"]},
            "asked": sorted(world.wants), "idle": [k for k in item["knobs"] if k != "@repeat" and k not in world.used],
            "cost": cost(item["knobs"], hints), "base": base, "cells": cells,
        })
    out.update(scenarios=kept, outcomes=pool, explored=len(scenarios), unsupported=unsupported,
               variants=[v[0] for v in variants], skipped=original.skipped, ms=round((time.perf_counter() - begin) * 1000))
    return out


if __name__ == "__main__":
    answer = main()
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace"))
