"""在单独的受限进程里运行的行为探查器，只依赖标准库。

输入是一段Python源码和若干改动版本。未知的外部依赖（数据库、HTTP客户端、配置）换成会记录动作的替身，
程序走到需要具体值的地方时，再决定这个值，并记下还值得试的其他取值。这样不必准备真实环境，也能看到
“什么条件下，返回什么、抛出什么、先后对外做了什么”。

所有版本在同一组场景下由CPython真实执行。本文件不判断对错，只回报观察到的行为。
"""

import ast
import base64
import builtins
import contextlib
import copy
import dis
import functools
import hashlib
import itertools
import json
import posixpath
import re
import sys
import types
import zlib
from collections import Counter, OrderedDict, deque

STEP_LIMIT = 2500
LINE_LIMIT = 12000
MAX_SCENARIOS = 260
PARTS = frozenset("year month day hour minute second".split())
DATED = frozenset("weekday isoweekday isocalendar isoformat strftime total_seconds toordinal timetuple".split())  # 日期自己的方法，只是算一下，不会失败也不会卡住
FIGURES = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|(?<![\w.])(\d+\.\d+(?:e[+-]?\d+)?|\d+e[+-]?\d+)(?![\w.])")  # 引号里的文字，或者带小数点的数
FOREVER = 10 * 366 * 86400.0
ROOM = 3_000_000  # 交回的记录最多多少字节，收的一方超过400万就不要了
TEXT_LIMIT = 160
DETAIL_LIMIT = 260
VALUE_LIMIT = 420
EVENT_LIMIT = 120  # 一次调用最多记多少步。记满了还没完的会注明，停不下来的只留前40步

BANNED_ATTRS = frozenset(
    "gi_frame gi_code gi_yieldfrom cr_frame cr_code cr_await cr_origin ag_frame ag_code ag_await f_back f_globals f_locals "
    "f_builtins f_code tb_frame tb_next tb_lasti func_globals func_code mro".split()
)
ALLOWED_DUNDER = frozenset({"__init__", "__name__", "__dict__"})
QUIET = frozenset({"logger", "logging", "log", "_logger", "_log", "LOGGER", "LOG", "tracer", "metrics", "console"})
CLOCKS = frozenset({"time.time", "time.monotonic", "time.perf_counter"})
LOOP_CLOCK = re.compile(r"(?:^|\.)(?:get_running_loop|get_event_loop)\(\)(?:#\d+)?\.time$")
TICKS = frozenset("now time monotonic perf_counter timestamp clock utcnow now_fn time_fn get_time current_time get_now timer".split())
TIMES = frozenset({"now", "ts", "timestamp", "current_time", "now_ts"})  # 当前时间作为参数传进来时常用的名字
DECODED = re.compile(r"(?:^json\.loads\(.*\)|\.json\(\))(?:\[[^\[\]]*\])*$")  # 按JSON解析出来的东西，或者里面的一项
STR_METHODS = frozenset(
    "strip lstrip rstrip lower upper title split rsplit splitlines startswith endswith replace encode isdigit isalpha "
    "isalnum isspace format partition rpartition removeprefix removesuffix zfill casefold find".split()
)
TEXT_ONLY = frozenset(  # 别的东西几乎不会有这些方法。encode、split、format、replace外部对象也常用，不在内
    "strip lstrip rstrip startswith endswith splitlines isdigit isalpha isalnum isspace casefold partition rpartition removeprefix removesuffix zfill".split()
)
LIST_METHODS = frozenset("append extend insert sort reverse popleft appendleft".split())
BOX_METHODS = frozenset("pop remove clear index count copy add discard".split())
SERVICES = ("client", "session", "http", "request", "redis", "cache", "db", "conn", "api", "store", "queue", "repo", "pool", "counter", "tokenizer", "encoder", "bus", "broker",
            "ledger", "mailer", "primary", "secondary", "backup", "fallback", "remote", "upstream", "replica", "provider", "gateway")
LOOKUPS = ("get", "find", "fetch", "query", "load", "lookup", "select", "search", "read", "scalar", "first", "one", "peek", "next", "pop", "receive")
FACTS = re.compile(r"^(id|key|name|url|uri|path|host|port|type|time|at|code|status|size|count|limit|ttl|text|token|config|option|param|arg|setting|data|info|dict|map|list|item|row|record|result|hit|stat|state|body|payload|header|message|error|prefix|version|field|value)s?$")
FLAG = re.compile(r"^(is|has|can|should|may|must|allow|enable|need|use|dry|skip)(_|$)|.(ed|able|ible|_only)$|^(ok|success|done|valid|ready|active|empty|public|private|dangerous|admin|force|verbose|strict|partial)$")


def is_service(name):
    """名字像外部服务：client、user_repo、httpclient。report和feedback不算，request_id、session_data这样最后一截说的是一项资料的也不算。"""
    parts = name.lower().strip("_").split("_")
    return any(part.endswith(SERVICES) for part in parts) and not (len(parts) > 1 and FACTS.search(parts[-1]))


class Stop(BaseException):
    """执行步数用完。不继承Exception，避免被业务代码的except吞掉。"""


class Hang(BaseException):
    """外部调用一直没有响应，而调用方又没有设置超时。"""


class Unsupported(Exception):
    """参数依次为原因键、行号、名称。"""


LEAVES = (SystemExit, KeyboardInterrupt)  # 不属于Exception，except Exception接不住，except:和except BaseException接得住
NO_RETURN = re.compile(r"(?:argparse\.)?ArgumentParser\([^()]*\)\.(?:error|exit)|os\._exit")


ABORTS = {"flask": "", "quart": "", "werkzeug": "", "flask_restful": "", "flask_restx": "", "flask_smorest": "", "bottle": "HTTPError"}
REFUSALS = {400: "BadRequest", 401: "Unauthorized", 403: "Forbidden", 404: "NotFound", 405: "MethodNotAllowed", 406: "NotAcceptable", 408: "RequestTimeout", 409: "Conflict", 410: "Gone",
            413: "RequestEntityTooLarge", 415: "UnsupportedMediaType", 418: "ImATeapot", 422: "UnprocessableEntity", 423: "Locked", 429: "TooManyRequests", 500: "InternalServerError",
            502: "BadGateway", 503: "ServiceUnavailable", 504: "GatewayTimeout"}  # werkzeug给各个状态码的异常


def giving_up(world, path, args, kwargs):
    """Flask的abort(404)不会回来，它抛出对应的异常。"""
    home = getattr(world, "program", world).homes.get(_root(path))
    if path.rpartition(".")[2] != "abort" or home not in ABORTS:
        return
    world.event("call", path, ", ".join([*(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())]))
    base, code = make_class("HTTPException"), _raw(args[0]) if args else None
    name = ABORTS[home] or (REFUSALS.get(code) if type(code) is int else None) or "HTTPException"
    if name not in EXCEPTION_CLASSES and name != "HTTPException" and not ABORTS[home]:
        EXCEPTION_CLASSES[name] = type(name, (base,), {})
    kind = make_class(name)
    world.vague |= not ABORTS[home] and (type(code) is not int or not issubclass(kind, base))
    raise kind(*args[1:])


def leaving(world, name):
    """sys.exit、parser.error这类调用不会回来：记下这一次，然后抛出SystemExit，后面的代码不再执行。"""
    def leave(*args, **kwargs):
        shown = [*args, *kwargs.values()]
        world.event("call", name, ", ".join(short(a) for a in shown))
        raise SystemExit(*(str(a) if isinstance(a, (Probe, Fake)) else a for a in shown[-1:]))

    return leave


WORDS = {"zh": {"other": "other", "now": "现在时间", "fail": "报错信息", "task": "任务", "raised": "抛出", "waiting": "一直没等到", "long": "（共{n}个字）", "cut": "（中间省略）"},
         "en": {"other": "other", "now": "now", "fail": "error message", "task": "task", "raised": "raised ", "waiting": "still waiting", "long": " ({n} characters)", "cut": " (shortened)"}}
SAY = dict(WORDS["zh"])


MODE = {"values": False, "live": False, "typed": frozenset(), "bytes": frozenset(), "spare": 400}  # spare：换个样子重跑，整个过程里最多这么多次


MEMBER = re.compile(r"(?:\w+\.)*[A-Z]\w*\.[A-Z][A-Z0-9_]*")


OF_NAMES = {"splitext", "basename", "dirname", "join"}


def _split_name(path, homes, args, kwargs):
    """os.path里只看文字、不碰磁盘的几个。文字知道就照着拆、照着拼，不能随口说“walk1”的扩展名是“.py”。Windows和Linux拆得不一样的不管。"""
    leaf = path.rpartition(".")[2]
    if leaf not in OF_NAMES or homes.get(_root(path)) != "os" or "path" not in path or kwargs or not args:
        return None
    if any(type(a) not in (str, TStr) or set(str(a)) & set("‹\\:") for a in args) or leaf != "join" and len(args) != 1:
        return None
    text = args[-1]
    if leaf == "join":
        whole = posixpath.join(*map(str, args))
        head = whole.removesuffix(str(text))
        return text._pp_part(whole, lambda new: new.removeprefix(head)) if isinstance(text, TStr) else whole
    whole, cut = str(text), str(text).rfind("/") + 1
    dot = whole.rfind(".") if whole[cut:].strip(".") and "." in whole[cut:].lstrip(".") else len(whole)
    if leaf == "splitext":
        halves = (whole[:dot], lambda new: new + whole[dot:]), (whole[dot:], lambda new: whole[:dot] + new)
    elif leaf == "basename":
        halves = ((whole[cut:], lambda new: whole[:cut] + new),)
    else:
        halves = ((whole[:cut].rstrip("/") or whole[:cut], lambda new: new.rstrip("/") + "/" + whole[cut:]),)
    parts = tuple(text._pp_part(half, put) if isinstance(text, TStr) else half for half, put in halves)
    return parts if leaf == "splitext" else parts[0]


def _known(value):
    """里里外外都是已经知道的内容，没有替身，也没有说不清的文字。"""
    if isinstance(value, (list, tuple, set, frozenset)):
        return all(_known(x) for x in value)
    if isinstance(value, dict):
        return all(_known(x) for pair in value.items() for x in pair)
    return value is None or isinstance(value, (str, bytes, int, float)) and "‹" not in str(value)


def _plainer(value):
    """去掉记录，还原成普通的值，交给标准库去算。"""
    if isinstance(value, dict):
        return {_plainer(k): _plainer(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plainer(x) for x in value] if isinstance(value, list) else tuple(_plainer(x) for x in value)
    return str(value) if isinstance(value, str) else _raw(value)


def _worked_out(path, homes, exact, args, kwargs):
    """这次调用不用替身，照着内容就算得出来。算不出来给None。"""
    real = exact.get(path)
    if real is None and path.rpartition(".")[2] not in OF_NAMES:
        return None
    if real.__name__ not in {"urlencode", "urlunparse"} if real else homes.get(_root(path)) == "os" and "path" in path:  # 这两个收的是一组东西，其余的只收文字
        args = tuple(a._pp_text() if isinstance(a, Probe) and a._pp_value is _MISSING else a for a in args)
    if real is None or not _known([args, kwargs]):
        return _split_name(path, homes, args, kwargs) if real is None else None
    first = args[0] if args else None
    if isinstance(first, TStr) and "url" in real.__name__ and real.__name__.endswith(("parse", "split")):
        first._pp_want("https://example.com/a?b=1", "ftp://x")
    out = real(*_plainer(args), **_plainer(kwargs))
    return first._pp_part(out) if isinstance(first, TStr) and isinstance(out, str) else out


LOCAL = frozenset("random statistics locale platform textwrap operator inspect string types concurrent unicodedata html shlex fnmatch io argparse zlib binascii hmac secrets pprint colorsys".split())  # 标准库里只在本机算一算的，不会超时，也不会没有响应


# 标准库里要等网络、文件、别的进程或线程的。其余的（decimal、traceback、time.gmtime）只在本机算一算，“decimal.Decimal抛出TimeoutError”这样的情形造不出来
WAITING = frozenset("socket ssl select selectors socketserver http urllib ftplib smtplib poplib imaplib nntplib telnetlib xmlrpc asyncio subprocess multiprocessing signal threading queue os shutil "
                    "pathlib tempfile glob sqlite3 dbm shelve webbrowser getpass fileinput mmap zipfile tarfile importlib runpy logging ctypes winreg venv msvcrt curses pickle csv configparser tkinter "
                    "sched sys builtins time datetime uuid json".split())
CLOCKWORK = re.compile(r"(?:^|\.)(?:gmtime|localtime|mktime|strptime|strftime|asctime|ctime)$")
OS_GIVES = re.compile(r"(?:^|\.)(?:(?P<maybe>getenv|environ\.get)|path\.(?P<yes>exists|lexists|isfile|isdir|islink|isabs|ismount)|getcwd)\(\)$")
ENV_ITEM = re.compile(r"(?:^|\.)environ\[[^\]]+\]$")
OS_SOLID = re.compile(r"(?:^|\.)path\.(?:join|basename|dirname|abspath|normpath|realpath|relpath|expanduser|expandvars)\(\)(?:#\d+)?$")


# 标准库里会给回None的那些。别的直接调用的函数一定有东西给回来，“zlib.compress查不到，返回None”这样的情形造不出来
MAY_BE_NONE = frozenset("get getenv which find_spec spec_from_file_location spec_from_loader getmodule getdoc getsourcefile getcomments get_docstring find_library currentframe gettrace getprofile "
                        "match search fullmatch load loads literal_eval find_loader get_loader get_data guess_extension what poll recv reduce run call run_until_complete wait_for heappop".split())
SOLID = re.compile(r"^(?:[\w.]+\(\)|(?:io\.)?(?:StringIO|BytesIO)\((?:…)?\)(?:#\d+)?\.(?:getvalue|read|readline|readlines)\(\)|open\(\)(?:#\d+)?\.(?:read|readline|readlines)\(\)"
                   r"|(?:argparse\.)?ArgumentParser\((?:…)?\)(?:#\d+)?\.(?:parse_args|parse_known_args|add_subparsers|add_argument_group)\(\))(?:#\d+)?$")


# 只在本地造出一个定位器，还没有去碰页面：Playwright的locator、get_by_*、nth、filter。找不到要到click、inner_text那一步才知道
LAZY = re.compile(r"(?:^|\.)(?:(?:frame_)?locator|get_by_[a-z_]+|nth)$|(?:\blocator|\bget_by_[a-z_]+|\bnth)\(\).*\.(?:filter|first|last|and_|or_)$")
# 从随机数生成器里取一个数，只是算一算
DRAWS = re.compile(r"(?:^|\.)(?:randint|randrange|uniform|gauss|normalvariate|triangular|expovariate|betavariate|getrandbits|choices)$|(?:^|[._])(?:rng|rand|random|rnd)\.(?:choice|random|sample|shuffle)$")
MADE_FROM = re.compile(r"(?:^|\.)[A-Z]\w*[a-z]\w*(?:\.from_\w+)?\(\)$")  # 造一个对象，或者类名.from_xxx()，不成就报错
HEADER = re.compile(r"\.headers\[[^\[\]]+\]$")  # 请求头里的值只会是文字，没有就是没有这一项
SEVERAL = re.compile(r"(?:^|\.)_?(?:get|list|fetch|load|read|find|query|search|select)_(?:\w+_)?\w*[^\Wsui_]e?s\(\)$")  # 取一串东西，一个也没有时是空列表


def _bare(path):
    return _plain(path).removesuffix("()")


def _never_none(path, homes):
    if LAZY.search(_bare(path)) or DRAWS.search(_bare(path)) or MADE_FROM.search(_plain(path)) or HEADER.search(path):
        return True
    home = homes.get(_root(path), "open" if _root(path) == "open" else "").partition(".")[0]
    return (home in sys.stdlib_module_names and home != "asyncio" or home == "open") and bool(SOLID.match(path)) and (home == "subprocess" or _leaf(_plain(path)[:-2]) not in MAY_BE_NONE)


def _looks_up(path):
    """名字说的是去找一样东西，找不到时会给回None。create、render、redirect这类一定有东西给回来。"""
    return bool(_words(_leaf(_bare(path))) & {*LOOKUPS, "match", "fullmatch", "fetchone", "retrieve", "which", "recv"})


def _always_answers(path, world):
    """发出请求的库，要么给回一个响应，要么抛出错误，不会给回None。响应里的内容可以是None。"""
    return _plain(path).endswith("()") and world.homes_of(path) in {"requests", "httpx", "aiohttp", "urllib3", "openai", "anthropic"} and _leaf(path) not in {"json", "raise_for_status", "close"} and ".headers" not in path


# 设了超时又一直等不到，抛出的是哪一种错，各个库不一样。后面几个是它的上级，写了其中一个就接得住
LATE = {"requests": ("ReadTimeout", "Timeout", "RequestException", OSError), "httpx": ("ReadTimeout", "TimeoutException", "TransportError", "RequestError", "HTTPError"),
        "openai": ("APITimeoutError", "APIConnectionError", "APIError", "OpenAIError"), "anthropic": ("APITimeoutError", "APIConnectionError", "APIError", "AnthropicError"),
        "subprocess": ("TimeoutExpired", "SubprocessError"), **dict.fromkeys(("asyncio", "aiohttp", "concurrent", "socket", "urllib", "http", "smtplib", "ssl"), ())}


# 不写timeout也有期限的几个库：httpx 5秒，aiohttp总共300秒，openai和anthropic的客户端10分钟。requests不写就一直等
IMPATIENT = {"httpx": 5, "aiohttp": 300, "openai": 600, "anthropic": 600}


def origins(tree, homes):
    """哪些变量是用哪个库造出来的、造的时候超时写的是什么：self.client = OpenAI(timeout=20)，或者标注着client: httpx.AsyncClient。"""
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            lib = next((homes.get(x.id) for x in ast.walk(node.annotation) if isinstance(x, ast.Name) and homes.get(x.id) in IMPATIENT), None)
            if lib:
                found.setdefault(node.arg, (lib, ...))
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and (isinstance(target := node.targets[0] if isinstance(node, ast.Assign) else node.target, ast.Attribute) or node in tree.body):
            value = node.value
            made = next((c for c in ast.walk(value) if isinstance(c, ast.Call) and _tail(c.func)[:1].isupper() and homes.get(_root(_spelt(c.func))) in IMPATIENT), None)
            if made is not None and (name := _spelt(target)):
                told = next((k.value for k in made.keywords if k.arg == "timeout"), None)
                found[name] = homes[_root(_spelt(made.func))], ... if told is None else told.value if isinstance(told, ast.Constant) else ""
    for name in [n for n, (_, told) in found.items() if told is ...]:  # self.client = client，跟着传进来的那个走
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and _spelt(node.value) == name and (into := _spelt(node.targets[0])):
                found.setdefault(into, found[name])
    return found


def guards(tree):
    """每一行外面套着的try接住哪几种错。"""
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and node.handlers and node.body:
            kinds = {_dotted(p) or "Exception" for h in node.handlers for p in (h.type.elts if isinstance(h.type, ast.Tuple) else [h.type])}
            for line in range(node.body[0].lineno, node.body[-1].end_lineno + 1):
                found.setdefault(line, set()).update(kinds)
    return found


def _library(path, homes, origins):
    """这个对象来自哪个库。"""
    return homes.get(_root(path)) or next((lib for name, (lib, _) in origins.items() if path == name or path.startswith(name + ".")), None)


def _patience(path, world, kwargs):
    """这个调用一直没有回音时会怎样：True是等到期限抛出超时，False是一直等，None是说不准。"""
    def limit(told):
        """写出来的期限。期限可以是一个对象，ClientTimeout(total=None)就是不设。"""
        if isinstance(told, (Probe, Fake)):
            inner = world.limits.get(told._pp_path)
            return None if not inner else False if all(v is None for v in inner.values()) else None if None in inner.values() else True
        return told is not None and (told != 0 or world.homes_of(path) != "aiohttp")

    if "timeout" in kwargs:
        return limit(kwargs["timeout"]) if isinstance(kwargs["timeout"], (Probe, Fake)) and kwargs["timeout"]._pp_path in world.limits else kwargs["timeout"] is not None
    source = next((s for name, s in sorted(world.origins.items(), reverse=True) if path == name or path.startswith(name + ".")), None)
    if source is not None:
        return None if source[1] == "" else source[1] is not None
    given = next((made for up in sorted(world.limits, key=len, reverse=True) if path.startswith(up + ".") and (made := {k: v for k, v in world.limits[up].items() if "timeout" in k})), None)
    if given is None:
        return world.homes_of(path) in IMPATIENT
    return limit(given["timeout"]) if "timeout" in given else None


def _too_late(path, world, kwargs):
    """这一次等到超时抛出的错。说不准是哪一种、又会影响结果的，返回None。"""
    homes, caught, renamed = getattr(world, "program", world).late
    names = {n.rpartition(".")[2] for n in caught}
    home, kin = world.homes_of(path), {h for n in caught if LATE.get(h := homes.get(_root(n)))}
    if home is None and len(kin) == 1:
        home = min(kin)  # 对象是传进来的，看代码准备接哪一家的错
        if any("timeout" in n.lower() and n not in LATE[home] for n in names):
            return None  # 别家的超时也准备接
    if home == "urllib" and "URLError" in names or names & renamed:
        return None  # 连不上和连上了等不到，urllib给的是两种错；导入时改了名字的认不出是哪一种
    if home in LATE:
        if not LATE[home]:
            return make_exception("TimeoutError", world)
        kinds = [k if isinstance(k, type) else make_class(k) for k in LATE[home]]
        error = type(kinds[0].__name__, tuple(kinds), {})(murky(f"‹{SAY['fail']}›"))
        error._pp_world = world
        if home == "subprocess":
            error.timeout = kwargs["timeout"]
    elif home is None or home not in sys.stdlib_module_names:
        if name := next((n for n in caught if "timeout" in n.lower()), None):
            return make_exception(name, world)
        if names - {"Exception", "BaseException"}:
            return None
        error = Late(murky(f"‹{SAY['fail']}›"))
    else:
        return None  # queue.get抛出queue.Empty，Event.wait返回False，各有各的说法
    if isinstance(world, Stage):
        world.known[id(error)] = error
    return error


# 名字说的就是要等外面的事
ASKS_OUT = frozenset("request connect reconnect fetch query send sendall sendto recv receive read write download upload post publish subscribe consume execute executemany ping wait join poll acquire crawl scrape "
                     "call invoke run submit charge notify deliver search save load commit retrieve goto navigate click push pull listen accept login refund pay reserve release stream complete completion "
                     "generate embed chat transfer flush sync".split())
IN_MEMORY = frozenset("numpy tensorflow torch jax scipy sklearn PIL yaml toml tomli jinja2 markupsafe bs4 lxml pydantic marshmallow dotenv jwt bcrypt passlib markdown click rich tabulate tqdm flask starlette werkzeug django rest_framework pickle csv configparser importlib".split())  # 常用的库里只在本机算的，或者框架自己拼东西的
FILES = frozenset("os shutil pathlib tempfile glob zipfile tarfile gzip bz2 lzma io".split())
FILE_WORK = frozenset("read_text read_bytes write_text write_bytes mkdir iterdir touch stat unlink rmdir rename read_csv read_excel read_parquet to_csv to_excel to_parquet savefig".split())  # 只看名字就知道动的是文件
BY_DISK = {leaf: kind for kind, leaves in {"FileNotFoundError": "open listdir scandir stat lstat getsize getmtime getctime remove unlink rename replace rmdir rmtree copy copy2 copyfile copytree move read_text read_bytes iterdir ZipFile read_csv read_excel read_parquet",
                                           "PermissionError": "mkdir makedirs touch write_text write_bytes chmod mkstemp mkdtemp NamedTemporaryFile TemporaryDirectory TemporaryFile extract extractall to_csv to_excel to_parquet savefig",
                                           "OSError": "read readline readlines write writelines flush fsync close"}.items() for leaf in leaves.split()}  # 动文件时常见的错；没列的（算路径、造一条记录）不会因为磁盘出错
ELSEWHERE = (TimeoutError, ConnectionError, ProcessLookupError, ChildProcessError, BlockingIOError, InterruptedError)  # 网络、别的进程才有的错，动本机的文件、把程序开起来都抛不出
JUST_ASKS = frozenset("is_file is_dir is_symlink is_mount is_absolute is_relative_to as_posix with_suffix with_name joinpath fileno tell seekable readable writable getvalue getbuffer getmembers getnames wait_for_timeout".split())  # 读不了的就当没有，或者只是干等几秒，不报错
HANDY = re.compile(r"get_(?:\w+_)?(?:class|cls|type|logger|parser|settings)$")  # 拿一个类、一份设置，都在本机
DATA = re.compile(r"(?:^|[._])(?:response|resp|request|req|headers|cookies|args|params|form|config|settings|options)(?:\(\))?(?:$|[.\[])")


def _words(name):
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", name)}


def _on_disk(path, home):
    plain = _bare(path)
    return home in FILES or plain == "open" or _leaf(plain) in FILE_WORK or plain.startswith("open()")


def _goes_out(path, world, kwargs):
    """这个调用要不要等外面的东西：网络、数据库、别的进程。看得出来才算，看不出来的不安排超时，也不安排没有响应。"""
    plain, home = _bare(path), world.homes_of(path)
    leaf, owner = _leaf(plain), plain.rpartition(".")[0]
    if home in IN_MEMORY or leaf in JUST_ASKS or owner.endswith("]") and leaf in OF_DICTS:
        return False
    if plain in world.awaited or any("timeout" in k for k in kwargs):
        return True
    if _on_disk(path, home) or home == "subprocess" and leaf == "Popen" or HANDY.search(leaf):
        return False  # 本机的文件不用等谁；只是把进程开起来
    if home in sys.stdlib_module_names or home in LATE or home in IMPATIENT:
        return True
    return bool(_words(leaf) & ASKS_OUT) or bool(owner) and not DATA.search(owner) and any(is_service(_leaf(part)) for part in owner.split("."))


def _can_raise(kind, path, world, kwargs, out):
    """这个调用抛不抛得出这种错。写在接住它的那个try里的，写代码的人认为会；别的要看得出来。"""
    plain, home, name = _bare(path), world.homes_of(path), kind.rpartition(".")[2]
    leaf, real, lib = _leaf(plain), getattr(__import__("builtins"), kind, None), world.homes.get(_root(kind)) if "." in kind or _root(kind) in world.homes else None
    if leaf == "raise_for_status":
        return "HTTP" in name or name in {"RequestException", "RequestError", "ClientResponseError", "ClientError"}
    if home == "pathlib" and leaf == "home":
        return kind == "RuntimeError"
    if leaf in JUST_ASKS:
        return False
    if home == "subprocess":
        timed, checked = kwargs.get("timeout") is not None, bool(kwargs.get("check")) or leaf.startswith("check_")
        return {"TimeoutExpired": timed, "CalledProcessError": checked, "SubprocessError": timed or checked}.get(name, isinstance(real, type) and issubclass(real, OSError) and not issubclass(real, ELSEWHERE) and leaf not in {"communicate", "wait", "poll", "kill", "terminate"})
    if home == "os" and leaf in {"kill", "killpg", "waitpid"}:
        return name in {"ProcessLookupError", "PermissionError", "OSError"}
    if _on_disk(path, home):
        if leaf not in BY_DISK or kind not in world.guards.get(_line_now(), ()) and (kind == "FileNotFoundError" and BY_DISK[leaf] != kind or kind == "FileExistsError" and leaf not in {"mkdir", "makedirs", "open", "copytree", "rename"}):
            return False
        if isinstance(real, type) and issubclass(real, UnicodeError):
            return leaf in {"read_text", "read", "readline", "readlines"}
        return isinstance(real, type) and issubclass(real, OSError) and not issubclass(real, ELSEWHERE) or lib in FILES
    if kind in world.guards.get(_line_now(), ()) or home is None and "." not in path and _root(path) in world.takes:
        return True  # 传进来的函数，会抛什么由调用的人决定
    if lib and lib not in sys.stdlib_module_names:
        return lib == home or home is None and out
    return out


def _troubles(path, world, kwargs):
    """这个调用可能怎么出错：抛出哪几种，会不会只有某一次出错，会不会一直没有响应。"""
    out, guards = _goes_out(path, world, kwargs), world.guards.get(_line_now(), ())
    kinds = [k for k in world.handled if _can_raise(k, path, world, kwargs, out)]
    home, given = world.homes_of(path), "." not in path and _root(path) in world.takes
    if _on_disk(path, home):
        leaf = _leaf(_bare(path))
        if home in FILES and "fileobj" in {**kwargs, **world.limits.get(path.partition(")")[0] + ")", {})} or home == "pathlib" and leaf == "cwd":
            return [], False, False  # 写进内存里，不碰磁盘
        return [{"raise": k} for k in kinds or [BY_DISK[k] for k in (leaf,) if k in BY_DISK]], True, False
    if home == "subprocess" and not kinds and _leaf(path) in {"run", "Popen", "call", "check_call", "check_output"}:
        kinds = ["FileNotFoundError"]  # 要跑的程序没有装
    elif not kinds and not out and home not in sys.stdlib_module_names and home not in IN_MEMORY and _leaf(path) not in JUST_ASKS and not _bare(path).rpartition(".")[0].endswith("]") and {"Exception", "BaseException"} & set(guards):
        kinds = ["ValueError"]  # 写代码的人防着它出错，可看不出会等外面
    return [{"raise": k} for k in kinds], out or given, out


def _steady(path, homes):
    home = homes.get(_root(path))
    if LAZY.search(_bare(path)) or DRAWS.search(_bare(path)):
        return True
    if home == "os" and re.search(r"(?:^|\.)(?:getenv|environ\.get|getcwd|getpid|getppid|getlogin|urandom|uname|cpu_count|walk|path\.\w+)$", path) and not path.endswith(("getsize", "getmtime", "getctime", "getatime", "samefile")):
        return True  # 环境变量在内存里，拼路径只动文字，exists、isfile、walk遇到读不了的就当没有
    if home in {"threading", "queue", "configparser", "csv", "collections", "pathlib"} and _leaf(path)[:1].isupper() and "(" not in path:
        return True  # 造一个线程、一个队列不用等谁
    if home and home not in sys.stdlib_module_names and _leaf(path)[:1].isupper() and "(" not in path:
        return True  # httpx.Client()只是在本地造一个对象，还没有连出去
    if home == "time" and CLOCKWORK.search(path) or home == "urllib" and "parse" in path:
        return True
    if home == "xml" and re.search(r"(?:^|\.)(?:parse|iterparse)\b", path):
        return False  # 从文件里读
    if home in {"gzip", "bz2", "lzma"}:
        return _leaf(path) in {"compress", "decompress"}
    return (home in LOCAL or home in sys.stdlib_module_names and home not in WAITING) and not (home == "concurrent" and re.search(r"\.(?:result|as_completed|wait|exception)\b|^(?:as_completed|wait)\b", path))  # 等别的线程的结果，才会等不到


def _repeats(path, homes):
    """标准库里只看参数就算得出来的函数：同样的参数，每次都是同样的结果。"""
    home = homes.get(_root(path))
    return "." not in path.replace(f"{_root(path)}.", "", 1) and home not in {"random", "secrets", "time", "traceback", "inspect", "io", "argparse", "os", "concurrent"} and home in sys.stdlib_module_names and _steady(path, homes)


class World:
    """一次场景。knobs是指定取值，其余取值在用到时按固定规则补上并登记。"""

    def __init__(self, knobs, hints, handled, limit=STEP_LIMIT):
        self.limit = limit
        self.knobs = dict(knobs)
        self.hints = hints
        self.handled = handled
        self.used = {}
        self.wants, self.weighed = {}, set()
        self.events = []
        self.cache = {}
        self.calls = {}
        self.ticks = 0
        self.clock = self.start = 1000.0
        self.lines = []
        self.quiet = False
        self.me = None
        self.notes = []
        self.born = {}
        self.peak, self.beside = {}, set()
        self.slips, self.joins, self.mishaps, self.limits = {}, {}, [], {}  # limits：带名字传进去的参数，看客户端是怎么造的，超时设了没有

    trace = gap = last = worn = None
    over = looped = zoned = dated = minded = vague = False
    wrong = None
    recurs = False
    shared, lasting = "", {}
    switches = spreads = frozenset()
    homes, exact, modules, jam = {}, {}, frozenset(), ""
    derived = toggles = frozenset()
    raw_out, nullable, kin = False, frozenset(), frozenset()  # raw_out：开子进程时没写text=True；nullable：哪些调用的结果专门比过是不是None；kin：从自己的包里导入的名字
    ranks, widest = {}, 0  # 代码里用几个下标去取：data[i, :, :]是3个。row[5]用到第6列
    origins, guards, takes, awaited = {}, {}, frozenset(), frozenset()  # guards：每一行外面的try接着哪些错；takes：参数的名字；awaited：哪些调用要await
    late = {}, (), frozenset()  # 导入的名字来自哪个库、except后面写着哪些名字、哪些名字是导入时改过的

    def begin(self):
        """模块载入和构造函数里的动作不算在这次调用里。那时候就失败的话，轮不到这个函数被调用。"""
        self.wants = {k: v for k, v in self.wants.items() if not k.startswith("!")}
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
        if _root(path) in self.derived:
            return
        if path[:1] == "!":
            if (called := path[1:].partition("#")[0]) in self.exact:
                return
            if LAZY.search(called) or DRAWS.search(called):
                return
            if _steady(called, self.homes):  # 自己家的那种错照样会有：ET.fromstring抛出ET.ParseError
                home = self.homes.get(_root(called))
                specs = [s for s in specs if (kind := s.get("raise")) and (self.homes.get(_root(kind)) == home and "." in kind + home or home not in LOCAL and kind in {"ValueError", "TypeError", "LookupError", "ArithmeticError"})]
                if not specs:
                    return
        if (code := EXIT_CODE.search(_plain(path))) or self.toggles and self.toggled(_plain(path)):
            specs = [s for s in specs if type(_raw(s.get("v"))) in ((int,) if code else (bool,))]  # 只会是一个号码，或者只有开和关
            if not specs:
                return
        if OS_SOLID.search(path) and self.homes.get(_root(path)) == "os":
            specs = [s for s in specs if type(_raw(s.get("v"))) is str and s["v"] or s.keys() == {"o"}]  # 给回来的一定是一段文字，不会是空的，也不会没有
            if not specs:
                return
        if _root(path) in self.kin and "()" in path:  # 自己包里的函数，代码直接读它结果里的哪几项，那几项就一定有。缺了会怎样是编出来的
            specs = [s for s in specs if "absent" not in s and not ("d" in s and "keys" not in s)]
            if not specs:
                return
        if self.in_environ(path):
            specs = [{"v": _sample_text(path)} if s == {"o": 1} else s for s in specs]
            specs = [s for s in specs if type(_raw(s.get("v", ""))) is str and not s.keys() & {"n", "d"}]
            if not specs:
                return
        if SEVERAL.search(_plain(path)) and _leaf(path) not in self.nullable and {"v": None} in specs:
            specs = [{"n": 0} if s == {"v": None} else s for s in specs]
        if OUTPUT.search(_plain(path)) and self.homes_of(path) == "subprocess":  # 接住了的输出，没有内容也是空的一段，不会是None
            specs = [s for s in specs if s.get("v", 0) is not None]
        if path.endswith(".shape"):
            specs = [s for s in specs if s.get("n") != 0 and s.get("v", 0) is not None]
        if not specs:
            return
        if self.raw_out and OUTPUT.search(_plain(path)) and self.homes_of(path) == "subprocess":
            specs = [s for s in specs if type(_raw(s.get("v"))) is str]
            if not specs:
                return
        if any(s.get("v", 0) is None for s in specs) and (_never_none(path, self.homes) or _always_answers(path, self)):
            specs = [s for s in specs if s.get("v", 0) is not None]
            if not specs:
                return
        if path.endswith("']") and self.hints.get(path) == "str":  # 知道是文字的那一项，“有”就是有一段文字，不会是几项的列表
            specs = [{"v": _sample_text(path)} if s == {"o": 1} else s for s in specs if "n" not in s]
        bucket = self.wants.setdefault(path, [])
        if path in FIXED:
            specs = [{"v": FIXED[path]}]
        if MEMBER.fullmatch(path):  # 不会没有，写成文字时也只有它自己的名字
            specs = [s for s in specs if s.get("v", 0) is not None and (type(_raw(s.get("v"))) is not str or s["v"] == _leaf(path))]
        for spec in specs:
            if len(bucket) < (14 if isinstance(spec.get("v"), str) else 9):
                plain = {k: _raw(v) for k, v in spec.items()}  # 带记录的数留在这里，之后每比一次就又登记一次，没有尽头
                if plain not in bucket:
                    bucket.append(plain)

    def toggled(self, path):
        return re.search(r"\bparse_args\(\)\.\w+$", path) and _leaf(path) in self.toggles

    def homes_of(self, path):
        return _library(path, self.homes, self.origins)

    def in_environ(self, path):
        return bool(ENV_ITEM.search(path)) and self.homes.get(_root(path)) == "os"

    def get(self, path):
        """取一个路径的当前对象。有指定值就给具体值，否则给替身。"""
        if path in self.cache:
            return self.cache[path]
        found, spec = self.lookup(path)
        value = self.build(path, spec) if found is not None else self.hinted(path)
        self.cache[path] = value
        return value

    def hinted(self, path):
        plain = re.sub(r"\[\d+\]", "[*]", _plain(path))  # 列表里的每一项都一样
        kind = None if path in self.modules else self.hints.get(_plain(path), self.hints.get(plain))  # shlex.split是模块里的函数，不是把shlex这段文字切开
        if (walked := re.search(r"\bwalk\(\)(?:#\d+)?\[\d+\]\[(\d+)\](\[\d+\])?$", path)) and self.homes.get(_root(path)) == "os" and (walked[2] or walked[1] == "0"):
            kind = "str"  # os.walk给出的每一项，头一个是目录的路径，后两个是名字的列表
        if re.search(r"\.items\(\)(?:#\d+)?\[\d+\]\[0\]$", path) or re.search(r"(?:^|\.)listdir\(\)(?:#\d+)?\[\d+\]$", path) and self.homes.get(_root(path)) == "os":
            kind = "str"  # 每一对的头一个要能当字典的键；listdir给出的每一项是文件名
        if self.toggles and self.toggled(plain):
            kind = "bool"
        if kind is None and plain.endswith("]"):
            kind = self.hints.get(plain[: plain.rindex("[")] + "[*]")
        if kind in ("int", "float", "number") and self.homes.get(_root(path)) == "os" and (given := OS_GIVES.search(plain)) and given["maybe"]:
            kind = "digits"  # 环境变量里只有文字，要当数用的是一串数字
        if kind in (None, "optional") and self.homes.get(_root(path)) == "os" and (given := OS_GIVES.search(plain)):
            kind = "bool" if given["yes"] else "str"
            if given["maybe"] and "default" not in plain:
                self.want(path, {"v": None}, {"v": _sample_text(path)})
        if self.raw_out and OUTPUT.search(plain) and self.homes_of(path) == "subprocess":
            kind = "str"
            self.want(path, {"v": ""}, {"v": _sample_text(path) + "\n"})
        spec = self.usual(path, kind, plain)
        if isinstance(kind, dict) and "literal" in kind:
            self.want(path, *({"v": v} for v in kind["literal"][:4]))
        elif kind == "optional":
            self.want(path, {"v": None}, spec or {"o": 1})
        elif kind == "bool":
            self.want(path, {"v": True}, {"v": False})
        elif kind == "digits":
            self.want(path, *({"v": v} for v in ("12.5", "-3", "1,200", "", "abc")))
        return self.settle(path, spec) if spec else Probe(path, self, service=kind == "service" or path == "os.path")  # os.path.join不是文字的join

    def usual(self, path, kind, plain):
        """从标注和用法看出是哪一类东西时，平常给什么样的取值。"""
        kind = self.hints.get(plain + "[!]") if kind == "optional" else kind
        if kind == "str" and (like := self.hints.get(f"json.loads({plain})")):
            return {"v": json.dumps(like["like"], ensure_ascii=False)}  # 要按JSON解析的文字，平常就是一段合格的JSON
        if isinstance(kind, dict):
            return {"v": kind["literal"][0]} if "literal" in kind else {"x": kind["error"]} if "error" in kind else None
        if kind == "entries":
            keys = self.hints.get(plain + "[?]")
            return {"d": 1, "size": max(2, len(keys)), "keys": keys} if keys else {"d": 1, "size": 2}
        number = 10 if UPPER.search(path) else 2
        return {"int": {"v": number}, "float": {"v": float(number)}, "bool": {"v": True}, "str": {"v": _sample_text(path)}, "digits": {"v": "12"},
                "list": {"n": 2}, "set": {"n": 2, "as": "set"}, "dict": {"d": 1}}.get(kind)

    def settle(self, path, spec):
        self.used.setdefault(path, spec)
        return self.build(path, spec)

    def build(self, path, spec):
        self.used.setdefault(path, spec)
        if "x" in spec:
            return make_class(spec["x"])  # 参数要的是一种异常
        if "v" in spec:
            return spec["v"].encode() if _raw_text(self, path, spec) else track(_fresh(spec["v"]), path, self)
        if spec.get("as") == "set":
            self.want(path, {"n": 0, "as": "set"}, {"n": 2, "as": "set"})
            return TSet([self.get(f"{path}[{i}]") for i in range(spec["n"])], path, self)
        if "n" in spec:
            self.want(path, {"n": 0}, {"n": 1}, {"n": 2})
            # 探查值时区分相邻重复、隔项重复和互不相等；不替复杂元素编造结构。
            if MODE["values"] and path in self.takes and self.hints.get(path) == "list":
                samples = {"int": (1, 2, 3), "float": (1.0, 2.0, 3.0), "str": ("a", "b", "c"), "equality": (1, 2, 3)}
                kind = self.hints.get(path + "[=]")
                sample = samples.get(kind) if isinstance(kind, str) else None
                if sample:
                    a, b, c = sample
                    self.want(path, {"v": [a, a, b]}, {"v": [a, b, a]}, {"v": [a, b, c]})
            return TList([self.get(f"{path}[{i}]") for i in range(spec["n"])], path, self)
        if "d" in spec:
            return TDict({name: self.get(f"{path}[{short(name)}]") for name in key_names(spec)}, path, self)
        return Probe(path, self, present=True)

    def event(self, kind, path, detail=""):
        if self.quiet or _root(path) in QUIET:
            return
        if len(self.events) < 40:
            self.events.append([kind, path, clip(detail, DETAIL_LIMIT)])


def key_names(spec):
    """情形里只说了有几项的字典，键叫什么：代码写明会读的排前面，其余随手编。"""
    size = spec.get("size", 0)
    return [*spec.get("keys", ()), *(f"key{i + 1}" for i in range(size))][:size]


@functools.lru_cache(maxsize=1 << 16)
def _plain(path):
    """去掉第几次调用（#2）和第几步（§1）的记号。"""
    return re.sub(r"[#§]\d+", "", path) if "#" in path or "§" in path else path


def _deep(path, recurs):
    """顺着同一个字段又往下走了一层：tree['children'][0]['children']、root.left.left。树和链表总有尽头，再往下就当没有了。"""
    legs = re.findall(r"\.\w+|\['[^']*'\]", _plain(path))
    return bool(legs) and _plain(path).rstrip("()").endswith(legs[-1]) and legs.count(legs[-1]) >= (2 if recurs else 3)


@functools.lru_cache(maxsize=1 << 16)
def _root(path):
    for i, ch in enumerate(path):
        if ch in ".([§":
            return path[:i]
    return path


@functools.lru_cache(maxsize=1 << 16)
def _leaf(path):
    tail = _plain(path)
    while tail.endswith("()"):
        tail = tail[:-2]
    return tail.rsplit(".", 1)[-1]


def _index_of(path):
    digits = "".join(ch for ch in path if ch.isdigit())
    return int(digits[-3:]) if digits else 0


PLACE = re.compile(r"(?i)(?:^|[._])(?:\w*(?:path|dir|directory|folder|home|cwd)|joinpath_[a-p]+|root|dest|destination|parent)(?:\(\))?$|\bPath\(")  # 名字说明它是文件夹或路径


def joined(world, path, other):
    """用斜杠接路径：root / "a.txt"就是root.joinpath("a.txt")，接出来还是同一个地方的东西，不算一次对外动作。不是接路径就返回空。"""
    if PLACE.search(_plain(path)) and isinstance(other, (int, float)):
        raise TypeError("unsupported operand type(s) for /: 'Path' and 'int'")
    if not isinstance(other, str) and not (isinstance(other, (Probe, Fake)) and PLACE.search(_plain(path)) and vars(other).get("_pp_value", _MISSING) is _MISSING):
        return None
    name = str(other) if isinstance(other, (Probe, Fake)) else repr(str(other))
    return world.get(world.joins.setdefault((path, str(name)), f"{path}.joinpath_{_mark(name)}()"))


def _mark(name):
    """接上的那一段变成一个记号，拼在路径里。按先后编号的话，原代码和改动版接的先后不同，同一个号会指两个地方，条件就互相矛盾。"""
    return "".join(chr(97 + (zlib.crc32(name.encode("utf-8", "replace")) >> 4 * i & 15)) for i in range(8))


UPPER = re.compile(r"(?:^|[._])(?:end|stop|finish|high|hi|upper|until)$")


def _sample_number(path):
    """随手编一个数。名字说明是一段的末尾时取大些，和开头一样大的一段什么都装不下。"""
    if path.endswith("]"):
        return _index_of(path) + 1
    return 10 if UPPER.search(path) else 2


FIXED = {"os.pathsep": ":", "os.sep": "/", "os.path.sep": "/", "os.linesep": "\n"}  # 随系统而定，写进条件时按Linux上的写


def _sample_text(path):
    """随手编一个像样的文本：question1，列表里第二条的text2。"""
    if path in FIXED:
        return FIXED[path]
    if listed := re.search(r"\.items\(\)(?:#\d+)?\[(\d+)\]\[0\]$|(?:^|\.)listdir\(\)(?:#\d+)?\[(\d+)\]$", path):  # 每一项各有各的名字
        return f"key{int(listed[1]) + 1}" if listed[1] else f"name{int(listed[2]) + 1}"
    if walked := re.search(r"\bwalk\(\)(?:#\d+)?\[(\d+)\]\[([012])\](?:\[(\d+)\])?$", path):  # 先给出最上面那个文件夹，再给出它里面的
        row, part, nth = walked.groups()
        return ("folder1" + (f"/sub{row}" if row != "0" else "") if part == "0" and nth is None else ("sub" if part == "1" else "file") + str(int(nth or 0) + 1))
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
        if name not in self:  # 写成{}的就是普通字典，往上挂新的属性会报错
            raise AttributeError(f"'dict' object has no attribute '{name}'")
        self[name] = value

    def popitem(self, last=True):
        key = next(reversed(self) if last else iter(self))
        return key, self.pop(key)

    def move_to_end(self, key, last=True):
        rest = {k: v for k, v in self.items() if k != key}
        moved = {key: self[key]}
        self.clear()
        self.update({**rest, **moved} if last else {**moved, **rest})


def _fresh(value):
    """每次执行都用新的一份，上一个版本改动过的列表不会带到下一个。"""
    if isinstance(value, list):
        return [_fresh(v) for v in value]
    if isinstance(value, dict):
        return Bag({k.encode() if type(k) is str and k in MODE["bytes"] else k: _fresh(v) for k, v in value.items()})
    return value


def _byte_keys(source):
    """代码里写着batch[b"data"]。情形是用JSON写的，写不出字节串的键，按代码的意思换过去。"""
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except (SyntaxError, ValueError, RecursionError):
        return frozenset()
    return frozenset(n.slice.value.decode() for n in nodes if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant)
                     and isinstance(n.slice.value, bytes) and n.slice.value.isascii())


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


def _member(value):
    """TokenKind.PLUS这样的写法。枚举里的各个成员本来就互不相同，取值就用它自己的名字。"""
    return isinstance(value, Probe) and bool(MEMBER.fullmatch(value._pp_path))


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
        if path.endswith(".shape") and "n" in spec:  # 有几维，shape里就有几个数
            least = world.ranks.get(_plain(path[:-6]), 0) or max(1, spec["n"])
            known = (world.knobs.get(path[:-5] + "ndim") or world.used.get(path[:-5] + "ndim") or {}).get("v")
            spec, others = {"n": known if type(known) is int and 0 < known < 7 else max(least, spec["n"]) if spec["n"] > 1 else least}, ()
        if ROW.search(path) and "n" in spec and world.widest:  # 查几列是语句里写死的，代码又取到第几列，每一行就有那么多
            spec, others = {"n": world.widest}, tuple(s for s in others if "n" not in s)
        world.want(path, spec, *others)
        if self._pp_value is _MISSING:
            object.__setattr__(self, "_pp_value", world.settle(path, spec))
        return self._pp_value

    def _pp_number(self):
        if self._pp_value is not _MISSING and isinstance(self._pp_value, (int, float)):
            return self._pp_value
        base = _sample_number(self._pp_path)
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
        if _deep(self._pp_path, self._pp_world.recurs):
            return self._pp_resolve({"n": 0})
        return self._pp_resolve({"n": 2 if "(" not in self._pp_path else 1}, {"n": 0}, {"n": 1}, {"n": 2})

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        world, path = self._pp_world, self._pp_path
        if self._pp_value is None:
            raise AttributeError(f"'NoneType' object has no attribute '{name}'")
        if self._pp_value is not _MISSING and not isinstance(self._pp_value, Probe):
            return getattr(self._pp_value, name)
        if name in STR_METHODS and world.in_environ(path):
            return getattr(self._pp_text(), name)
        if not self._pp_service and _root(path) not in QUIET and path not in world.modules:
            bare = "." not in path and "(" not in path
            if name in STR_METHODS and (bare or name in TEXT_ONLY):
                return getattr(self._pp_text(), name)
            if name in LIST_METHODS and (name != "insert" or bare and not is_service(path)):  # db_client.insert(...)是往库里写，不是列表
                return self._pp_method(name)
            if name in BOX_METHODS and not is_service(_leaf(path)) and not _BUILT.search(path):
                return _BoxCall(self, name)
            if name in {"items", "keys", "values"} and DECODED.search(_plain(path)):
                return getattr(self._pp_resolve({"d": 1, "size": 1}, {"d": 1, "size": 0}, {"d": 1, "size": 2}), name)
        full = f"{path}.{name}"
        if full in CLOCKS or LOOP_CLOCK.search(full):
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
        if (known := _worked_out(path, world.homes, world.exact, args, kwargs)) is not None:
            return known
        count = world.calls[path] = world.calls.get(path, 0) + 1
        shown = ", ".join([*(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())])
        leaf = _leaf(path)
        if NO_RETURN.fullmatch(_plain(path)):
            return leaving(world, path)(*args, **kwargs)
        giving_up(world, path, args, kwargs)
        constructor = leaf[:1].isupper() and "." not in path
        noisy = _root(path) in QUIET
        call = f"{path}()" + (f"#{count}" if count > 1 else "")
        if noisy and not world.quiet and len(world.notes) < 20:
            world.notes.append([leaf, clip(shown, TEXT_LIMIT)])
        if not constructor and not noisy:
            world.event("call", path, shown)
            if leaf == "wait_for_timeout" and args and type(_raw(args[0])) in (int, float):
                world.clock += _raw(args[0]) / 1000
            fault_key = f"!{_plain(path)}"
            found = None
            for key in (f"{fault_key}#{count}", fault_key):
                if key in world.knobs:
                    found = key
                    break
            specs, partly, stalls = ([], False, False) if leaf in {"json", "text", "content", "keys", "items", "values", "lower", "strip", "format", *DATED} else _troubles(path, world, kwargs)
            world.want(fault_key, *specs)
            if count <= 2 and partly:
                world.want(f"{fault_key}#{count}", *specs)  # 只有某一次失败：先失败后恢复，或者做到一半才失败
            if len(world.events) <= 6 and stalls and leaf != "raise_for_status":  # 它只看一眼已经拿到的状态码
                world.want(fault_key, {"hang": 1})
            if found:
                spec = world.knobs[found]
                world.used[found] = spec
                if "raise" in spec:
                    raise make_exception(spec["raise"], world)
                if "hang" in spec:
                    if _patience(path, world, kwargs) is not False:
                        raise _too_late(path, world, kwargs) or make_exception("TimeoutError", world)
                    raise Hang(_plain(path))
        result_path = f"{leaf}(…)" if constructor and shown else call
        if kwargs:
            world.limits[result_path] = kwargs
        if constructor:
            world.cache.update({f"{result_path}.{k}": v for k, v in _handed(kwargs).items()})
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
        if MODE["values"] and type(key) is str and _root(path) in self._pp_world.takes and "(" not in path:
            # 遍历传入的记录时，直接下标取的键也可能缺失。
            self._pp_world.want(path, {"absent": 1})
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
        if self._pp_ends():
            return False
        if _yes_no(self._pp_path):
            return bool(self._pp_resolve({"v": True}, {"v": False}))
        if EXIT_CODE.search(_plain(self._pp_path)):
            return bool(self._pp_resolve({"v": 1}, {"v": 0}))
        self._pp_world.want(self._pp_path, {"o": 1}, {"v": None}, *_hollow(self._pp_path))
        self._pp_world.used.setdefault(self._pp_path, {"o": 1})
        return True

    def _pp_ends(self):
        """树、链表走到这一层就没有下一个了。"""
        if self._pp_value is _MISSING and self._pp_path not in self._pp_world.used and _deep(self._pp_path, self._pp_world.recurs) and not self._pp_path.endswith(")"):
            object.__setattr__(self, "_pp_value", None)
            self._pp_world.used[self._pp_path] = {"v": None}
            return True
        return False

    def _pp_length(self):
        if self._pp_value is _MISSING and re.search(r"\.(?:read|read_text|read_bytes|getvalue)\(\)(?:#\d+)?$", self._pp_path):
            return self._pp_resolve({"v": _sample_text(self._pp_path)}, {"v": ""})  # 读出来的内容有多长，不是有几项
        return self._pp_items()

    def __len__(self):
        return len(self._pp_length())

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
                for one, two in ((self, other), (other, self)):
                    if _member(one) and not _member(two):
                        name = one._pp_resolve({"v": _leaf(one._pp_path)})
                        return two._pp_resolve({"v": SAY["other"]}, {"v": str(name)}) == name
                pair = sorted([self._pp_path, other._pp_path])
                target = self if self._pp_path == pair[1] else other
                base = self if target is other else other
                if {_leaf(base._pp_path), _leaf(target._pp_path)} <= PARTS:
                    base_value = base._pp_resolve({"v": 2})
                    return target._pp_resolve({"v": 3}, {"v": base_value}, {"v": 1}) == base_value  # 几月几号是数，不是文字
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
            if _member(self):
                name = _leaf(self._pp_path)
                if isinstance(other, TStr):
                    other._pp_want(name, SAY["other"])
                return str(self._pp_resolve({"v": name})) == str(other)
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
        if self._pp_value is _MISSING and (place := joined(self._pp_world, self._pp_path, o)) is not None:
            return place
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

    def _pp_digits(self):
        """环境变量里只有文字，拿来当数用的是一串数字。"""
        if not self._pp_world.in_environ(self._pp_path):
            return self._pp_number()
        base = _sample_number(self._pp_path)
        return self._pp_resolve({"v": str(base)}, {"v": "0"}, {"v": str(base + 1)})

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
        return murky(f"‹{self._pp_path}›", self)

    def __format__(self, spec):
        if self._pp_value is _MISSING and DAY_SPEC.search(spec):
            return murky(f"{{{self}:{spec}}}")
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


EXIT_CODE = re.compile(r"(?:^|\.)(?:returncode|return_code|retcode|exit_?code|exit_status|errno)$")  # 程序结束时给的号码，0是正常


def _yes_no(path):
    """名字说明它只有是和否：is_admin、has_items()、path.exists()。"""
    leaf = _leaf(path)
    return leaf.startswith(("is_", "has_", "enable", "should_", "can_", "allow", "need")) or _plain(path).endswith(")") and leaf in {"exists", "isfile", "isdir", "islink", "lexists"}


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
        if kwargs or name in {"add", "discard", "remove"} and len(args) != 1:  # 容器的这些方法只收一样东西，也不带名字：collection.add(ids=...)、memory.add("user", text)
            return world.get(f"{path}.{name}")(*args, **kwargs)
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
    target = (_raw(other) - offset) / scale
    whole = mine._pp_whole
    if mine._pp_put is None:
        if (same := (path, target, whole, mine._pp_len)) in world.weighed:  # 循环里反复做的同一个比较，登记一次就够
            return
        world.weighed.add(same)
    if whole:
        near = round(target) if abs(target) < 1e12 else 0
        values = [near - 1, near, near + 1]
    else:
        step = 1 if float(target).is_integer() else 0.1
        values = [_tidy(target - step), _tidy(target), _tidy(target + step)]
    mine._pp_try(values)


class _Tracked:
    _pp_path = None
    _pp_world = None
    _pp_scale = 1
    _pp_offset = 0
    _pp_whole = True
    _pp_len = False
    _pp_put = None

    def _pp_try(self, values):
        """登记输入该取的值。这个数是从文字里得来的，就写成整段文字。"""
        world, path = self._pp_world, self._pp_path
        if self._pp_put is not None:
            world.want(path, *({"v": whole} for v in values if (whole := self._pp_put(v)) is not None and len(whole) <= LONGEST))
        elif self._pp_len:
            world.want(path, *({"n": v} for v in values if 0 <= v <= 8))
        elif path != SAY["now"]:
            world.want(path, *({"v": v} for v in values if abs(v) < 1e12))

    def _pp_derive(self, value, scale=1, offset=0):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return value
        out = TInt(value) if isinstance(value, int) else TFloat(value)
        out._pp_path, out._pp_world = self._pp_path, self._pp_world
        scale, offset = _raw(scale), _raw(offset)  # 乘上的也可能是带记录的数
        out._pp_scale = self._pp_scale * scale
        out._pp_offset = self._pp_offset * scale + offset
        out._pp_whole, out._pp_len, out._pp_put = self._pp_whole, self._pp_len, self._pp_put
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
            self._pp_try([int(v) for v in (base - 1 - self._pp_offset, base - self._pp_offset, base + 1 - self._pp_offset) if v >= 0])
        return value

    def __floordiv__(self, other):
        value = self._pp_base.__floordiv__(self, other)
        if value is not NotImplemented and isinstance(other, int) and other and self._pp_world and self._pp_scale == 1:
            self._pp_try([int(v) for v in (int(other) - 1 - self._pp_offset, int(other) - self._pp_offset) if v >= 0])
        return value

    def __truediv__(self, other):
        value = self._pp_base.__truediv__(self, other)
        return value if value is NotImplemented else self._pp_derive(value, 1 / _raw(other), 0)

    def __round__(self, digits=None):
        return self._pp_derive(self._pp_base.__round__(self, digits))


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
    """来自输入的文本。切出来的片段记得怎么放回去，这样对片段的要求能还原成对整段输入的要求。"""

    _pp_path = None
    _pp_world = None
    _pp_put = None

    def _pp_want(self, *values):
        """登记还值得试的写法。这一段是切出来的，就把它放回原处，换成整段输入该长什么样。"""
        if self._pp_world is None or self._pp_path is None:
            return
        for value in values:
            whole = self._pp_whole(str(value))
            if len(whole) <= LONGEST:
                self._pp_world.want(self._pp_path, {"v": whole})

    def _pp_whole(self, new):
        """把这一段换成new以后，整段输入是什么。"""
        return self._pp_put(new) if self._pp_put else new

    def _pp_part(self, value, put=None):
        out, mine = TStr(value), self._pp_put
        out._pp_path, out._pp_world = self._pp_path, self._pp_world
        out._pp_put = mine if put is None else put if mine is None else lambda new: mine(put(new))
        return out

    def _pp_free(self):
        """还是我们随手编的那个写法，没有什么要求要守住。"""
        return self._pp_path is None or str(self).rstrip("0123456789") in {_sample_text(self._pp_path).rstrip("0123456789"), SAY["other"]}

    def _pp_numeric(self):
        return str.lstrip(self, "-")[:1].isdigit()

    def _pp_with(self, item):
        """含有item的写法。已经有别的要求时插在中间，不动其余的字。"""
        if self._pp_numeric() or not self._pp_free():
            at = max(1, len(self) - 1) if self._pp_numeric() else len(self) // 2 or len(self)
            return str.__getitem__(self, slice(None, at)) + item + str.__getitem__(self, slice(at, None))
        return "a" + item + "b"

    def _pp_cut(self, sep):
        """还没有分隔符时，登记一个带分隔符的取值。像数字的仍然像数字。"""
        if self._pp_numeric() and not str.__contains__(self, sep):
            self._pp_want(self._pp_with(sep))

    def _pp_pieces(self, pieces, sep, most=0):
        return Pieces(pieces, self, sep, most)

    def _pp_apart(self, sep):
        self._pp_cut(sep)
        if not self._pp_numeric():
            self._pp_want(self._pp_with(sep), "a")

    def partition(self, sep):
        self._pp_apart(sep)
        left, mark, right = str.partition(self, sep)
        return (self._pp_part(left, lambda new: new + mark + right), mark, self._pp_part(right, lambda new: left + (mark or sep) + new) if mark else "")

    def rpartition(self, sep):
        self._pp_apart(sep)
        left, mark, right = str.rpartition(self, sep)
        return (self._pp_part(left, lambda new: new + mark + right) if mark else "", mark, self._pp_part(right, lambda new: left + mark + new))

    def replace(self, old, new, count=-1):
        if isinstance(old, str) and old and not str.__contains__(self, old):
            self._pp_want(self._pp_with(old))
        return self._pp_part(str.replace(self, old, new, count))

    def rsplit(self, sep=None, maxsplit=-1):
        return self._pp_shred(str.rsplit(self, sep, maxsplit), sep, maxsplit)

    def split(self, sep=None, maxsplit=-1):
        return self._pp_shred(str.split(self, sep, maxsplit), sep, maxsplit)

    def _pp_shred(self, pieces, sep, most):
        mark = " " if sep is None else str(sep)
        if self._pp_numeric():
            self._pp_cut(mark)
        elif not str.__contains__(self, mark):
            self._pp_want(self._pp_with(mark), *([] if most == 1 or not self._pp_free() else ["a" + mark + mark + "b"]))
        else:
            self._pp_want(str.replace(self, mark, "", 1))
        return self._pp_pieces(pieces, mark, int(most) + 1)

    def splitlines(self, keepends=False):
        return self._pp_pieces(str.splitlines(self, keepends), "" if keepends else "\n")

    def __iter__(self):
        """逐个字看的时候，前几个字各自记得放回哪里。"""
        text = str(self)
        for i, ch in enumerate(text):
            yield self._pp_part(ch, lambda new, i=i: text[:i] + new + text[i + 1:]) if i < 2 else ch

    def __getitem__(self, key):
        got, text, size = str.__getitem__(self, key), str(self), str.__len__(self)
        if not isinstance(key, slice):
            self._pp_want("")
            at = key % size
            return self._pp_part(got, lambda new: text[:at] + new + text[at + 1:])
        need = max((abs(int(p)) for p in (key.start, key.stop) if p is not None), default=0)
        if 0 < need <= LONGEST // 2 and size <= need and key.step in (None, 1):
            self._pp_want(_sized(self, need), _sized(self, need + 1))  # 刚好那么长时切了也看不出，多一个字才看得出
        start, stop, step = key.indices(size)
        return self._pp_part(got, (lambda new: text[:start] + new + text[max(start, stop):]) if step == 1 else None)

    def __eq__(self, other):
        if isinstance(other, str):
            self._pp_want(other, SAY["other"])
        return str.__eq__(self, other)

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return str.__hash__(self)

    def _pp_order(self, other, sign):
        if isinstance(other, str) and other:
            self._pp_want(other, *(other[:-1] + chr(ord(other[-1]) + step) for step in (-1, 1)))
        return getattr(str, sign)(self, other)

    def __lt__(self, other):
        return self._pp_order(other, "__lt__")

    def __le__(self, other):
        return self._pp_order(other, "__le__")

    def __gt__(self, other):
        return self._pp_order(other, "__gt__")

    def __ge__(self, other):
        return self._pp_order(other, "__ge__")

    def __bool__(self):
        tried = self._pp_world is not None and self._pp_world.knobs.get(self._pp_path) == {"v": ""}
        self._pp_want("", *([] if tried else [str(self) or "text"]))  # 特意换成空的来试，原来有内容的样子已经见过
        if self._pp_path and "(" in self._pp_path and self._pp_put is None:
            self._pp_world.want(self._pp_path, {"v": None})  # 外部给回来的，没有时多半是None而不是空文字
        return str.__len__(self) > 0

    def __contains__(self, item):
        if isinstance(item, str):
            self._pp_want(str(item) if self._pp_free() else self._pp_with(str(item)), SAY["other"])
        return str.__contains__(self, item)

    def startswith(self, prefix, *rest):
        for p in prefix if isinstance(prefix, tuple) else (prefix,):
            after = "" if self._pp_free() else str(self) if str(self)[:1] in {"{", "["} else str.__getitem__(self, slice(len(p), None))
            self._pp_want(str(p) + (after or "x"), SAY["other"])
        return str.startswith(self, prefix, *rest)

    def endswith(self, suffix, *rest):
        for s in suffix if isinstance(suffix, tuple) else (suffix,):
            self._pp_want("x" + str(s), SAY["other"])
        return str.endswith(self, suffix, *rest)

    def _pp_sought(name):
        def seek(self, part, *span):
            if isinstance(part, str) and part:
                self._pp_want(self._pp_with(str(part)), SAY["other"])
            return getattr(str, name)(self, part, *span)

        return seek

    find, rfind, index, rindex, count = map(_pp_sought, ("find", "rfind", "index", "rindex", "count"))
    del _pp_sought

    def strip(self, chars=None):
        self._pp_want(" " + str(self).strip() + " ", "")
        return self._pp_part(str.strip(self, chars))

    def lstrip(self, chars=None):
        return self._pp_part(str.lstrip(self, chars))

    def rstrip(self, chars=None):
        return self._pp_part(str.rstrip(self, chars))

    def lower(self):
        self._pp_want(str(self).upper(), str(self).lower())
        return self._pp_part(str.lower(self))

    def upper(self):
        self._pp_want(str(self).upper(), str(self).lower())
        return self._pp_part(str.upper(self))

    casefold = lower

    def removeprefix(self, prefix):
        self.startswith(prefix)
        return self._pp_part(str.removeprefix(self, prefix))

    def removesuffix(self, suffix):
        self.endswith(suffix)
        return self._pp_part(str.removesuffix(self, suffix))

    def _pp_kind(self, name, good, bad):
        """问的是由哪一类字组成。已经有长度要求时，长度不变只换字。"""
        size = 2 if self._pp_free() else max(1, len(self))
        full = (good * (size // len(good) + 1))[:size]
        self._pp_want(full, full[:-1] + bad if size > 1 else bad, "")
        return getattr(str, name)(self)

    def isdigit(self):
        return self._pp_kind("isdigit", "1234567890", "a")

    def isnumeric(self):
        return self._pp_kind("isnumeric", "1234567890", "a")

    def isdecimal(self):
        return self._pp_kind("isdecimal", "1234567890", "a")

    def isalpha(self):
        return self._pp_kind("isalpha", "abcdefghijklmnopqrstuvwxyz", "1")

    def isalnum(self):
        return self._pp_kind("isalnum", "a1b2c3d4e5", "-")

    def isupper(self):
        return self._pp_kind("isupper", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "a")

    def islower(self):
        return self._pp_kind("islower", "abcdefghijklmnopqrstuvwxyz", "A")

    def isspace(self):
        return self._pp_kind("isspace", " ", "a")


LONGEST = 5000


def _sized(text, size):
    """正好size个字、样子照旧的文字：是数字就接着数，是字母就接着排。"""
    text = str(text)
    if size <= len(text):
        return text[: max(0, size)]
    ring = "1234567890" if text.isdigit() else "abcdefghijklmnopqrstuvwxyz"
    if not text or text.isdigit() or text[-1:].isdigit() and text[:-1].isidentifier():  # 随手编的text1这样的，整个重写更好认
        text = ""
    return text + (ring * (size // len(ring) + 1))[: size - len(text)]


def _next_like(text, step=1):
    """和这一段同一个样子、内容不同的另一段：a=b → c=d，12 → 13。"""
    if (tail := re.search(r"\d+$", text)) and not text.startswith("{"):
        return text[: tail.start()] + str(int(tail.group()) + step)
    return text if text.startswith(("{", "[")) else "".join(chr((ord(c) - 97 + 2 * step) % 26 + 97) if "a" <= c <= "z" else c for c in text)


class Pieces(list):
    """一段文字切出来的几段。要求切成几段，能还原成整段文字该怎么写。"""

    def __init__(self, items, text, sep, most=0):
        self._pp_text, self._pp_sep, self._pp_most = text, sep, most
        plain = [str(p) for p in items]
        # 切掉的空白和换行拼不回原样，按分隔符重新接起来
        list.__init__(self, [text._pp_part(p, lambda new, i=i: sep.join([*plain[:i], new, *plain[i + 1:]])) if i < 8 else p for i, p in enumerate(plain)])

    def _pp_sized(self, count):
        have = [str(p) for p in list.__iter__(self)]
        while len(have) < count:
            have.append(_next_like(have[-1]) if have and have[-1] else "b" if have else "a")
        return self._pp_sep.join(have[:count])

    def _pp_ask(self, *counts):
        for n in counts:
            if n != list.__len__(self) and 0 <= n <= 8 and not 0 < self._pp_most < n:
                self._pp_text._pp_want("a" + self._pp_sep + "b" if n == 2 and self._pp_text._pp_free() and self._pp_sep != "\n" else self._pp_sized(n))

    def __getitem__(self, key):
        if isinstance(key, int):
            need = key + 1 if key >= 0 else -key
            self._pp_ask(need, *([need - 1] if need > 1 else []))
        return list.__getitem__(self, key)

    def __iter__(self):
        if list.__len__(self) == 1:
            self._pp_ask(2)  # 要逐段处理的，看看不止一段时怎样
        return list.__iter__(self)


class Parsed:
    """JSON文字解析出来的一层。少一项、换一个值，都能还原成整段文字该怎么写。"""

    def _pp_setup(self, data, text, put):
        self._pp_data, self._pp_text, self._pp_put = data, text, put

    def _pp_ask(self, *options):
        for new in options:
            if new != self._pp_data and len(whole := self._pp_put(new)) <= LONGEST:
                self._pp_text._pp_world.want(self._pp_text._pp_path, {"v": whole})

    def _pp_child(self, key):
        def put(new):
            fresh = copy.copy(self._pp_data)
            fresh[key] = new
            return self._pp_put(fresh)

        return _read_json(self._pp_data[key], self._pp_text, put)


class ParsedDict(Parsed, dict):
    def __init__(self, data, text, put):
        self._pp_setup(data, text, put)
        dict.__init__(self, {k: self._pp_child(k) for k in data})

    def _pp_key(self, key):
        """这个键有没有、是真是假，各看一次。"""
        data = self._pp_data
        if not isinstance(key, str):
            return
        if key in data:
            self._pp_ask({k: v for k, v in data.items() if k != key}, *([{**data, key: not data[key]}] if type(data[key]) is bool else []))
        else:
            self._pp_ask({**data, str(key): "value1"})

    def __getitem__(self, key):
        self._pp_key(key)
        return dict.__getitem__(self, key)

    def __contains__(self, key):
        self._pp_key(key)
        return dict.__contains__(self, key)

    def get(self, key, default=None):
        self._pp_key(key)
        return dict.get(self, key, default)

    def __bool__(self):
        self._pp_ask({})
        return dict.__len__(self) > 0

    __hash__ = None


class ParsedList(Parsed, list):
    def __init__(self, data, text, put):
        self._pp_setup(data, text, put)
        list.__init__(self, [self._pp_child(i) for i in range(len(data))])

    def _pp_sized(self, count):
        have = list(self._pp_data)[: max(0, count)]
        while len(have) < count:
            have.append(json.loads(re.sub(r'(?<=[A-Za-z])\d+(?=")', lambda m: str(int(m[0]) + 1), json.dumps(have[-1] if have else "a1", ensure_ascii=False))))
        return have

    def __getitem__(self, key):
        if isinstance(key, int):
            need = key + 1 if key >= 0 else -key
            self._pp_ask(self._pp_sized(need - 1), self._pp_sized(need))
        return list.__getitem__(self, key)

    def __iter__(self):
        self._pp_ask([], self._pp_sized(2))
        return list.__iter__(self)

    def __bool__(self):
        self._pp_ask([])
        return list.__len__(self) > 0

    __hash__ = None


def _read_json(value, text, put):
    if isinstance(value, dict):
        return ParsedDict(value, text, put)
    if isinstance(value, list):
        return ParsedList(value, text, put)
    if isinstance(value, str):
        out = TStr(value)
        out._pp_path, out._pp_world, out._pp_put = text._pp_path, text._pp_world, put
        return out
    return value if value is None or isinstance(value, bool) else _counted(value, text, put)


def _counted(value, text, put):
    """由一段文字得出的数。put说明这个数换一个值时，整段文字该怎么写。"""
    out = TInt(value) if isinstance(value, int) else TFloat(value)
    out._pp_path, out._pp_world, out._pp_put, out._pp_whole = text._pp_path, text._pp_world, put, isinstance(value, int)
    return out


def _digits(number):
    return str(int(number)) if float(number).is_integer() else str(number)


def _fitting(pattern, flags=0):
    """照着正则写出一段符合它的文字。写不出来就返回空。"""
    digits, letters, groups = iter("1234567890" * 40), iter("abcdefghijklmnopqrstuvwxyz" * 20), {}

    def pick(options):
        rows = [(str(op), arg) for op, arg in options]
        wide = [r for r in rows if r[0] != "NEGATE"]
        if len(wide) < len(rows):  # 除了这些字以外的
            banned = re.compile("[" + "".join(re.escape(chr(a)) if op == "LITERAL" else f"{re.escape(chr(a[0]))}-{re.escape(chr(a[1]))}" if op == "RANGE" else KINDS.get(str(a), "") for op, a in wide) + "]")
            return next((c for c in (next(letters), "1", "-", " ", "中") if not banned.match(c)), "")
        op, arg = wide[0]
        if op == "RANGE":
            source = digits if arg == (48, 57) else letters if arg == (97, 122) else (chr(c) for c in range(arg[0], arg[1] + 1))
            return next(source)
        return {"CATEGORY_DIGIT": lambda: next(digits), "CATEGORY_SPACE": lambda: " ", "CATEGORY_NOT_WORD": lambda: "-"}.get(str(arg), lambda: next(letters))() if op == "CATEGORY" else chr(arg)

    def write(items):
        out = []
        for op, arg in items:
            name = str(op)
            if name == "LITERAL":
                out.append(chr(arg))
            elif name in {"NOT_LITERAL", "ANY"}:
                out.append("b" if arg == 97 else "a")
            elif name == "IN":
                out.append(pick(arg))
            elif name.endswith("REPEAT"):
                low, high, inner = arg
                out += [write(inner) for _ in range(min(low, 300) or min(int(high), 1))]
            elif name == "SUBPATTERN":
                out.append(write(arg[-1]))
                groups[arg[0]] = out[-1]
            elif name == "ATOMIC_GROUP":
                out.append(write(arg))
            elif name == "BRANCH":
                out.append(write(arg[1][0]))
            elif name == "GROUPREF":
                out.append(groups.get(arg, ""))
        return "".join(out)

    KINDS = {"CATEGORY_DIGIT": r"\d", "CATEGORY_WORD": r"\w", "CATEGORY_SPACE": r"\s", "CATEGORY_NOT_DIGIT": r"\D", "CATEGORY_NOT_WORD": r"\W", "CATEGORY_NOT_SPACE": r"\S"}
    try:
        text = write(__import__("re._parser", fromlist=["parse"]).parse(pattern, flags))
        return text if re.search(pattern, text, flags) else ""
    except Exception:  # 正则本身写错，或者用了冷门写法，都当作写不出来
        return ""


class Match:
    """正则匹配的结果。分组里的文字记得自己在整段输入里的位置。"""

    def __init__(self, text, found):
        self._pp_text, self._pp_found = text, found

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._pp_found, name)

    def _pp_one(self, key):
        got = self._pp_found.group(key)
        if got is None:
            return None
        (a, b), text = self._pp_found.span(key), str(self._pp_text)
        return self._pp_text._pp_part(got, lambda new: text[:a] + new + text[b:])

    def group(self, *keys):
        return self._pp_one(keys[0] if keys else 0) if len(keys) < 2 else tuple(self._pp_one(k) for k in keys)

    __getitem__ = _pp_one

    def groups(self, default=None):
        rows = [self._pp_one(i + 1) for i in range(len(self._pp_found.groups()))]
        return tuple(default if r is None else r for r in rows)

    def groupdict(self, default=None):
        return {k: default if (got := self._pp_one(k)) is None else got for k in self._pp_found.groupdict()}


def search_text(name, pattern, args, kwargs, flags=0):
    """对来自输入的文字用正则：登记一段符合的和一段不符合的，结果记得来自哪里。"""
    where = 1 if name in {"sub", "subn"} else 0
    text, sample = args[where], _fitting(pattern, flags)
    if sample and not re.search(pattern, str(text), flags):
        text._pp_want(sample if name in {"match", "fullmatch"} or not text._pp_free() else f"a{sample}b" if name in {"sub", "split"} else sample)
    text._pp_want(SAY["other"])
    found = getattr(re.compile(pattern, flags), name)(*(str(a) if isinstance(a, TStr) else a for a in args), **{k: v for k, v in kwargs.items() if k != "flags"})
    if isinstance(found, re.Match):
        return Match(text, found)
    if name == "findall" and re.compile(pattern).groups < 2:
        return [Match(text, m)._pp_one(re.compile(pattern).groups) for m in re.finditer(pattern, str(text), flags)]
    if name == "finditer":
        return [Match(text, m) for m in found]
    return text._pp_part(found) if name == "sub" else found


class Regex:
    """re.compile的结果。"""

    def __init__(self, pattern, flags, run):
        self.pattern, self.flags, self._pp_run = pattern, int(flags), run

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in {"match", "search", "fullmatch", "findall", "finditer", "sub", "split"}:
            return getattr(re.compile(self.pattern, self.flags), name)
        return lambda *args, **kwargs: self._pp_run(name)(self.pattern, *args, **{**kwargs, "flags": self.flags})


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

    def _pp_expect(self, key):
        """别人传进来的字典，代码按写死的键直接取，平常就该有这个键。没有的情形另外登记。"""
        world, path = self._pp_world, f"{self._pp_path}[{short(key)}]"
        if type(key) is str and not self._pp_make and _root(self._pp_path) != "self" and "(" not in self._pp_path \
                and not dict.__contains__(self, key) and path not in world.used and world.lookup(path)[0] is None:
            world.want(path, {"o": 1}, {"absent": 1})
            dict.__setitem__(self, key, world.get(path))

    def __getitem__(self, key):
        self._pp_expect(key)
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
        if not found and _rivals(world.homes, flag, {**world.knobs, **world.used}):
            return False
        world.want(flag, {"v": True}, {"v": False})
        spec = spec or ({"v": False} if faulty else None)
        world.used.setdefault(flag, spec or {"v": True})
        return bool(spec["v"]) if spec else True
    if isinstance(value, Probe):
        value = value._pp_value
    if isinstance(value, Parsed):  # 解析出来的可能是列表，也可能是字典
        value._pp_ask([] if isinstance(value, dict) else {})
    real = tuple(k for k in kinds if isinstance(k, type))
    return isinstance(value, real) if real else False


def _rivals(homes, flag, told):
    """已经说了X是np.ndarray，它就不会又是torch.Tensor。只对这几个数值库这么说：别的类可以一个继承另一个。"""
    thing, _, asked = flag.partition(" 是 ")
    known = [k.partition(" 是 ")[2] for k, s in told.items() if k != flag and k.startswith(thing + " 是 ") and s.get("v") is True]
    return any(all((x := homes.get(_root(a))) != (y := homes.get(_root(b))) and x in ARRAYS and y in ARRAYS for a in asked.split("/") for b in one.split("/")) for one in known)


def _type_name(kind):
    if isinstance(kind, type):
        return kind.__name__
    return _plain(vars(kind)["_pp_path"]) if isinstance(kind, (Probe, Fake)) else str(kind)


def _called(path):
    """替身的__name__。type(node)的名字就用node，不把括号带进来。"""
    return _leaf(found[1] if (found := re.fullmatch(r"type\((.*)\)", path)) else path)


def _name_of(value):
    if isinstance(value, Probe):
        return _called(value._pp_path)
    return getattr(value, "__name__", type(value).__name__)


def _type(value):
    return value.__class__ if not isinstance(value, Probe) else Probe(f"type({_plain(value._pp_path)})", value._pp_world)


def _from_module(obj, name, spare):
    """getattr(logging, 级别, logging.INFO)：模块里有没有这个名字，替身说不上来。日志级别是固定的几个，查得到；别的模块不下结论。"""
    world, path = vars(obj).get("_pp_stage") or vars(obj).get("_pp_world"), obj._pp_path
    owner = getattr(world, "program", world)
    if path not in owner.modules or world.quiet:
        return _MISSING
    if owner.homes.get(path) != "logging" or "‹" in name:
        if isinstance(world, Stage):
            world.vague = True
        return _MISSING
    if isinstance(name, TStr):
        name._pp_want("DEBUG")
    return getattr(obj, str(name)) if str(name) in {"DEBUG", "INFO", "WARNING", "WARN", "ERROR", "CRITICAL", "FATAL", "NOTSET"} else spare


def _getattr(obj, name, *default):
    if default and isinstance(obj, (Probe, Fake)) and isinstance(name, str):
        if (out := _from_module(obj, name, default[0])) is not _MISSING:
            return out
    if not isinstance(name, str) or str(name).startswith(("__", "_pp_")) or str(name) in BANNED_ATTRS:  # 这是执行器自己在查，不算代码在意它的写法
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


def _settled(key):
    """拿来当键的东西，已经定下来是什么了，就用它的值。"""
    if isinstance(key, Murky) and key._pp_of is not None:
        return str(key._pp_of)
    return key._pp_value if isinstance(key, Probe) and key._pp_value is not _MISSING else key


class _Runtime:
    """每次执行重新创建，避免上一个版本留下状态。"""

    def __init__(self, world):
        self.world = world

    def tick(self, line=0):
        self.world.tick(line)

    def is_(self, value, other):
        if other is None and isinstance(value, Probe) and value._pp_ends():
            return True
        if other is None and isinstance(value, Probe) and (value._pp_value is _MISSING or isinstance(value._pp_value, Probe)):
            self.world.want(value._pp_path, {"o": 1}, {"v": None}, *_hollow(value._pp_path))
            self.world.used.setdefault(value._pp_path, {"o": 1})
            return False
        if isinstance(value, Probe) and value._pp_value is not _MISSING:
            value = value._pp_value
        if other is None and isinstance(value, (TStr, TInt, TFloat, TList, TDict)) and value._pp_path and self.world.used.get(value._pp_path, {}).get("v", value) is not None \
                and getattr(value, "_pp_put", None) is None and not getattr(value, "_pp_len", False):
            self.world.want(value._pp_path, {"v": None})  # 代码会检查它是不是None
        if isinstance(other, bool) and isinstance(value, Probe):
            return bool(value) is other
        return value is other

    def in_(self, item, box):
        if isinstance(box, Murky) and (text := box._pp_text()) is not None:
            box = text
        if isinstance(item, Murky) and isinstance(box, str):
            item = spelled(item)
        if isinstance(item, Murky) and isinstance(box, (list, tuple, set, frozenset, dict)) and any(isinstance(m, str) and "‹" not in m for m in list(box)[:4]):
            item = item if item._pp_source() is None else item._pp_of
        if isinstance(box, Probe):
            return item in box
        if isinstance(box, (TDict, TSet)):
            return item in box
        if isinstance(item, (Probe, TStr, TInt)) and isinstance(box, (list, tuple, set, frozenset, dict)):
            kin = [m for m in list(box)[:4] if isinstance(m, Probe)]
            if kin and isinstance(item, Probe) and item._pp_value is _MISSING:
                return any([item == m for m in kin])  # 两边都还没定下来，各取一个值才知道是不是同一个
            members = [m for m in list(box)[:4] if isinstance(m, (str, int)) and not isinstance(m, bool)]
            if members:
                other = SAY["other"] if isinstance(members[0], str) else max(m for m in members if isinstance(m, int)) + 1
                if isinstance(item, Probe) and item._pp_value is _MISSING:
                    if members[0]:
                        item = item._pp_resolve(*({"v": _raw(m)} for m in members), {"v": other})
                    else:  # 和空值比，平时是有内容的
                        item = item._pp_resolve({"v": other if isinstance(other, int) else _sample_text(item._pp_path)}, *({"v": _raw(m)} for m in members))
                elif isinstance(item, TStr):
                    item._pp_want(*(m for m in members if isinstance(m, str)), SAY["other"])
                elif isinstance(item, TInt) and item._pp_path and not item._pp_len:
                    item._pp_try([m for m in (*members, other) if isinstance(m, int)])
        if isinstance(item, Probe) and item._pp_value is not _MISSING:
            item = item._pp_value
        return item in box

    def item(self, box, key):
        if isinstance(box, dict) and not isinstance(box, TDict):
            self.in_(key, box)
            key = _settled(key)
        return box[key]

    def get(self, box, *args, **kwargs):
        if isinstance(box, dict) and not isinstance(box, TDict) and args:
            self.in_(args[0], box)
            return box.get(_settled(args[0]), *args[1:])
        return box.get(*args, **kwargs)

    def number(self, kind, value=0, *rest):
        """int()和float()。文本要能转成数字才有意义，所以登记几个数字写法。"""
        if rest:
            return kind(value, *rest)
        if isinstance(value, Probe):
            value = value._pp_digits()
        if isinstance(value, Murky):
            value = value._pp_text() or value
        if isinstance(value, TStr):
            value._pp_want("12", "0", "-3")
            return _counted(kind(str(value)), value, lambda n: value._pp_whole(_digits(n)))
        if isinstance(value, _Tracked):
            return value if isinstance(value, TInt) and kind is int else value._pp_derive(kind(value))
        return kind(value)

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
        if isinstance(value, Pieces):
            value._pp_ask(size, size - 1, size + 1)
        return value

    def rows(self, items, size):
        for item in items:
            yield self.unpack(item, size)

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
            value = value._pp_length()
        size = len(value)
        if isinstance(value, TList):
            return _tint(size, value._pp_path, self.world, length=True)
        if isinstance(value, TStr) and value._pp_path:
            value._pp_want("")
            return _counted(size, value, lambda n: value._pp_whole(_sized(value, int(n))) if n >= 0 else None)
        if isinstance(value, Pieces):
            return _counted(size, value._pp_text, lambda n: value._pp_text._pp_whole(value._pp_sized(int(n))) if 0 <= n <= 8 else None)
        if isinstance(value, ParsedList):
            return _counted(size, value._pp_text, lambda n: value._pp_put(value._pp_sized(int(n))) if 0 <= n <= 8 else None)
        return size

    def sleep(self, seconds=0, result=None):
        self.world.tick()
        self.world.event("sleep", "sleep", short(seconds))
        self.world.clock += float(seconds)
        if self.world.clock - self.world.start > FOREVER:
            raise Stop()
        return result

    def semaphore(self, count=1):
        """名额只有一个时，同时发起的事其实是逐个做的，值得一试。"""
        if isinstance(count, TInt):
            self.world.want(count._pp_path, {"v": 1}, {"v": 2})
        return Probe("semaphore", self.world)

    def print_(self, *args, **kwargs):
        self.world.event("print", "print", printed(args))


class Packed(bytes):
    """不知道内容时，编码后的样子。里面写着是哪份内容，按哪种字符集还原都一样。"""

    def decode(self, *_, **__):
        return murky(str(self, "utf-8"))


PURE = frozenset("base64 bisect collections contextlib copy dataclasses datetime enum functools hashlib heapq itertools json math operator re statistics string".split())  # 结果全由传进去的东西决定，这里没有提供的，不能随口说它给回什么


class Ident(str):
    """uuid4()给出的编号。写出来是uuid-1这样好认的，取hex也取得到。"""

    hex = property(lambda self: str(self).replace("-", ""))


class Namespace:
    """标准库的有限外观，只放纯函数。没列出来的，例如os.replace，按外部调用处理。"""

    def __init__(self, name, **items):
        self.__dict__.update(items)
        self.__dict__["_pp_label"] = name

    def __getattr__(self, name):
        if name.startswith("_") or MODE.get("world") is None:
            raise AttributeError(name)
        world, path = MODE["world"], f"{self._pp_label}.{name}"
        if isinstance(world, Stage):
            world.vague |= self._pp_label in PURE and not world.quiet
            world.asked.add(path)  # 例如sys.argv，影响了结果就要写进条件
        return world.get(path)


_STATIC = {}
ZONE = 8


def static_facades():
    """与场景无关的纯函数模块，整个进程只建一次。"""
    if _STATIC:
        return _STATIC
    import bisect
    import contextlib
    import dataclasses
    import datetime
    import enum
    import heapq
    import itertools
    import math
    import operator
    import string
    import typing

    def moment():
        """开始时总是同一刻，之后跟着虚拟的时钟走。"""
        world = MODE.get("world")
        return FixedDatetime(2026, 1, 15, 9, 0, 0) + datetime.timedelta(seconds=round(world.clock - world.start, 6) if world is not None else 0)

    def looked():
        if (world := MODE.get("world")) is not None:  # 造对象的时候看的也算，结果里会带着那一天
            world.dated = True

    def dated(text, write):
        """要按日期读的文字，默认给今天的，再看看前一天和后一天。"""
        if isinstance(text, TStr):
            text._pp_want(*(write(moment() + datetime.timedelta(days=d)) for d in (0, -1, 1)))
        return str(text) if isinstance(text, str) else text

    def parsed(read, text):
        """文字里有一段没说清是什么，读不出日期就不能算这段代码的表现。"""
        try:
            return read()
        except ValueError:
            if "‹" in str(text) and (world := MODE.get("world")) is not None:
                world.vague = True
            raise

    class FixedDate(datetime.date):
        def strftime(self, layout):
            return super().strftime(str(layout))  # 标准库在里面还要导入time，代码自己那一层没有导入可用，所以从这里转一道

        @classmethod
        def today(cls):
            looked()
            return moment().date()

    class FixedDatetime(datetime.datetime):
        def strftime(self, layout):
            return super().strftime(str(layout))

        def date(self):
            return FixedDate.fromordinal(datetime.date.toordinal(self))

        @classmethod
        def fromtimestamp(cls, seconds, tz=None):
            """没给时区就按本机时区算，结果差几个小时，所以固定成一个，并写进条件。"""
            if tz is None and (world := MODE.get("world")) is not None:
                world.zoned = True
            return super().fromtimestamp(seconds, tz) if tz else super().fromtimestamp(seconds, datetime.timezone(datetime.timedelta(hours=ZONE))).replace(tzinfo=None)

        @classmethod
        def now(cls, tz=None):
            looked()
            return moment().replace(tzinfo=tz) if tz else moment()

        @classmethod
        def utcnow(cls):
            looked()
            return moment()

        @classmethod
        def today(cls):
            looked()
            return moment()

        @classmethod
        def fromisoformat(cls, text):
            return parsed(lambda: super(FixedDatetime, cls).fromisoformat(dated(text, lambda t: t.isoformat())), text)

        @classmethod
        def strptime(cls, text, layout):
            return parsed(lambda: super(FixedDatetime, cls).strptime(dated(text, lambda t: t.strftime(layout)), layout), text)

    def minded(cls, name):
        """拿今天去比、去减、取年月日，结果就跟着今天变，要把今天是几号写进条件。只是存下来、传出去的不用写。"""
        real = getattr(cls, name)

        def seen():
            if (world := MODE.get("world")) is not None and not world.quiet:
                world.minded = True

        if callable(real):
            def ask(self, *args):
                seen()
                return real(self, *args)
        else:
            def ask(self):
                seen()
                return real.__get__(self)
        setattr(cls, name, ask if callable(real) else property(ask))

    for cls in (FixedDate, FixedDatetime):
        for name in ("year", "month", "day", *(() if cls is FixedDate else ("hour", "minute", "second", "timestamp")), "weekday", "isoweekday", "toordinal", "strftime", "__sub__", "__rsub__", "__lt__", "__le__", "__gt__", "__ge__"):
            minded(cls, name)
    FixedDate.__name__ = FixedDate.__qualname__ = "date"
    FixedDatetime.__name__ = FixedDatetime.__qualname__ = "datetime"  # 写进条件和报错里的，是代码里的那个名字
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
                            ascii_lowercase=string.ascii_lowercase, ascii_uppercase=string.ascii_uppercase, hexdigits=string.hexdigits, octdigits=string.octdigits,
                            printable=string.printable, whitespace=string.whitespace),
        "copy": Namespace("copy", copy=copy.copy, deepcopy=copy.deepcopy),
        "dataclasses": Namespace("dataclasses", dataclass=dataclasses.dataclass, field=dataclasses.field, asdict=dataclasses.asdict,
                                 replace=dataclasses.replace),
        "enum": Namespace("enum", Enum=enum.Enum, IntEnum=enum.IntEnum, StrEnum=enum.StrEnum, auto=enum.auto),
        "datetime": Namespace("datetime", datetime=FixedDatetime, timedelta=datetime.timedelta, date=FixedDate, timezone=datetime.timezone,
                              UTC=datetime.UTC),
        "typing": Namespace("typing", **{n: getattr(typing, n) for n in typing_names}),
        "abc": Namespace("abc", ABC=object, abstractmethod=lambda f: f),
        "contextlib": Namespace("contextlib", suppress=contextlib.suppress, contextmanager=contextlib.contextmanager, asynccontextmanager=contextlib.asynccontextmanager, nullcontext=contextlib.nullcontext),
        "__future__": Namespace("__future__", annotations=None),
    })
    return _STATIC


def facades(world, runtime):
    import collections
    import functools
    import re
    import statistics

    counter = {"uuid": 0}

    def settled(value):
        if isinstance(value, Probe):
            return value._pp_value if value._pp_value is not _MISSING else str(value)
        return str(value) if isinstance(value, Fake) else value

    def fit(value):
        """换成json认得的样子：替身写成它的名字，字典、列表和数照旧。集合、日期、对象留给json自己去拒绝。"""
        if isinstance(value, Probe):
            return fit(value._pp_value) if value._pp_value is not _MISSING and not isinstance(value._pp_value, Probe) else str(value)
        if isinstance(value, dict):
            return {(k if isinstance(k, tuple) else fit(k)): fit(v) for k, v in _pairs(value)}
        if isinstance(value, (list, tuple)):
            return [fit(v) for v in value]
        return str(value) if isinstance(value, Fake) else _raw(value)

    def dumps(value, *, default=None, cls=None, **options):
        def other(thing):
            if default is None:
                raise TypeError(f"Object of type {type(thing).__name__} is not JSON serializable")
            return fit(default(thing))

        if isinstance(world, Stage) and cls is not None:
            world.vague = True  # 自己写的编码器怎么写，这里没有照着跑
        if isinstance(value, Probe) and value._pp_value is _MISSING and value._pp_path.isidentifier():
            world.want(value._pp_path, {"d": 1, "size": 0})  # 内容不知道，写成的文字有多长就说不准；空的是说得准的一种
        text = json.dumps(fit(value), default=other, **{k: _raw(v) for k, v in options.items() if k in {"skipkeys", "ensure_ascii", "check_circular", "allow_nan", "indent", "separators", "sort_keys"}})
        for mark in "‹›":  # 没说清内容的东西，写进JSON以后也要认得出来
            text = text.replace(json.dumps(mark)[1:-1], mark)
        text = re.sub(r'"(‹[^"‹›]*›)"(?!\s*:)', r"\1", text)  # 不知道是文字还是字典，不加引号，免得看上去是一段文字
        if isinstance(world, Stage) and re.fullmatch("‹[^‹›]*›", text):  # 整个都没说清，写成的就是json.dumps(data)，不是data本身
            text = f"‹json.dumps({text}{''.join(f', {k}={_raw(v)!r}' for k, v in options.items() if type(_raw(v)) in (bool, int, str))})›"
        return murky(text) if isinstance(world, Stage) else text

    def loads(value, **options):
        if options and isinstance(world, Stage):
            world.vague = True  # object_hook、parse_float这些会改变解析出来的样子
        if isinstance(value, (Probe, Fake)):
            key = f"json.loads({_plain(value._pp_path)})"
            world.want("!" + key, {"raise": "json.JSONDecodeError"})
            if "!" + key in world.knobs:
                world.used["!" + key] = world.knobs["!" + key]
                getattr(world, "hit", set()).add("!" + key)
                raise make_exception("json.JSONDecodeError", world)
            if isinstance(world, Stage) and not world.quiet:
                world.sound[key] = 1
            return world.get(key)
        if isinstance(value, TStr) and value._pp_path:
            like = world.hints.get(re.sub(r"\[\d+\]", "[*]", f"json.loads({_plain(value._pp_path)})"))
            value._pp_want(json.dumps(like["like"] if like else {}, ensure_ascii=False), SAY["other"])
            return _read_json(json.loads(str(value)), value, lambda new: value._pp_whole(json.dumps(new, ensure_ascii=False)))
        if isinstance(value, Murky):
            value, bare = re.subn(r'(?<!["\w])(‹[^"‹›]*›)(?!["\w])', r'"\1"', str.__str__(value))
            if bare and isinstance(world, Stage):
                world.vague = True  # 不知道是文字还是字典的，写成JSON再读回来是什么也说不准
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
        if isinstance(world, Stage):  # 造对象时编的也算，结果里写着才会说
            world.rolled["uuid"] = 1
        return Ident(f"uuid-{counter['uuid']}")

    def chance(name, run):
        """随机的结果固定成一种，用到了就写进条件。"""
        def roll(*args, **kwargs):
            if isinstance(world, Stage):  # 造对象时抽的也算
                world.rolled[name] = 1
            return run(*args, **kwargs)

        return roll

    def seeded(seed=None, *_):
        """定了种子，抽出来的就是固定的那几个，不是我们随手定的。"""
        if seed is not None and isinstance(world, Stage):
            world.vague = True

    def generator(seed=None):
        seeded(seed)
        return dice

    def blend(items):
        """rng.shuffle(rows)就地打乱，打乱成什么样说不准。"""
        world.vague |= isinstance(world, Stage) and len(items) > 1
        items.reverse()

    def sample(items, k, **_):
        if not 0 <= k <= len(items):
            raise ValueError("Sample larger than population or is negative")
        return list(items)[:k]

    def randint(a, b):
        if a > b:
            raise ValueError("empty range for randrange()")
        return a

    chances = Namespace("random", seed=seeded, Random=generator, **{n: chance(n, f) for n, f in {
        "random": lambda: _tfloat(0.5, "random.random()", world), "uniform": lambda a, b: (a + b) / 2, "randint": randint,
        "choice": lambda s: s[0], "choices": lambda s, weights=None, *, cum_weights=None, k=1: [s[0] for _ in range(int(k))], "shuffle": lambda s: s.reverse(), "sample": sample}.items()})
    dice = Namespace("random", **{**{n: v for n, v in vars(chances).items() if n[0] != "_"}, "shuffle": chance("shuffle", blend)})

    def strftime(layout, *at):
        if at:  # 要写的是哪一刻没说清
            world.vague = True
        return static_facades()["datetime"].datetime.now().strftime(str(layout))

    def digest(name):
        """内容是真的字节就真的算。不知道内容时写成sha256(内容)，切下一段、和别的文字比，都说不准。"""
        class Hash:
            def __init__(self, data=b"", **_):
                self.data = [data]

            def update(self, data):
                self.data.append(data)

            def _pp_known(self):
                parts = [settled(d) for d in self.data]
                if all(isinstance(d, (bytes, bytearray)) and "‹".encode() not in d and not isinstance(d, Packed) for d in parts):
                    return getattr(hashlib, name)(b"".join(parts))
                if any(not isinstance(d, (bytes, bytearray, Probe, Fake)) for d in parts):
                    world.vague = True  # 要的是字节，探查时给成了别的
                return None

            def hexdigest(self):
                known = self._pp_known()
                return known.hexdigest() if known else murky(f"{name}({'+'.join(short(d.decode('utf-8', 'replace') if isinstance(d, bytes) else d) for d in self.data if not isinstance(d, (bytes, str)) or d)})")

            def digest(self):
                known = self._pp_known()
                return known.digest() if known else Packed(str(self.hexdigest()).encode())

        return Hash

    def packed(name):
        """base64编码从不出错。内容是真的字节就真的编，不知道内容时写成b64encode(内容)，和上面的摘要一个写法。"""
        def run(data, *_):
            real = settled(data)
            if isinstance(real, (bytes, bytearray)) and "‹".encode() not in real and not isinstance(real, Packed):
                return getattr(base64, name)(real)
            return Packed(f"{name}({real.decode('utf-8', 'replace') if isinstance(real, (bytes, bytearray)) else short(data)})".encode())

        return run

    def pure(function, label):
        def run(*args, **kwargs):
            if any(isinstance(a, Fake) or (isinstance(a, Probe) and a._pp_value is _MISSING) for a in args):
                path = f"{label}({', '.join(short(a) for a in args)})"
                leaf = label.rpartition(".")[2]
                if isinstance(world, Stage) and not world.quiet and (leaf in {"findall", "finditer", "split"} or leaf in {"match", "search", "fullmatch"} and not world.told_of(path)):
                    world.vague = True  # 不知道是什么样的文字、什么样的正则，匹配不匹配说不准
                return world.get(path)
            return function(*(settled(a) for a in args), **kwargs)

        return run

    def totting(name):
        """一组数的平均、标准差。数都知道就真的算出来，不能随口给一个。"""
        def run(data, *args, **kwargs):
            items = [*data]
            if any(isinstance(x, Fake) or isinstance(x, Probe) and x._pp_value is _MISSING for x in (*items, *args)):
                return world.get(f"statistics.{name}({short(items)})")
            return getattr(statistics, name)([_raw(settled(x)) for x in items], *(_raw(settled(a)) for a in args), **kwargs)

        return run

    def seek(name):
        """对着来自输入的文字用正则时，反推什么样的文字才匹配。"""
        usual = pure(getattr(re, name), f"re.{name}")

        def run(pattern, *args, **kwargs):
            if isinstance(pattern, Regex):
                pattern, kwargs = pattern.pattern, {**kwargs, "flags": pattern.flags}
            where = 1 if name == "sub" else 0
            if len(args) > where and isinstance(args[where], TStr) and args[where]._pp_path and isinstance(pattern, str):
                return search_text(name, pattern, args, kwargs, kwargs.get("flags", 0))
            return usual(pattern, *args, **kwargs)

        return run

    def wearing(old, *args, **kwargs):
        """装饰替身函数时，只把名字抄过来。"""
        if not isinstance(old, (Probe, Fake)):
            return functools.wraps(old, *args, **kwargs)

        def keep(new):
            if isinstance(new, types.FunctionType) and vars(old)["_pp_path"].isidentifier():
                new.__name__ = vars(old)["_pp_path"]
            return new

        return keep

    def passthrough(*args, **kwargs):
        if len(args) == 1 and callable(args[0]) and not kwargs and not isinstance(args[0], (Probe, Fake)):
            return functools.lru_cache(maxsize=None)(args[0])
        return lambda fn: functools.lru_cache(maxsize=None)(fn)

    re_names = "match search fullmatch findall finditer sub split compile escape".split()
    tools = {n: pure(getattr(re, n), f"re.{n}") for n in re_names}
    if isinstance(world, World):
        tools.update({n: seek(n) for n in re_names if n not in {"compile", "escape"}}, compile=lambda pattern, flags=0: Regex(pattern, flags, seek) if isinstance(pattern, str) else pattern)
    flags = {n: getattr(re, n) for n in "IGNORECASE I MULTILINE M DOTALL S VERBOSE X".split()}
    return {
        **static_facades(),
        "sys": Namespace("sys", exit=leaving(world, "sys.exit")),
        "json": Namespace("json", dumps=dumps, loads=loads, JSONDecodeError=json.JSONDecodeError, **({"decoder": Namespace("json.decoder", JSONDecodeError=json.JSONDecodeError)} if MODE["live"] else {}),
                          dump=lambda value, file, **options: file.write(dumps(value, **options)), load=lambda file, **_: loads(file.read())),
        "re": Namespace("re", **tools, **flags),
        "time": Namespace("time", time=lambda: _tfloat(world.clock, SAY["now"], world), monotonic=lambda: _tfloat(world.clock, SAY["now"], world),
                          perf_counter=lambda: _tfloat(world.clock, SAY["now"], world), sleep=runtime.sleep,
                          strftime=strftime),
        "asyncio": Namespace("asyncio", sleep=asleep, gather=gather, wait_for=wait_for, create_task=create_task, ensure_future=create_task,
                             TimeoutError=TimeoutError, CancelledError=make_class("asyncio.CancelledError"), Lock=lambda: Probe("lock", world),
                             Semaphore=getattr(runtime, "semaphore", None), Queue=lambda *a: Probe("queue", world),
                             Event=lambda: Probe("event", world), run=drive),
        "collections": Namespace("collections", defaultdict=collections.defaultdict, Counter=collections.Counter, deque=collections.deque,
                                 OrderedDict=collections.OrderedDict, namedtuple=collections.namedtuple),
        "functools": Namespace("functools", partial=functools.partial, reduce=functools.reduce, wraps=wearing, update_wrapper=lambda new, old, *_, **__: wearing(old)(new),
                               lru_cache=passthrough, cache=passthrough, cached_property=functools.cached_property, total_ordering=functools.total_ordering, cmp_to_key=functools.cmp_to_key),
        "random": chances,
        "statistics": Namespace("statistics", StatisticsError=statistics.StatisticsError, **{n: totting(n) for n in (
            "mean", "fmean", "median", "median_low", "median_high", "mode", "stdev", "pstdev", "variance", "pvariance")}),
        "uuid": Namespace("uuid", uuid4=uuid4, uuid1=uuid4),
        "base64": Namespace("base64", **{n: packed(n) for n in ("b64encode", "urlsafe_b64encode", "standard_b64encode")},
                            **{n: pure(getattr(base64, n), f"base64.{n}") for n in ("b64decode", "urlsafe_b64decode", "standard_b64decode")}),
        "hashlib": Namespace("hashlib", **{name: digest(name) for name in ("md5", "sha1", "sha224", "sha256", "sha384", "sha512", "sha3_256", "blake2b", "blake2s")}),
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


class Late(Exception):
    """超时了，可看不出抛出的是哪一种错。"""


Late.__name__ = "‹超时›"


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
        EXCEPTION_CLASSES[leaf] = type(leaf, (Exception,), {"__init__": _error_made, "__getattr__": _error_detail})
    return EXCEPTION_CLASSES[leaf]


def _error_made(self, *args, **details):
    """第三方的异常常按名字传内容，例如HTTPException(status_code=404, detail="...")。收下来，之后读得到。"""
    Exception.__init__(self, *args, *details.values())
    vars(self).update(details)


def _error_detail(self, name):
    """异常上附带的内容，例如error.response.status_code，和别的外部取值一样由情形决定。"""
    world = vars(self).get("_pp_world")
    if world is None or name.startswith("_"):
        raise AttributeError(name)
    return world.get(f"{_kind_name(self)}.{name}")


def make_exception(name, world):
    error = _exception(name, world)
    if isinstance(world, Stage):
        world.known[id(error)] = error  # 情形里安排好的，不用再查是谁引起的
    return error


def _exception(name, world):
    kind = world.classes.get(name) or make_class(name)
    if name in {"asyncio.CancelledError", "CancelledError"} and isinstance(world, Stage):
        kind = __import__("asyncio").CancelledError
    fail = murky(f"‹{SAY['fail']}›")  # 真的报错时写的是什么，这里不知道
    if kind is json.JSONDecodeError:
        error = kind(fail, "x", 0)
        error.args = (fail,)
        return error
    if kind is UnicodeDecodeError:
        return kind("utf-8", b"\xff", 0, 1, fail)
    if kind is UnicodeEncodeError:
        return kind("utf-8", chr(0xD800), 0, 1, fail)
    try:
        error = kind(fail)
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
    if not _SAFE:
        _SAFE.update({n: getattr(builtins, n) for n in SAFE_NAMES})
        _SAFE.update({n: v for n, v in vars(builtins).items() if isinstance(v, type) and issubclass(v, BaseException)
                      and n not in {"GeneratorExit", "BaseException"}})
    names = dict(_SAFE)
    names.update(isinstance=_isinstance, issubclass=lambda a, b: False, type=_type, getattr=_getattr, hasattr=_hasattr, setattr=_setattr,
                 len=runtime.len_, range=runtime.range_, print=runtime.print_, NotImplemented=NotImplemented, Ellipsis=Ellipsis, BaseException=Exception,
                 __build_class__=builtins.__build_class__, __name__="module", open=Probe("open", world), input=Probe("input", world),
                 exit=leaving(world, "exit"), quit=leaving(world, "quit"))
    return names


# ---------- 源码检查与插桩 ----------


def fence(tree, entry):
    """当场核对时先收拾一遍：x.__class__和type(x)是一回事；别的函数里有不能执行的写法，只把那一个换成“走到这里就不下结论”。要核对的那个函数不动，照旧由check拒绝。"""
    class Plain(ast.NodeTransformer):
        def visit_Attribute(self, node):
            self.generic_visit(node)
            if node.attr == "__new__" and isinstance(node.ctx, ast.Load) and _spelt(node.value.func if isinstance(node.value, ast.Call) else node.value) in {"super", "object"}:
                return ast.copy_location(ast.Name("_pp_new", ast.Load()), node)  # 单例常这样写。造出来的就是一个还没填东西的对象
            if node.attr != "__class__" or not isinstance(node.ctx, ast.Load):
                return node
            return ast.copy_location(ast.Call(ast.copy_location(ast.Name("type", ast.Load()), node), [node.value], []), node)

        def visit_Name(self, node):  # 模块开头那段说明没有带进来，当成外部的东西，用到时会写进情形
            return ast.copy_location(ast.Name("module" + node.id[1:-2], node.ctx), node) if node.id in {"__doc__", "__package__"} else node

    Plain().visit(tree)
    inside = {n for n in (*dir(builtins), *dir(type), *dir(object)) if n.startswith("__")} | {"__builtins__", "__class__", "__dict__", "__globals__", "__closure__", "__code__", "__annotations__"}
    ABOUT.update({a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom) for a in n.names if re.fullmatch(r"__\w+__", a.asname or a.name)} - inside)
    ABOUT.update({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and re.fullmatch(r"__\w+__", n.id)} - inside)  # from pkg import __website__，只是一个普通的名字
    owner, _, leaf = entry.rpartition(".")
    for home in (tree, *(n for n in tree.body if isinstance(n, ast.ClassDef))):
        for fn in home.body:
            if not isinstance(fn, DEFS) or fn.name == leaf and getattr(home, "name", "") == owner:
                continue
            try:
                check(ast.Module([*fn.body], []))
            except Unsupported:
                fn.body = [ast.copy_location(line, fn.body[0]) for line in ast.parse("_pp_covered()").body]
                for n in ast.walk(fn.body[0]):
                    ast.copy_location(n, fn)
                fn._pp_shut = True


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
            if node.id.startswith("_pp_") and not (MODE["live"] and node.id in {"_pp_covered", "_pp_new"}) or (node.id.startswith("__") and node.id.endswith("__") and node.id not in HARMLESS and not (MODE["live"] and node.id in ABOUT)):
                raise Unsupported("special", node.lineno, node.id)
            if node.id in {"eval", "exec", "compile", "globals", "locals", "vars", "breakpoint", "__import__", "memoryview"} and isinstance(node.ctx, ast.Load):
                raise Unsupported("dynamic", node.lineno, node.id)


OF_DICTS = {*dir(dict), "most_common", "elements", "subtract", "total", "move_to_end"}


def mark_modules(tree):
    """import进来的模块，用到它的地方都记上。"""
    names = {a.asname or a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names -= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)} | {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in names:
            node._pp_module = True
    tree._pp_foreign = set(MODE.get("foreign", ()))  # 改动版删掉了那句r.setex(…)，r也还是原来那个东西
    for made in (n for n in ast.walk(tree) if isinstance(n, DEFS)):  # 同一个函数里还对它调用过字典没有的方法：r.get(键)之后又r.setex(…)，它就不是字典
        inside = [*ast.walk(made)]
        often = Counter(n.id for n in inside if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load))
        odd = {ast.unparse(n.func.value) for n in inside if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr not in OF_DICTS}
        tree._pp_foreign |= {(made.name, name) for name in odd if often[_root(name)] < 2}
        for node in inside:
            if isinstance(node, (ast.Name, ast.Attribute)) and (made.name, ast.unparse(node)) in tree._pp_foreign:
                node._pp_module = True
    return tree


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
    if getattr(owner, "_pp_module", False):  # requests.get(url)是发请求，模块不是字典
        return False
    name = owner.attr if isinstance(owner, ast.Attribute) else owner.id if isinstance(owner, ast.Name) else ""
    return not is_service(name)


class Thrown(ast.NodeTransformer):
    """raise not_found("...")：异常是别处的函数做出来的，是哪一种这里看不到，照样抛出去，名字就写它是谁给的。"""

    def visit_Raise(self, node):
        self.generic_visit(node)
        if isinstance(node.exc, ast.Call):
            node.exc = ast.copy_location(ast.Call(ast.copy_location(ast.Name("_pp_thrown", ast.Load()), node.exc), [node.exc], []), node.exc)
        return node


def thrown(value):
    if isinstance(value, Fake) and value._pp_path.endswith(")"):
        made = type(_plain(value._pp_path), (Exception,), {"__module__": "builtins"})()
        value._pp_stage.threw.append(made)
        return made
    return value


class Upward(ast.NodeTransformer):
    """super().dropEvent(event)：上一级是从别处来的类，里面怎么写的看不到，当成一次外部调用。"""

    def visit_Attribute(self, node):
        self.generic_visit(node)
        if not (isinstance(node.ctx, ast.Load) and isinstance(node.value, ast.Call) and _dotted(node.value.func) == "super") or node.attr.startswith("__"):
            return node
        return ast.copy_location(ast.Call(ast.copy_location(ast.Name("_pp_upper", ast.Load()), node), [node.value, ast.copy_location(ast.Constant(node.attr), node)], []), node)


def kind_of(make):
    """Cache.objects、Model.query这些是从上一级类来的，类里面没写，当成外部的东西。"""
    class Kind(type):
        def __getattr__(cls, name):
            if name.startswith("_"):
                raise AttributeError(name)
            return make(f"{cls.__name__}.{name}")

    return Kind


def upper(make):
    return lambda above, name: getattr(above, name) if hasattr(above, name) else make(f"super().{name}")


class Handlers(ast.NodeTransformer):
    """except:和except BaseException不许接住执行器自己的停止信号，拼出来的句子记得里面有没说清的东西，其余照旧。casts是typing.cast在代码里的叫法。"""

    def __init__(self, casts=()):
        self.casts = casts

    def _murky(self, node):
        return ast.copy_location(ast.Call(func=ast.Name(id="_pp_murky", ctx=ast.Load()), args=[node], keywords=[]), node)

    def visit_JoinedStr(self, node):
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                part.value = self.visit(part.value)  # 格式那一截也是同一种节点，不能动
        return self._murky(node) if any(isinstance(part, ast.FormattedValue) for part in node.values) else node

    def visit_Match(self, node):
        self.generic_visit(node)
        if any(isinstance(p, (ast.MatchMapping, ast.MatchSequence, ast.MatchClass)) for case in node.cases for p in ast.walk(case.pattern)):
            node.subject = ast.copy_location(ast.Call(func=ast.Name(id="_pp_sifted", ctx=ast.Load()), args=[node.subject], keywords=[]), node.subject)
        return node

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return self._murky(node) if isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str) else node

    def _sieve(self, node):
        """where(User.id == uid)里写的是查询条件，不是真的在比。替身比出来的真假没有意义，两边算过以后只留下左边那一列。"""
        if isinstance(node, (ast.Tuple, ast.List)):
            node.elts = [self._sieve(part) for part in node.elts]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitAnd, ast.BitOr)) or isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
            both = [node.left, node.right] if isinstance(node, ast.BinOp) else [node.left, node.comparators[0]]
            if isinstance(node, ast.BinOp):
                both = [self._sieve(part) for part in both]
            sides = [ast.Lambda(args=ast.arguments(posonlyargs=[], args=[ast.arg(arg="a"), ast.arg(arg="b")], kwonlyargs=[], kw_defaults=[], defaults=[]),
                                body=ast.BinOp(ast.Name(id="a", ctx=ast.Load()), node.op, ast.Name(id="b", ctx=ast.Load())) if isinstance(node, ast.BinOp) else ast.Compare(ast.Name(id="a", ctx=ast.Load()), node.ops, [ast.Name(id="b", ctx=ast.Load())]))]
            return ast.copy_location(ast.Call(func=ast.Name(id="_pp_sieve", ctx=ast.Load()), args=[*both, *sides], keywords=[]), node)
        return node

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"where", "filter", "having", "join", "outerjoin", "on", "when", "any", "has"} or _dotted(node).rpartition(".")[2] in {"and_", "or_", "not_"}:
            node.args = [self._sieve(part) for part in node.args]
        if _dotted(node) in self.casts and len(node.args) == 2 and not node.keywords:
            node.args[0] = ast.copy_location(ast.Constant(None), node.args[0])  # cast(Sequence[Tag], x)只是说给类型检查器听的
        self.generic_visit(node)
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in {"startswith", "endswith", "removeprefix", "removesuffix", "partition", "rpartition", "find", "index", "count", "split"}:
            node.args = [a if isinstance(a, (ast.Constant, ast.Starred)) else ast.copy_location(ast.Call(func=ast.Name(id="_pp_spelled", ctx=ast.Load()), args=[a], keywords=[]), a) for a in node.args]
        return self._murky(node) if isinstance(func, ast.Attribute) and func.attr in {"format", "join"} and isinstance(func.value, ast.Constant) and isinstance(func.value.value, str) else node

    def visit_ExceptHandler(self, node):
        self.generic_visit(node)
        if node.type is None or isinstance(node.type, ast.Name) and node.type.id == "BaseException":
            node.type = ast.copy_location(ast.Name(id="_pp_any", ctx=ast.Load()), node)
        return node


def covered():
    if isinstance(MODE.get("world"), Stage):
        MODE["world"].vague = True


def sieve(left, right, really):
    column = next((side for side in (left, right) if isinstance(side, (Probe, Fake)) and not str(side._pp_path).isidentifier()), None)
    return really(left, right) if column is None else column


def _flag(word):
    """名字像一个开关：is_admin、enabled、isError。"""
    return FLAG.search(re.sub(r"(?<=[a-z])(?=[A-Z])", "_", word).strip("_").lower())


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
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "bool" and len(node.args) == 1 and isinstance(node.args[0], (ast.Attribute, ast.Call, ast.Subscript)):
            collect(node.args[0])  # bool(res.isError)只看真假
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
        if _flag(word) and uses.get(ast.dump(call), 0) == tested.count(ast.dump(node)):
            found.add(key)
    return found


def switches(tree):
    """直接拿来判断真假、或者交给sorted这类内置函数当开关的名字：if vip、not strict、a and dry_run、sorted(rows, reverse=desc)。"""
    found, stack = set(), []
    helpers = {n.name: [a.arg for a in (*n.args.posonlyargs, *n.args.args) if a.arg not in {"self", "cls"}] for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    handed = [(names[i] if i < len(names) else "", v) for c in ast.walk(tree) if isinstance(c, ast.Call) and (names := helpers.get(_tail(c.func), ())) for i, v in enumerate(c.args)]
    handed += [(k.arg, k.value) for c in ast.walk(tree) if isinstance(c, ast.Call) and _tail(c.func) in helpers for k in c.keywords]
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
            stack.append(node.test)
        elif isinstance(node, ast.comprehension):
            stack += node.ifs
        elif isinstance(node, ast.BoolOp):
            stack += node.values
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            stack.append(node.operand)
        elif isinstance(node, ast.Compare) and any(isinstance(c, ast.Constant) and isinstance(c.value, bool) for c in node.comparators):
            stack.append(node.left)
        elif isinstance(node, ast.Call) and (_tail(node.func) == "sort" or isinstance(node.func, ast.Name) and hasattr(builtins, node.func.id)):
            stack += [k.value for k in node.keywords]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.Name, ast.Attribute)) and _tail(node) not in found:
            found.add(_tail(node))
            stack += [v for name, v in handed if name == _tail(node)]  # 小函数拿它做判断，传进去的那个也算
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
        elif isinstance(node, ast.For):
            self._rows(node)
            ast.fix_missing_locations(node)
        return node

    def _rows(self, node):
        """for 甲, 乙, 丙 in …：每一项都要能拆成这么多份。"""
        if isinstance(node.target, (ast.Tuple, ast.List)) and not any(isinstance(n, ast.Starred) for n in node.target.elts):
            node.iter = self._call("_pp_rows", node.iter, ast.Constant(value=len(node.target.elts)))

    def visit_comprehension(self, node):
        self.generic_visit(node)
        if node.is_async:
            node.iter = self._call("_pp_each", node.iter)
        else:
            self._rows(node)
        return node

    visit_For = visit_AsyncFor = visit_While = _loop


STANDARD = frozenset("asyncio base64 bisect collections contextlib copy dataclasses functools hashlib heapq itertools json math operator random re string sys time uuid".split())
BORROWED = {"defaultdict": "collections", "deque": "collections", "Counter": "collections", "OrderedDict": "collections", "deepcopy": "copy", "timedelta": "datetime",
            "timezone": "datetime", "datetime": "datetime", "partial": "functools", "lru_cache": "functools", "uuid4": "uuid", "dataclass": "dataclasses"}
KEEP_DECORATORS = {"staticmethod", "classmethod", "property", "dataclass", "dataclasses.dataclass", "lru_cache", "functools.lru_cache",
                   "cache", "functools.cache", "functools.cached_property", "cached_property", "total_ordering", "functools.total_ordering", "contextmanager", "asynccontextmanager", "contextlib.contextmanager", "contextlib.asynccontextmanager"}
DECORATOR = {"decorator", "decorator.decorator"}
REGISTERS = re.compile(  # 只是把函数登记到别处，或者只给检查类型的工具看，直接调用时还是原来那个函数
    r"(?:.+\.)?(?:get|post|put|patch|delete|head|options|route|api_route|websocket|websocket_route|middleware|exception_handler|errorhandler|before_request|after_request|teardown\w*|context_processor|"
    r"tool|resource|prompt|agent|function_tool|kernel_function|on|on_(?!exception|predicate)\w+|event|listens?_for|listener|listen|subscribe|subscriber|consumer|hook\w*|register\w*|receiver|handler|handle|\w+_handler|connect|"
    r"override|overload|final|deprecated|runtime_checkable|no_type_check|typechecked|beartype|validator|field_validator|model_validator|root_validator|validates|field_serializer|"
    r"model_serializer|computed_field|validate_call|validate_arguments|fixture|parametrize|scheduled_job|display|action|template_filter|template_global|filter|simple_tag)")
WIRED = {"Depends", "Security", "Query", "Header", "Cookie", "Path", "Body", "Form", "File"}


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


def reads(tree):
    """代码自己看过的名字。只是原样往下传的*args、**kwargs不算。"""
    passed = {id(a.value) for n in ast.walk(tree) if isinstance(n, ast.Call) for a in (*n.args, *n.keywords) if isinstance(a, ast.Starred) or isinstance(a, ast.keyword) and a.arg is None}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in passed}


def unpacked(tree):
    """User(**row)、Color(*values)：把外面来的一整包内容交给一个类，是哪几行上的哪个类。内容合不合要求由那个类说了算，这里看不到。内容是自己写出来的，或者只是往下传的，不算。Path(*parts)收几项都行。"""
    nodes, mine = list(ast.walk(tree)), {}
    for n in nodes:
        for target, value in assigned(n) if isinstance(n, (ast.Assign, ast.AnnAssign)) else ():
            mine[target.id] = mine.get(target.id, True) and (isinstance(value, (ast.Dict, ast.DictComp, ast.List, ast.Tuple)) or isinstance(value, ast.Call) and _tail(value.func) == "dict")
        for extra in (n.vararg, n.kwarg) if isinstance(n, ast.arguments) else ():
            if extra:
                mine.setdefault(extra.arg, True)
    return {(line, _tail(n.func)) for n in nodes if isinstance(n, ast.Call) and _tail(n.func)[:1].isupper() and _tail(n.func) not in {"Path", "PurePath"}
            for value in (*(k.value for k in n.keywords if k.arg is None), *(a.value for a in n.args if isinstance(a, ast.Starred)))
            if not isinstance(value, (ast.Dict, ast.DictComp, ast.List, ast.Tuple)) and not mine.get(getattr(value, "id", "")) for line in range(n.lineno, n.end_lineno + 1)}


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


STUDENT = "<学生代码>"
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def makers(tree):
    """返回自己里面另写的一个小函数的那些函数：装饰器、装饰器工厂、闭包。键是全名，值是它装饰的那个参数，没有装饰谁就是空串。"""
    found = {}

    def scope(node):
        """函数自己这一层的内容，里面另写的函数只算名字不往里看。"""
        waiting = list(node.body)
        while waiting:
            n = waiting.pop()
            yield n
            if not isinstance(n, (*DEFS, ast.ClassDef, ast.Lambda)):
                waiting.extend(ast.iter_child_nodes(n))

    def visit(node, prefix):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, ast.ClassDef):
                visit(n, f"{prefix}{n.name}.")
            elif isinstance(n, DEFS):
                here = list(scope(n))
                inside = {x.name for x in here if isinstance(x, DEFS)}
                given = [x.value for x in here if isinstance(x, ast.Return) and x.value is not None]
                if any(_dotted(d) in DECORATOR for d in n.decorator_list) and n.args.args:
                    found["~" + prefix + n.name] = n.args.args[0].arg  # decorator这个库的写法：第一个参数就是被装饰的函数
                if isinstance(n, ast.FunctionDef) and any(isinstance(v, ast.Lambda) or isinstance(v, (ast.Name, ast.Call, ast.IfExp)) and any(isinstance(x, ast.Name) and x.id in inside for x in ast.walk(v)) for v in given):
                    found[prefix + n.name] = wears(n)
                visit(n, f"{prefix}{n.name}.<locals>.")
            else:
                visit(n, prefix)

    def wears(node):
        """装饰的是哪个参数：里面的小函数会调用它，或者拿它去wraps。"""
        params = [a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)]
        used = {n.func.id for sub in ast.walk(node) if sub is not node and isinstance(sub, (*DEFS, ast.Lambda)) for n in ast.walk(sub) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        used |= {a.id for n in ast.walk(node) if isinstance(n, ast.Call) and _dotted(n.func).endswith(("wraps", "update_wrapper")) for a in n.args if isinstance(a, ast.Name)}
        return next((p for p in params if p in used), "")

    visit(tree, "")
    return found


def assigned(node):
    """顶层赋值里的(名字, 值)。A = B = 1和A, B = 1, 2都逐个列出，拆不开的不列。"""
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    if node.value is None:
        return []
    if len(targets) == 1 and isinstance(targets[0], (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)) and len(targets[0].elts) == len(node.value.elts):
        return [(t, v) for t, v in zip(targets[0].elts, node.value.elts, strict=True) if isinstance(t, ast.Name)]
    return [(t, copy.deepcopy(node.value) if i else node.value) for i, t in enumerate(targets) if isinstance(t, ast.Name)]


ABOUT = {"__title__", "__license__", "__copyright__", "__email__", "__description__", "__url__", "__maintainer__", "__status__", "__date__", "__credits__"}  # 只是包自己的说明
HARMLESS = {"__name__", "__file__", "__all__", "__version__", "__author__", "__tablename__", "__table_args__", "__mapper_args__", "__abstract__", "__slots__", "__match_args__"}


def unbound(tree):
    """写在类里、不带self也没有标@staticmethod的函数，是用类名直接调的：Case.to_camel(text)。照静态方法对待，不然对象会被当成第一个参数。"""
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)]
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for fn in (n for n in cls.body if isinstance(n, DEFS) and not n.name.startswith("__")):
            args = [*fn.args.posonlyargs, *fn.args.args]
            if fn.args.vararg and not args or args and args[0].arg in {"self", "cls", "mcs", "this", "_"} or {_tail(d) for d in fn.decorator_list} & {"staticmethod", "classmethod", "property"}:
                continue
            direct = any(c.func.attr == fn.name and c.func.value.id == cls.name and not (c.args and _spelt(c.args[0]) in {"self", "cls"}) for c in calls)
            if not args or direct or isinstance(args[0].annotation, ast.Name) and args[0].annotation.id in {"str", "int", "float", "bool", "bytes", "list", "dict"}:
                fn.decorator_list = [*fn.decorator_list, ast.copy_location(ast.Name("staticmethod", ast.Load()), fn)]


def housed(tree, entry):
    """对象自己的哪些容器里，放的是同一份代码里另一个类的实例：self._nodes[key] = Node(key)。这些实例是由别的方法一起维护的。"""
    kinds = {n.name for n in tree.body if isinstance(n, ast.ClassDef) and not any(_dotted(b).endswith(("Enum", "Error", "Exception")) for b in n.bases)}
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == entry.rpartition(".")[0]), None)
    if cls is None:
        return frozenset()
    nodes = list(ast.walk(cls))
    made = {t.id for n in nodes if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and _tail(n.value.func) in kinds for t in n.targets if isinstance(t, ast.Name)}

    def own(node):
        return isinstance(node, ast.Call) and _tail(node.func) in kinds or isinstance(node, ast.Name) and node.id in made

    def said(note):
        """标注里写着放的就是它的实例。Callable[[Event], None]放的是函数，type[Event]放的是类，不算。"""
        if isinstance(note, ast.Subscript) and _tail(note.value) in {"Callable", "type", "Type", "Awaitable", "Coroutine"}:
            return False
        return isinstance(note, ast.Name) and note.id in kinds or any(map(said, ast.iter_child_nodes(note)))

    out = set()
    for n in nodes:
        if isinstance(n, ast.Assign) and own(n.value):
            out |= {_spelt(t.value) for t in n.targets if isinstance(t, ast.Subscript)}
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in {"append", "appendleft", "add", "insert", "setdefault"} and any(map(own, n.args)):
            out.add(_spelt(n.func.value))
        elif isinstance(n, ast.AnnAssign) and said(n.annotation):
            out.add(_spelt(n.target))
    return frozenset(p for p in out if p.startswith("self."))


def with_default(tree):
    """os.getenv(名字, 后备)和os.environ.get(名字, 后备)是一回事：没设这个环境变量时给的是后备，不是None。"""
    systems = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == "os"}
    direct = [(n, a) for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "os" for a in n.names if a.name == "getenv"]
    short = {a.asname or a.name for _, a in direct}
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and 1 <= len(n.args) + len(n.keywords) <= 2 and _spelt(n.func) in {*(f"{name}.getenv" for name in systems), *short}]
    mixed = any(len(n.args) + len(n.keywords) == 2 for n in calls) or any(isinstance(n, ast.Attribute) and n.attr == "environ" or isinstance(n, ast.Name) and n.id == "environ" for n in ast.walk(tree))
    for node in calls:
        if mixed or not node.args or isinstance(node.args[0], ast.Constant):  # 只有一处getenv(name)、名字又是传进来的，照原来的写法说
            spelt = _spelt(node.func)
            box = ast.Name("environ", ast.Load()) if spelt in short else ast.Attribute(node.func.value, "environ", ast.Load())
            node.func = ast.copy_location(ast.Attribute(ast.copy_location(box, node.func), "get", ast.Load()), node.func)
            node.args, node.keywords = [*node.args, *(k.value for k in node.keywords)], []
    for home, name in direct:
        if not any(a.name == "environ" and not a.asname for a in home.names):
            home.names = [*(a for a in home.names if a is not name), ast.alias("environ")]


OUTPUT = re.compile(r"(?:\brun\(…?\)\.(?:stdout|stderr)|\bcheck_output\(…?\)|\bPopen\(…?\)\.communicate\(\)\[[01]\])$")  # 子进程打印出来的内容


def raw_output(tree):
    """开子进程的地方都没写要文字，拿回来的就是字节。"""
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _tail(n.func) in {"run", "check_output", "Popen"} and _root(_spelt(n.func) or "") in {"subprocess", "run", "check_output", "Popen"}]
    return bool(calls) and not any(k.arg in {None, "text", "universal_newlines", "encoding", "errors"} for c in calls for k in c.keywords)


def _raw_text(program, path, spec):
    """没写text=True，子进程的输出是字节。情形里照旧写成文字，交给代码时才转。"""
    return program.raw_out and type(_raw(spec["v"])) is str and bool(OUTPUT.search(_plain(path))) and program.homes.get(_root(path)) == "subprocess"


def compares_none(tree):
    """哪些调用的结果，代码里专门比过是不是None。"""
    names, found = set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Compare) and any(isinstance(x, ast.Constant) and x.value is None for x in n.comparators):
            names |= {_spelt(x) for x in ast.walk(n.left) if isinstance(x, (ast.Name, ast.Attribute))}
            found |= {_tail(x.func) for x in ast.walk(n.left) if isinstance(x, ast.Call)}
    for n in ast.walk(tree):
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and n.value is not None and names & {_spelt(t) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])}:
            found |= {_tail(x.func) for x in ast.walk(n.value) if isinstance(x, ast.Call)}
    return frozenset(found)


def toggles(tree):
    """命令行里写明只有开和关的选项：add_argument("--fix", action="store_true")。没写这个选项时是False，不是None。"""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _tail(node.func) == "add_argument" and any(k.arg == "action" and isinstance(k.value, ast.Constant) and k.value.value in {"store_true", "store_false"} for k in node.keywords):
            names = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            named = next((k.value.value for k in node.keywords if k.arg == "dest" and isinstance(k.value, ast.Constant)), None)
            found |= {named or next((n for n in names if n.startswith("--")), names[0] if names else "").lstrip("-").replace("-", "_")}
    return frozenset(found - {""})


def from_environment(tree):
    """只由环境变量算出来的常量，例如LIMIT = int(os.environ.get("LIMIT", "100"))。它是多少全看环境变量，不能另外再安排一个数。"""
    return frozenset(n.targets[0].id for n in tree.body if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
                     and any(isinstance(x, ast.Attribute) and x.attr in {"environ", "getenv"} for x in ast.walk(n.value))
                     and {x.id for x in ast.walk(n.value) if isinstance(x, ast.Name)} <= {"os", "int", "float", "str", "bool"})


class Program:
    """一个版本的源码。编译一次，按场景反复建立全新的命名空间来运行。"""

    follows = False  # 是不是照着原来的代码改出来的一版。以为设了超时的那一版，超时抛出的就是TimeoutError

    def __init__(self, source, entry):
        tree = ast.parse(source)
        if MODE["live"]:
            fence(tree, entry)
        check(tree)
        self.tree = tree
        unbound(tree)
        with_default(tree)
        self.foreign = mark_modules(tree)._pp_foreign
        self.source = source
        self.entry, self.housed = entry, housed(tree, entry)
        self.exceptions, self.derived, self.toggles = exception_names(tree), from_environment(tree), toggles(tree)
        self.raw_out, self.nullable = raw_output(tree), compares_none(tree)
        self.kin = frozenset(a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level for a in n.names)
        self.skipped, self.bare, self.unfilled = [], [], set()  # unfilled：由框架从请求里取、没带时是None的参数
        self.near = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        self.recurs = any(isinstance(n, ast.Call) and _spelt(n.func) in {d.name, "self." + d.name} for d in ast.walk(tree) if isinstance(d, DEFS) for n in ast.walk(d))
        self.imports = []
        self.units, self.built = [], {}  # built：每个类在定义的时候就要用到哪些名字
        self.modules = set()
        self.awaited, self.plainly, self.entered, self.streams = waits(tree)
        self.patient = tree._pp_awaited
        self.raises = {line for n in ast.walk(tree) if isinstance(n, ast.Raise) for line in range(n.lineno, n.end_lineno + 1)}
        self.opened = {_tail(i.context_expr.func) for n in ast.walk(tree) if isinstance(n, ast.With) for i in n.items if isinstance(i.context_expr, ast.Call)}
        self.asks = asked_only(tree)
        self.switches = switches(tree)
        self.habits = habits(tree, entry)
        self.casts = {(a.asname or a.name) + ("" if isinstance(n, ast.ImportFrom) else ".cast") for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names
                      if (n.module == "typing" and a.name == "cast" if isinstance(n, ast.ImportFrom) else a.name == "typing")}
        self.brought = {a.asname or a.name for n in tree.body if isinstance(n, ast.ImportFrom) for a in n.names}  # 从别处导入的名字
        self.homes = {a.asname or a.name.split(".")[0]: (n.module or "" if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
                      for n in ast.walk(tree) if isinstance(n, ast.Import) or isinstance(n, ast.ImportFrom) and not n.level for a in n.names}  # 每个导入的名字来自哪个库
        self.late = (self.homes, tuple(dict.fromkeys(_dotted(p) for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.type is not None for p in (n.type.elts if isinstance(n.type, ast.Tuple) else [n.type]))),
                     {a.asname for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names if a.asname not in (None, a.name)})
        self.origins, self.guards = origins(tree, self.homes), guards(tree)
        self.ranks = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Tuple) and (name := _dotted(n.value)) and not any(isinstance(x, ast.Constant) and x.value in (None, ...) for x in n.slice.elts):
                self.ranks[name] = max(self.ranks.get(name, 0), len(n.slice.elts))
        self.widest = 1 + max((n.slice.value for n in ast.walk(tree) if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and type(n.slice.value) is int), default=-1)
        if any(isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Tuple) for n in ast.walk(tree)):
            self.widest = 0  # 一行拆成几个名字的，有几列看名字
        self.loop_clock = "asyncio.get_event_loop().time" if "get_event_loop" in source else "asyncio.get_running_loop().time"
        self.own = {n.id for fn in ast.walk(tree) if isinstance(fn, DEFS) and fn.name == entry.rpartition(".")[2] for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.wanted = {n.id for fn in ast.walk(tree) if isinstance(fn, DEFS) and fn.name == entry.rpartition(".")[2] for n in ast.walk(fn) if isinstance(n, ast.Name)}
        self.registers = any(isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in {"route", "get", "post", "put", "delete", "patch", "command", "add_url_rule", "websocket"}
                             for fn in ast.walk(tree) if isinstance(fn, DEFS) for n in ast.walk(fn) if n is not fn and isinstance(n, DEFS) for d in n.decorator_list)
        self.races = any(isinstance(n, (ast.Name, ast.Attribute)) and _tail(n) in {"wait_for", "wait", "timeout", "timeout_at", "move_on_after", "fail_after", "as_completed"} for n in ast.walk(tree) if not isinstance(n, ast.keyword))  # 外面还有别的期限，要比谁先到
        self.arrays = arrayish(tree, entry, self.homes)
        self.blanks, self.owners = blanks(tree)
        self.makers = makers(tree)  # 装饰器要在去掉之前看
        owner = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == entry.rpartition(".")[0]), tree.body)
        self.coroutines = {n.name for n in owner if isinstance(n, ast.AsyncFunctionDef) and not any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in ast.walk(n))}
        if entry in self.makers:  # 装饰器给回来的是不是要await的，看里面最后被调用的那个
            made = next((n for n in owner if isinstance(n, DEFS) and n.name == entry.rpartition(".")[2]), tree)
            last = [n for n in ast.walk(made) if n is not made and isinstance(n, DEFS) and not any(isinstance(x, DEFS) for x in ast.walk(n) if x is not n)]
            if last and all(isinstance(n, ast.AsyncFunctionDef) for n in last):
                self.coroutines.add(entry.rpartition(".")[2])
        self.looped = needs_loop(tree) and entry.rpartition(".")[2] not in self.coroutines
        self.spreads, self.unpacked, self.reads = spreads(tree), unpacked(tree), reads(tree)
        self.takes = {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
        self.shared = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in {"cls", entry.rpartition(".")[0]}}  # 从类上读的
        self.queues = any(isinstance(n, ast.Attribute) and n.attr in {"popleft", "appendleft"} for n in ast.walk(tree))
        self.paths = {n.target.id for n in tree.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and any(isinstance(x, ast.Name) and x.id == "Path" for x in ast.walk(n.annotation))}
        self._collect(tree.body)
        self._borrow(tree)
        self.stern, self.exact = stern(self.imports), stern(self.imports, EXACT)

    def follow(self, original):
        """改动版去掉了await的调用，仍然是要等待的调用。"""
        self.follows = True
        if (self.wanted - self.own) & original.own - self.takes:  # 改动时把给它赋值的那一处去掉了，名字没了着落
            raise Unsupported("no_scenario")
        self.awaited, self.entered, self.streams = self.awaited | original.awaited, self.entered | original.entered, self.streams | original.streams
        self.plainly, self.asks, self.habits, self.toggles = original.plainly, self.asks | original.asks, original.habits, original.toggles
        self.raw_out, self.nullable, self.kin = original.raw_out, original.nullable, original.kin
        return self

    def refuses(self, error):
        """这个错误是代码自己用raise抛出来的，不是中途碰上的。"""
        at = error.__traceback__
        while at is not None and at.tb_next is not None:
            at = at.tb_next
        return at is not None and at.tb_frame.f_code.co_filename == STUDENT and at.tb_lineno in self.raises

    def awaits(self, name=""):
        """要核对的这个函数，或者同一个对象的另一个方法，是不是要await的。只有这种才说得上几个调用同时进行。"""
        return (name or self.entry.rpartition(".")[2]) in self.coroutines

    def later(self, path):
        """这个外部调用要不要等待。同名方法有的要等有的不用等时，按全名区分。"""
        leaf, name = _leaf(path), _plain(path)
        if leaf not in {a.rpartition(".")[2] for a in self.awaited}:
            return leaf.endswith("]") and _line_now() in self.patient  # for call in calls: create_task(call())，源码里叫call，它是calls[0]
        return name in self.awaited or leaf not in {p.rpartition(".")[2] for p in self.plainly} or name not in self.plainly

    def _collect(self, body):
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                self.imports.append(node)
                self.modules |= {a.name.split(".")[0] for a in node.names} if isinstance(node, ast.Import) else {(node.module or "").split(".")[0]}
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._strip(node)
                if getattr(node, "_pp_gone", False):
                    continue
                if isinstance(node, ast.ClassDef):
                    early = [x for n in node.body for x in ([*n.args.defaults, *filter(None, n.args.kw_defaults), *n.decorator_list] if isinstance(n, DEFS) else [n])]
                    self.built[node.name] = sorted({n.id for x in early for n in ast.walk(x) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} & self.brought)
                plain = self._compile(node, raw=True)
                self.units.append((node.name, self._compile(node), True, plain))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target, value in assigned(node):
                    if isinstance(value, ast.Subscript) and _tail(value.value) in {"Annotated", "Callable", "Awaitable", "Coroutine"}:
                        continue  # 只是给类型起的名字
                    plain_node = ast.copy_location(ast.Assign(targets=[target], value=value), node)
                    plain = self._compile(plain_node, raw=True)
                    self.units.append((target.id, self._compile(plain_node), False, plain))
            elif isinstance(node, (ast.Try, ast.If)):
                self._collect([n for n in node.body if isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef))])

    def _borrow(self, tree):
        """只贴了函数、没带上导入的，标准模块照样给它，不当成外部服务。代码里自己定义过的名字不算。"""
        nodes = list(ast.walk(tree))
        made = {n.id for n in nodes if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)} | {n.arg for n in nodes if isinstance(n, ast.arg)}
        made |= {n.name for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        made |= {(a.asname or a.name).split(".")[0] for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        dotted = {n.value.id for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
        for name in sorted({n.id for n in nodes if isinstance(n, ast.Name)} - made):
            if name in STANDARD and name in dotted:
                self.imports.append(ast.Import([ast.alias(name)]))
                self.modules.add(name)
            elif name in BORROWED:
                whole = name == "datetime" and any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == name and n.attr in {"datetime", "timedelta", "date"} for n in nodes)
                self.imports.append(ast.Import([ast.alias(name)]) if whole else ast.ImportFrom(BORROWED[name], [ast.alias(name)], 0))
                self.modules.add(BORROWED[name])

    def _hoist(self, node):
        """函数里面才写的导入，和写在文件开头的一样对待。原来那一行换成赋值，名字仍然只在函数里有效。"""
        for item in ast.walk(node):
            for part in ("body", "orelse", "finalbody"):
                block = getattr(item, part, None)
                if not isinstance(block, list) or not any(isinstance(line, (ast.Import, ast.ImportFrom)) for line in block):
                    continue
                rows = []
                for line in block:
                    if not isinstance(line, (ast.Import, ast.ImportFrom)):
                        rows.append(line)
                        continue
                    self.modules |= {a.name.split(".")[0] for a in line.names} if isinstance(line, ast.Import) else {(line.module or "").split(".")[0]}
                    for alias in line.names:
                        whole = isinstance(line, ast.Import)
                        shown, hidden = alias.asname or (alias.name.split(".")[0] if whole else alias.name), f"_pp_im{len(self.imports)}"
                        moved = ast.Import([ast.alias(alias.name if alias.asname else shown, hidden)]) if whole else ast.ImportFrom(line.module, [ast.alias(alias.name, hidden)], line.level)
                        moved.shown = shown
                        self.imports.append(moved)
                        rows.append(ast.copy_location(ast.Assign([ast.Name(shown, ast.Store())], ast.Name(hidden, ast.Load())), line))
                setattr(item, part, rows)

    def _plug(self, node):
        """FastAPI的依赖参数由框架传入，不是默认值；Query(20)这样的默认值就是20。"""
        args = node.args
        spots = [*zip(args.args[len(args.args) - len(args.defaults):], args.defaults, strict=True), *((a, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is not None)]
        said = {id(a): d for a, d in spots}
        for arg, given in spots:
            kind = _tail(given.func) if isinstance(given, ast.Call) else ""
            if kind in WIRED:
                first = next((k.value for k in given.keywords if k.arg == "default"), given.args[0] if given.args else None)
                usual = kind not in {"Depends", "Security"} and first is not None and not (isinstance(first, ast.Constant) and first.value is Ellipsis)
                said[id(arg)] = first if usual else None
                if usual and isinstance(first, ast.Constant) and first.value is None:
                    self.unfilled |= {arg.arg} if node.name == self.entry.rpartition(".")[2] else set()
        if any(said[id(a)] is not d for a, d in spots):
            loose = [a for a in args.args if said.get(id(a), 1) is None or id(a) in said]
            args.kwonlyargs = [*loose, *args.kwonlyargs]
            args.args = [a for a in args.args if a not in loose]
            args.defaults, args.kw_defaults = [], [said.get(id(a)) for a in args.kwonlyargs]

    def _model(self, node):
        """要核对的方法属于一个数据模型时，外部基类先放下，按字段补一个构造函数，字段才会跟着情形变。"""
        known = {u[0] for u in self.units} | {"dict", "list", "set", "tuple", "str", "int", "float", "object", "Enum", "IntEnum", "StrEnum", "Protocol", "Generic", "ABC", "TypedDict", "NamedTuple"} | self.exceptions
        outer = [b for b in node.bases if _tail(b.value if isinstance(b, ast.Subscript) else b) not in known and not _dotted(b).endswith(("Error", "Exception"))]
        if not outer:
            return
        node.bases, node.keywords = [b for b in node.bases if b not in outer], []
        node.body = [n for n in node.body if not self._declares(n)] or [ast.Pass()]
        fields = [n for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and _tail(n.annotation.value if isinstance(n.annotation, ast.Subscript) else n.annotation) != "ClassVar"]
        if MODE["live"] and not node.bases:
            node.keywords = [ast.keyword("metaclass", ast.copy_location(ast.Name("_pp_kind", ast.Load()), node))]
        if not fields or any(getattr(n, "name", "") == "__init__" for n in node.body) or any(_dotted(d).endswith("dataclass") for d in node.decorator_list):
            return
        names, usual = [], []
        for f in fields:
            value = f.value
            if isinstance(value, ast.Call):
                value = next((k.value for k in value.keywords if k.arg == "default"), value.args[0] if value.args and _tail(value.func) == "Field" else None)
            names.append(f.target.id)
            usual.append(None if value is None or isinstance(value, ast.Constant) and value.value is Ellipsis else value)
        init = ast.parse("def __init__(self): pass").body[0]
        init.args.kwonlyargs, init.args.kw_defaults = [ast.arg(n) for n in names], usual
        init.body = [ast.parse(f"self.{n} = {n}").body[0] for n in names]
        node.body = [*(n for n in node.body if n not in fields), ast.copy_location(init, node)]

    def _declares(self, node):
        """类里写着match = models.CharField(...)，是在说每个对象都有match这一项。对象上读到的是它自己的值，不是CharField(...)给回来的东西。"""
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)) or node.targets[0].id in self.shared:
            return False
        made = _dotted(node.value.func)
        homes = {a.asname or a.name.split(".")[0]: (n.module or "" if isinstance(n, ast.ImportFrom) else a.name).split(".")[0] for n in self.imports for a in n.names}
        return made.split(".")[0] in homes and homes[made.split(".")[0]] not in sys.stdlib_module_names and _tail(node.value.func)[:1].isupper()

    def _strip(self, node):
        self._hoist(node)
        owner, _, leaf = self.entry.rpartition(".")
        if isinstance(node, ast.ClassDef):
            node.body = [n for n in node.body if not any(t.id == "__slots__" for t, _ in (assigned(n) if isinstance(n, (ast.Assign, ast.AnnAssign)) else ()))] or [ast.Pass()]
            if node.name == owner:
                self._model(node)
        for item in ast.walk(node):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._plug(item)
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                keep = []
                own = item.name == leaf and (not owner or item in getattr(node, "body", ()) and node.name == owner) and (owner or item is node)
                for d in item.decorator_list:
                    name = _dotted(d)
                    if item.name == leaf and name.endswith("contextmanager"):
                        continue  # 要核对的就是它本身，直接看它走到yield时给出什么
                    if name.endswith("dataclass") and isinstance(d, ast.Call):
                        d.keywords = [k for k in d.keywords if k.arg not in {"slots", "weakref_slot"}]
                    if name in KEEP_DECORATORS or name.endswith((".setter", ".getter")):
                        keep.append(d)
                    elif name.endswith("wraps") and self.entry not in self.makers:
                        keep.append(d)
                    elif not name.endswith("wraps"):  # 要核对的就是装饰器时，抄来的名字没有影响
                        if not own and name in self.near and self.entry not in (name, item.name):
                            keep.append(d)  # 装饰器就写在同一个文件里，照着套上
                            continue
                        self.skipped.append(f"{item.name}: @{ast.unparse(d)[:60]}")
                        if REGISTERS.fullmatch(name) or own and name.endswith("abstractmethod"):
                            continue
                        if name in DECORATOR and self.entry in self.makers:
                            continue  # decorator这个库的写法是认得的，照着它的样子去套
                        if own:
                            self.bare.append(name)
                        elif not (isinstance(item, ast.ClassDef) and item.name == owner) and not self._outside(node, item):
                            self._covered(item)
                item.decorator_list = keep

    def _outside(self, node, item):
        """当场核对时，外面套着别处的装饰器的那个函数，整个当成外部调用：它给回什么、会不会失败由情形写明，不去猜装饰器做了什么。"""
        home = node.body if isinstance(node, ast.ClassDef) else None
        if not MODE["live"] or not isinstance(item, DEFS) or item.name.startswith("__") or not (item is node or home and any(item is n for n in home)):
            return False
        if item is node:
            node._pp_gone = True
        else:
            node.body = [n for n in home if n is not item] or [ast.copy_location(ast.Pass(), node)]
        return True

    def _covered(self, node):
        """它外面还套着别处写的装饰器，例如@retry、@cached，套上以后怎么表现这里看不到；标着@abstractmethod的，真正跑的是子类里的那一个。一用到它，这个情形就不下结论。"""
        mark = "_pp_covered()"
        if isinstance(node, ast.ClassDef):
            made = ast.parse(f"def __new__(cls, *_, **__):\n    {mark}\n    return object.__new__(cls)").body[0]
            node.body.append(made)
        else:
            made = ast.parse(mark).body[0]
            node.body.insert(0, made)
        spot = node.body[1] if made is node.body[0] and len(node.body) > 1 else node
        for n in ast.walk(made):
            ast.copy_location(n, spot)

    def _compile(self, node, raw=False):
        """raw为真时一字不改，供实跑使用；否则插桩，供探查使用。"""
        node = Handlers(self.casts).visit(node)
        if MODE["live"]:
            node = Thrown().visit(Upward().visit(node) if isinstance(node, ast.ClassDef) else node)
        tree = ast.Module(body=[node if raw else Instrument(node).visit(node)], type_ignores=[])
        return compile(ast.fix_missing_locations(tree), STUDENT, "exec", dont_inherit=True, flags=__import__("__future__").annotations.compiler_flag)

    def namespace(self, world, plain=False):
        if plain:
            def make(name):
                return world.give(name) if world.told_of(name) else Fake(name, world)

            sys.modules.setdefault("module", types.ModuleType("module"))  # dataclass会到类所在的模块里认标注
            shims = stage_modules(world, self.modules) if self.imports else {}
            given = {**safe_builtins(world, world), "isinstance": _stage_isinstance(world), "len": len, "type": _stage_type, "open": make("open"), "input": make("input")}
            ns = {"__builtins__": given, "__name__": "module", "__file__": "main.py", "_pp_murky": murky, "_pp_spelled": spelled, "_pp_sifted": world.sifted, "_pp_sieve": sieve, "_pp_covered": covered, "_pp_any": (Exception, *LEAVES, *([sys.modules["asyncio"].CancelledError] if "asyncio" in sys.modules else []))}
            ns.update(_pp_upper=upper(make), _pp_thrown=thrown, _pp_kind=kind_of(world.give), _pp_new=bare_object)
            return self._load(world, shims, ns, make, 3)
        runtime = _Runtime(world)
        sys.modules.setdefault("module", types.ModuleType("module"))
        shims = facades(world, runtime) if self.imports else {}
        ns = {
            "__builtins__": safe_builtins(world, runtime), "__name__": "module", "__file__": "main.py",
            "_pp_murky": lambda text: text, "_pp_spelled": spelled, "_pp_sifted": lambda value: value, "_pp_sieve": sieve, "_pp_covered": covered, "_pp_tick": runtime.tick, "_pp_is": runtime.is_, "_pp_in": runtime.in_, "_pp_item": runtime.item,
            "_pp_get": runtime.get, "_pp_dig": runtime.dig, "_pp_num": runtime.number, "_pp_atoms": runtime.atoms, "_pp_join": runtime.join, "_pp_name": _name_of,
            "_pp_await": runtime.await_, "_pp_unpack": runtime.unpack, "_pp_rows": runtime.rows, "_pp_map": runtime.mapping, "_pp_each": runtime.each, "_pp_any": (Exception, *LEAVES), "_pp_truth": _truth,
        }
        ns.update(_pp_upper=upper(lambda name: Probe(name, world)), _pp_thrown=lambda value: value, _pp_kind=kind_of(world.get), _pp_new=bare_object)
        return self._load(world, shims, ns, lambda name: Probe(name, world, service=world.hints.get(name) == "service"), 1)

    def _load(self, world, shims, ns, make, which):
        MODE["world"] = world
        world.classes = {}
        world.quiet = True
        for node in self.imports:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    module = alias.name if alias.asname else alias.name.split(".")[0]
                    ns[bound] = shims.get(module) or _module(make(getattr(node, "shown", bound)))
            else:
                for alias in node.names:
                    bound = alias.asname or alias.name
                    shim = shims.get(node.module or "")
                    if shim is not None and alias.name in vars(shim):
                        ns[bound] = getattr(shim, alias.name)
                    elif which != 3 or bound.startswith("_pp_") or not world.told_of(bound):
                        ns[bound] = make(getattr(node, "shown", bound))  # 剧本里有取值的常量先不放进来，代码读到它时再给
        for name in self.exceptions:
            root, _, rest = name.partition(".")
            if not rest:
                if root not in vars(__import__("builtins")) and not any(u[0] == root and u[2] for u in self.units):
                    ns[root] = make_class(root)
            else:
                target = ns.get(root)
                if isinstance(target, (Probe, Fake)):
                    world.cache[f"{target._pp_path}.{rest}"] = make_class(name)
                elif target is None:  # 在函数里面才导入的模块，这时还没有名字
                    world.cache[name] = make_class(name)
        env = _Fallback(ns, make)
        for unit in self.units:
            name, is_def = unit[0], unit[2]
            try:
                for told in self.built.get(name, ()) if MODE["live"] else ():
                    env[told]  # 类里面写着table = URLS：类的内部只认已经有的名字，先把它取来
                exec(unit[which], env)
            except (Stop, Hang):
                raise
            except (Exception, *LEAVES) as error:
                env[name] = make(name)
                world.vague |= isinstance(world, Stage) and (name in self.derived or not is_def and isinstance(error, ValueError))  # 模块都载入不了，轮不到这个函数被调用
            value = env.get(name)
            if MODE["live"] and is_def and isinstance(value, Probe) and isinstance(value._pp_world, tuple):
                value = env[name] = make(name)  # class Manager(Base.from_queryset(Rows))：上一级是别处给回来的，它自己也当成外部的东西
            if isinstance(value, Probe) and not is_def and world.in_environ(value._pp_path):
                env[name] = value._pp_text()  # HOST = os.environ.get("HOST")，HOST就是那段文字
            elif isinstance(value, (Probe, Fake)) and not is_def:
                env[name] = make(name)
            elif not is_def and which == 1 and tracked(value, name, world) is not None:
                env[name] = tracked(value, name, world)
            if isinstance(value, type) and issubclass(value, BaseException):
                world.classes[name] = value
        for name in [u[0] for u in self.units if not u[2] and u[0] in world.fixed] if MODE["live"] and which == 3 else ():
            given = world.give(name)
            env[name] = world.cache[name] = env["Path"](given) if name in self.paths and isinstance(given, str) else stocked(env.get(name), given)  # 会被代码改来改去的那几个，情形里写明了开始时是什么
            world.hit.add(name)
        world.quiet = False
        world.begin()
        return env


def bare_object(kind=None, *_, **__):
    return object.__new__(kind) if isinstance(kind, type) else covered()


def stocked(kept, given):
    """原来是OrderedDict、deque、集合的，照原来的样子把东西装进去。"""
    if type(kept) in (dict, list) or not isinstance(kept, (dict, list, set, deque)) or not isinstance(given, (dict, list)) or isinstance(kept, dict) != isinstance(given, dict):
        return given
    kept.clear()
    (kept.update if isinstance(kept, (dict, set)) else kept.extend)(given)
    return kept


def no_one_there(result, stage):
    """报错是因为情形里明明白白写了没有、给回None，代码没有先看一眼就用了。这是真的表现，不是输入的类型配错了。"""
    slip = stage.slips.get(id(result), ("", ""))[1]
    empty = [p for p, s in stage.facts.items() if p in stage.hit and s.get("v", 0) is None]
    return result["o"] == "raise" and "NoneType" in slip and "not callable" not in slip and not _unset(stage, slip) and all(p in stage.fixed and not _never_none(p, stage.program.homes) for p in empty)


GROWS = frozenset("append appendleft extend insert add update pop popitem popleft clear remove discard setdefault move_to_end".split())
SPANS = frozenset("window ttl cooldown cool timeout interval expire expires expiry seconds secs sec period duration age delay reset recovery refill lifetime life".split())


def _spelt(node):
    """表达式写成路径：redis.pipeline()。写不成的返回空。"""
    if isinstance(node, ast.Await):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{base}.{node.attr}" if (base := _spelt(node.value)) else ""
    return base + "()" if isinstance(node, ast.Call) and (base := _spelt(node.func)) else ""


def habits(tree, entry):
    """一次调用会给后一次留下什么：往哪些容器和外部存储里记、按哪些参数分开记、和哪些数比大小、等多久算过期。"""
    owner, _, leaf = entry.rpartition(".")
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), None)
    defs = {n.name: n for n in (cls or tree).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    fn, init, nodes = defs.get(leaf), defs.get("__init__") if cls else None, list(ast.walk(tree))
    calls = [n for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    alias = {n.targets[0].id: _spelt(n.value) for n in nodes if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)}
    alias.update({n.optional_vars.id: _spelt(n.context_expr) for n in nodes if isinstance(n, ast.withitem) and isinstance(n.optional_vars, ast.Name)})

    def full(name):
        head, dot, rest = name.partition(".")
        return (alias.get(head) or head) + dot + rest

    vaults = {full(_spelt(n.func.value)).partition(PIPE)[0] for n in calls if n.args and (
        n.func.attr in COUNTS or n.func.attr in FILLS | LEFT | {"expire", "pexpire"} or len(n.args) + len(n.keywords) > 1 and (n.func.attr in WRITES or n.func.attr in ONCE))}
    made, boxes, used = {}, {}, {}
    for n in nodes:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            made.setdefault(n.targets[0].id, n.value.value if isinstance(n.value, ast.Await) else n.value)

    def home(node):
        """容器归到最外面那一层：self.hits[user_id]、cache.setdefault(key, [])，还有q = self.hits[user_id]里的q，都算在它名下。deep表示是里面的一项。"""
        seen, deep = set(), False
        while True:
            if isinstance(node, ast.Subscript):
                node, deep = node.value, True
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"get", "setdefault"} and node.args:
                node, deep = node.func.value, True
            elif isinstance(node, ast.Name) and node.id not in seen and isinstance(made.get(node.id), (ast.Name, ast.Attribute, ast.Subscript, ast.Call)) and (
                    not isinstance(made[node.id], ast.Call) or getattr(made[node.id].func, "attr", "") in {"get", "setdefault"}):
                seen.add(node.id)
                node = made[node.id]
            else:
                return _spelt(node), deep

    evicts = False
    for n in nodes:  # 往里写东西的容器，各是哪一种
        if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)):
            box, kind = n.value, "dict"
            gone = isinstance(n.ctx, ast.Del)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in GROWS:
            box = n.func.value
            kind = "dict" if n.func.attr in {"setdefault", "popitem", "move_to_end", "update"} else "set" if n.func.attr in {"add", "discard"} else "list" if n.func.attr not in {"pop", "clear", "remove"} else ""
            gone = n.func.attr in {"pop", "popitem", "popleft", "remove", "discard"}
        else:
            continue
        name, deep = home(box)
        if name:
            kind, evicts = "dict" if deep else kind, evicts or gone and not deep
            boxes[name] = {"kind": "dict" if "dict" in {kind, boxes.get(name, {}).get("kind")} else kind or boxes.get(name, {}).get("kind", ""), "fields": {}}
    for n in nodes:  # 真的当容器在用，而不是方法名碰巧相同的外部服务
        spot = n.value if isinstance(n, ast.Subscript) else n.comparators[0] if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)) else None
        spot = n.args[0] if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in {"len", "iter", "sorted", "sum", "max", "min", "list"} and n.args else spot
        if spot is not None and (name := home(spot)[0]):
            used[name] = 1
    guarded = {(home(n.comparators[0]), n.left.value) for n in nodes if isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(n.left, ast.Constant)}
    guarded |= {(home(n.func.value), n.args[0].value) for n in calls if n.func.attr in {"get", "setdefault", "pop"} and n.args and isinstance(n.args[0], ast.Constant)}
    grown = {id(n.target) for n in nodes if isinstance(n, ast.AugAssign)}
    for n in nodes:  # 写死在代码里、一上来就要读的键，是状态里固定有的字段
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str) and (isinstance(n.ctx, ast.Load) or id(n) in grown):
            name, deep = spot = home(n.value)
            if name in boxes and not deep and (spot, n.slice.value) not in guarded and n.slice.value not in boxes[name]["fields"]:
                boxes[name]["fields"][n.slice.value] = _first_value(nodes, (_spelt(n.value), n.slice.value))
    out = {"vaults": vaults - {""}, "boxes": {k: v for k, v in boxes.items() if k in used}, "loose": set(boxes) - set(used), "params": _takes(fn, bool(cls))[0] if fn else [], "inits": _takes(init, True)[0] if init else [],
           "born": {n.attr for n in ast.walk(init) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and _spelt(n.value) == "self"} if init else set(),
           "tallies": {n.target.attr for n in nodes if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Attribute) and _spelt(n.target.value) != "self"}}
    if cls:
        out["born"] |= {t.id for n in cls.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        out["others"] = {k: _takes(d, True)[1] for k, d in defs.items() if not k.startswith("_") and k != leaf and not d.decorator_list}
    closure = {_spelt(t) for m in makers(tree) if m.split(".")[0] == entry.split(".")[0] for d in ast.walk(fn or tree) if isinstance(d, DEFS) and d.name == m.rpartition(".")[2]
               for n in d.body if isinstance(n, (ast.Assign, ast.AnnAssign)) for t in (n.targets if isinstance(n, ast.Assign) else [n.target])} if fn else set()  # 装饰器里记着的东西，每次调用都看得到
    outside = closure | {"self." + n for n in out["born"]} | {t.id for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
    grows = any(isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and _spelt(n.value) == "self" for name, d in defs.items() if cls and name != "__init__" for n in ast.walk(d))
    out["lasting"] = bool(out["vaults"] or out["tallies"] or grows or any(isinstance(n, (ast.Global, ast.Nonlocal)) for n in nodes) or any(b in outside or b in out["params"] or b.startswith("self.") for b in boxes))
    out["evicts"], out["filed"] = evicts, set()
    out["keys"] = _filed(fn, out, calls, home) if fn else []
    out["ticks"] = any(isinstance(n, ast.Call) and _spelt(n.func).rpartition(".")[2].strip("_") in TICKS for n in nodes) or bool(set(out["params"]) & TIMES)
    top = {t.id: n.value for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign)) for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
    out["blank"] = {n.id: top[n.id] for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id in top and _empty(top[n.id])} if fn else {}  # 模块里一开始是空的、别处往里登记的那些
    out["held"] = _held(cls, defs, fn, init) if cls and fn else {}
    out["moved"] = {f"self.{n}" for n in _shifting(defs)} if cls else set()
    out["blank"] = {k: [] if isinstance(v, ast.List) or _tail(getattr(v, "func", v)) in {"list", "deque"} else {} for k, v in out["blank"].items()}
    return {**out, "figures": {**_defaults(fn, ""), **(_defaults(init, "self.") if init else {})} if fn else {},
            "numbers": sorted({c.value for n in nodes if isinstance(n, (ast.Compare, ast.Assign, ast.Call)) for c in ast.walk(n) if isinstance(c, ast.Constant) and type(c.value) in (int, float)})}


def _shifting(defs):
    """造好以后还会被别的方法改掉的状态。光说“刚造好”，读的人不知道是改之前还是改之后。"""
    out = set()
    for name, node in defs.items():
        for n in ast.walk(node) if name != "__init__" else ():
            spot = n.func.value if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in GROWS else n if isinstance(getattr(n, "ctx", None), (ast.Store, ast.Del)) else None
            while isinstance(spot, ast.Subscript):
                spot = spot.value
            if isinstance(spot, ast.Attribute) and _spelt(spot.value) == "self":
                out.add(spot.attr)
    return out


BEGAN = object()  # 值要到造对象时才知道


def _held(cls, defs, fn, init):
    """这次调用会读到、对象刚造好时就定下来的状态：留着以后再填的，一开始是None；构造参数的默认值写的是别处的一个名字，例如Mode.FIT。"""
    reach, stack = {}, [fn]
    while stack:
        node = stack.pop()
        if node.name not in reach:
            mine = [n for n in ast.walk(node) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and _spelt(n.value) == "self"]
            reach[node.name] = {n.attr for n in mine}
            stack += [defs[n.attr] for n in mine if n.attr in defs]
    given = {}
    if init:
        names = [a.arg for a in (*init.args.posonlyargs, *init.args.args)]
        given = dict([*zip(reversed(names), reversed(init.args.defaults), strict=False), *zip((a.arg for a in init.args.kwonlyargs), init.args.kw_defaults, strict=False)])
    found, changes, takes = {}, _shifting(defs), set(_takes(init, True)[0]) if init else set()
    for node in (*cls.body, *(init.body if init else ())):
        pairs = [(t, node.value) for t in (node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) and node.value else ())]
        pairs = [p for t, v in pairs for p in (zip(t.elts, v.elts, strict=False) if isinstance(t, (ast.Tuple, ast.List)) and isinstance(v, (ast.Tuple, ast.List)) and len(t.elts) == len(v.elts) else [(t, v)])]
        if not pairs and not isinstance(node, (*DEFS, ast.ClassDef)):  # 有条件才做的、交给别的方法做的，说不准做没做
            for n in ast.walk(node):
                found.pop(n.attr if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store) and _spelt(n.value) == "self" else "", None)
                for name in _shifting({n.func.attr: defs[n.func.attr]}) if isinstance(n, ast.Call) and _spelt(n.func).startswith("self.") and _spelt(n.func).count(".") == 1 and n.func.attr in defs else ():
                    found.pop(name, None)
        for target, value in pairs:
            name = target.attr if isinstance(target, ast.Attribute) and _spelt(target.value) == "self" else getattr(target, "id", "")
            found.pop(name, None)
            if isinstance(value, ast.Constant) and value.value is None:
                found[name] = None
            elif name in changes and isinstance(value, ast.Constant) and value.value is not Ellipsis:
                found[name] = encode(value.value)
            elif name in changes and isinstance(value, ast.Dict) and value.keys and all(isinstance(k, ast.Constant) and isinstance(v, ast.Constant) and not (isinstance(k.value, str) and k.value.startswith("~")) for k, v in zip(value.keys, value.values, strict=True)) and all(isinstance(k.value, str) for k in value.keys):
                found[name] = ast.literal_eval(value)
            elif isinstance(target, ast.Attribute) and isinstance(value, ast.Call) and not value.args and _tail(value.func) in {"deque", "Queue", "LifoQueue", "PriorityQueue", "SimpleQueue"}:
                found[name] = [] if _tail(value.func) == "deque" else ...  # 刚造好的队列，里面没有东西
            elif isinstance(value, ast.Call) and not value.args and _spelt(value.func) in {*CLOCKS, "monotonic", "perf_counter"}:
                found[name] = CLOCKS  # 造好的那一刻是几点
            elif isinstance(target, ast.Attribute) and isinstance(value, ast.Name) and isinstance(given.get(value.id), (ast.Name, ast.Attribute)):
                found[name] = {"~": ast.unparse(given[value.id])}
            elif isinstance(target, ast.Attribute) and name in changes and name not in {getattr(value, "id", ""), getattr(value, "attr", "")} and any(isinstance(n, ast.Name) and n.id in takes for n in ast.walk(value)):
                found[name] = BEGAN  # self.tokens = capacity：照传进来的算出来的，之后会变
    return {f"self.{k}": v for k, v in found.items() if any(k in read for read in reach.values())}


def _empty(node):
    """写成一个空的字典、列表。"""
    return isinstance(node, (ast.Dict, ast.List)) and not (node.keys if isinstance(node, ast.Dict) else node.elts) or isinstance(node, ast.Call) and _tail(node.func) in {"dict", "list", "OrderedDict", "defaultdict", "deque"} and not any(
        isinstance(a, (ast.Dict, ast.List, ast.Name)) and _tail(node.func) in {"dict", "list", "OrderedDict", "deque"} for a in node.args) and not (node.keywords and _tail(node.func) != "deque")


CALM = frozenset({"closed", "idle", "ready", "ok", "init", "new", "normal", "none", "pending"})


def _first_value(nodes, spot):
    """什么都还没发生时，状态里一个字段是什么：累加的从0开始，往里添的是空的，和None比的是None，和文字比的取平静的那一个。"""
    def here(node):
        return isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and (_spelt(node.value), node.slice.value) == spot

    compared, given = [], []
    for n in nodes:
        if isinstance(n, ast.Compare) and any(here(p) for p in (n.left, *n.comparators)):
            compared += [p.value for p in (n.left, *n.comparators) if isinstance(p, ast.Constant)]
        elif isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and any(here(t) for t in n.targets):
            given.append(n.value.value)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and here(n.func.value) and n.func.attr in GROWS:
            return {} if n.func.attr in {"update", "setdefault", "popitem"} else []
    if None in compared:
        return None
    if texts := [v for v in given if isinstance(v, str)] or any(isinstance(v, str) for v in compared):
        rest = [v for v in (texts if isinstance(texts, list) else []) if v not in compared]
        return next((v for v in (texts if isinstance(texts, list) else []) if v.lower() in CALM), rest[0] if rest else "")
    return False if any(isinstance(v, bool) for v in (*compared, *given)) else 0


def _takes(fn, bound):
    """参数名，以及其中没有默认值的。"""
    names = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
    need = names[: len(names) - len(fn.args.defaults)]
    static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
    skip = 1 if bound and not static else 0
    keyword = [a.arg for a in fn.args.kwonlyargs]
    return names[skip:] + keyword, need[skip:] + [k for k, d in zip(keyword, fn.args.kw_defaults, strict=False) if d is None]


def _defaults(fn, prefix):
    """有数字默认值的参数。"""
    names = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
    pairs = [*zip(reversed(names), reversed(fn.args.defaults), strict=False), *zip((a.arg for a in fn.args.kwonlyargs), fn.args.kw_defaults, strict=False)]
    return {prefix + n: d.value for n, d in reversed(pairs) if isinstance(d, ast.Constant) and type(d.value) in (int, float)}


def _filed(fn, habit, calls, home):
    """记东西时拿来当键的那些参数，例如user_id、order.id。"""
    params, origin = set(habit["params"]), {}

    def trace(node):
        out = []
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and _spelt(node.value) in params:
            return [f"{_spelt(node.value)}[{node.slice.value!r}]"]
        if isinstance(node, (ast.Name, ast.Attribute)) and (name := _spelt(node)) and "(" not in name:
            root = name.split(".")[0]
            return [name] if root in params else origin.get(root, [])
        for part in ast.iter_child_nodes(node):
            out += trace(part)
        return out

    inside = set(map(id, ast.walk(fn)))
    keyed = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            origin.setdefault(n.targets[0].id, trace(n.value))
    for n in ast.walk(fn):
        if isinstance(n, ast.Subscript) and home(n.value)[0] in habit["boxes"]:
            keyed += trace(n.slice)
        elif isinstance(n, ast.Compare) and isinstance(n.ops[0], (ast.In, ast.NotIn)) and home(n.comparators[0])[0] in habit["boxes"]:
            keyed += trace(n.left)
    for n in calls:
        if id(n) in inside and n.args and (home(n.func.value) in {(b, False) for b in habit["boxes"]} and n.func.attr in {"get", "setdefault", "pop", "add", "move_to_end", "discard"} or n.func.attr in COUNTS or n.func.attr in FILLS or n.func.attr in READS or n.func.attr in WRITES or n.func.attr in ONCE):
            keyed += trace(n.args[0])
    keys = list(dict.fromkeys(k for k in keyed if k not in habit["boxes"] and k not in habit["vaults"]))
    habit["filed"] = {re.split(r"[.\[]", k)[0] for k in keys} | {name for name, seen in origin.items() if set(seen) & set(keys)}  # 函数里哪些名字拿来当键
    return keys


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
    tree._pp_awaited = {line for k in awaited if isinstance(calls[k].func, (ast.Name, ast.Subscript)) for line in range(calls[k].lineno, calls[k].end_lineno + 1)}
    return {names[k] for k in awaited} - {""}, {v for k, v in names.items() if k not in awaited} - {""}, entered - {""}, streams - {""}


GATHERS = frozenset({"gather", "create_task", "ensure_future", "wait_for", "shield", "as_completed"})


def needs_loop(tree):
    """有没有普通函数直接用到正在跑的事件循环。自己会起一个循环的不算。"""
    calls = {_dotted(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    if any(c.endswith((".run", ".run_until_complete")) and c.split(".")[0] in {"asyncio", "loop"} for c in calls):
        return False

    def used(node):
        for part in ast.iter_child_nodes(node):
            if isinstance(part, ast.AsyncFunctionDef):
                continue
            if isinstance(part, ast.Call) and _dotted(part.func) in {f"asyncio.{n}" for n in ("get_running_loop", "current_task", "create_task", "ensure_future", "gather")}:
                return True
            if used(part):
                return True
        return False

    return used(tree)


def spreads(tree):
    """哪些函数真的用到了*args里的东西。只是原样转交给外面的不算。"""
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, DEFS) and n.args.vararg}
    passed = {name: {id(a.value): _tail(c.func) for c in ast.walk(fn) if isinstance(c, ast.Call) for a in c.args if isinstance(a, ast.Starred)} for name, fn in fns.items()}

    def used(name, seen=()):
        if name not in fns or name in seen:
            return False
        rest = fns[name].args.vararg.arg
        spots = [n for n in ast.walk(fns[name]) if isinstance(n, ast.Name) and n.id == rest]
        return any(id(n) not in passed[name] or used(passed[name][id(n)], (*seen, name)) for n in spots)

    return {name for name in fns if used(name)}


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


PLACED = frozenset({"resolve", "absolute", "expanduser", "joinpath", "with_suffix", "with_name", "with_stem", "relative_to", "readlink"})  # 给回来的还是路径


CODED = re.compile(r"‹|(?:\b(?:md5|sha\d+|sha3_256|blake2[bs])|(?:standard_|urlsafe_)?b64encode)\(")


class Murky(str):
    """没说清是什么的东西转成的文字，比如‹root›，以及拼进了这种文字的整句话。照字面去切开、比开头、判断相等，答出来的是替身的名字，不是代码的表现。

    代码要看里面写的是什么，又说得出是哪一个替身转成的，就让那一个给出具体的文字。说不出的，这个情形不算数。
    """

    _pp_of = None  # 是哪一个替身转成的

    def _pp_source(self):
        """能给出具体文字的那个替身。还当对象用着的给不出来：路径除了转成文字，还要拿去打开。"""
        of = self._pp_of
        if of is None or isinstance(of, Probe) and of._pp_service or _BUILT.search(_plain(of._pp_path)) or PLACE.search(_plain(of._pp_path)) or _leaf(of._pp_path) in PLACED:
            return None
        seen = of._pp_world.cache if isinstance(of, Probe) else (*of._pp_stage.facts, *of._pp_stage.touched, *of._pp_stage.asked)
        return None if any(k.startswith((of._pp_path + ".", of._pp_path + "[")) for k in seen) else of

    def _pp_text(self):
        """具体的文字。给不出来就是None。"""
        of = self._pp_source()
        if isinstance(of, Fake):
            of._pp_need("text")
        return None if of is None else str(of._pp_value) if of._pp_value is not _MISSING and not isinstance(of._pp_value, (str, Probe)) else of._pp_text()

    def _pp_ask(self, name, *args, **kwargs):
        """代码在看里面写了什么。我们自己的程序看的时候，照字面来。"""
        asker, plain = sys._getframe(2).f_code.co_filename, getattr(str, name)
        if asker == _ours.__code__.co_filename:
            return plain(self, *args, **kwargs)
        if asker == STUDENT and (text := self._pp_text()) is not None:
            return getattr(text, name)(*args, **kwargs)
        found, mine = plain(self, *args, **kwargs), str.__str__(self)
        if name in {"startswith", "endswith"}:
            parts = args[0] if isinstance(args[0], tuple) else args[:1]
            known = found or not args[1:] and not any(_alike(*((mine, str(p)) if name == "startswith" else (_mirrored(mine), _mirrored(str(p))))) for p in parts)
        elif name == "__contains__":
            known = found and str(args[0]) in mine[: _clear(mine)] + "‹" + "".join(re.findall("›([^‹]*)", mine))
        elif name in {"split", "rsplit", "splitlines", "partition", "rpartition"}:
            known = len(found) > 1 if name.endswith(("split", "splitlines")) else found[1]
            found = type(found)(murky(part) for part in found)
        elif name == "__getitem__":
            most = args[0].stop if isinstance(args[0], slice) and (args[0].start or 0) >= 0 else args[0] if isinstance(args[0], int) else None
            known = most is not None and 0 <= most <= _clear(mine)
        else:
            known, found = name.endswith("strip") or "‹" not in mine, murky(found)
        if not known and isinstance(MODE.get("world"), Stage):
            MODE["world"].vague = True
        return found

    def _pp_same(self, other):
        if str.__eq__(self, other):
            return True
        if sys._getframe(2).f_code.co_filename != STUDENT:
            return False
        of, theirs = self._pp_source(), getattr(other, "_pp_of", None)
        if of is not None and (theirs is not None or "‹" not in other):
            return of == (other if theirs is None else theirs)
        mine, other = str.__str__(self), str.__str__(other)
        if _alike(mine, other) and _alike(_mirrored(mine), _mirrored(other)) and isinstance(MODE.get("world"), Stage):
            MODE["world"].vague = True
        return False

    def __eq__(self, other):
        return self._pp_same(other) if isinstance(other, str) else NotImplemented

    def __ne__(self, other):
        return not self._pp_same(other) if isinstance(other, str) else NotImplemented

    def __add__(self, other):
        return murky(str.__add__(self, other)) if isinstance(other, str) else NotImplemented

    def __radd__(self, other):
        return murky(str.__add__(other, self)) if isinstance(other, str) else NotImplemented

    def __bool__(self):
        text = self._pp_text() if sys._getframe(1).f_code.co_filename == STUDENT else None
        return True if text is None else bool(text)

    def __str__(self):
        return self

    def __format__(self, spec):
        return murky(str.__format__(self, spec)) if spec else self

    __hash__ = str.__hash__


def _peeks(name):
    def look(self, *args, **kwargs):
        return self._pp_ask(name, *args, **kwargs)

    look.__name__ = name
    return look


for _name in ("startswith endswith __contains__ split rsplit splitlines partition rpartition find rfind index rindex count isdigit isalpha isalnum isnumeric isdecimal "
              "isspace isupper islower istitle isidentifier __len__ __getitem__ __iter__ lower upper title capitalize casefold swapcase strip lstrip rstrip replace "
              "removeprefix removesuffix translate").split():
    setattr(Murky, _name, _peeks(_name))


def _clear(text):
    """从头数，说得准的有几个字。sha256(…)这种写法整个都是占位的，不是真的文字。"""
    return CODED.search(text + "‹").start()


def _alike(a, b):
    """两段文字，从头比到没说清的地方为止，都一样。"""
    n = min(map(_clear, (a, b)))
    return a[:n] == b[:n]


def _mirrored(text):
    return text[::-1].translate(str.maketrans("‹›", "›‹"))


def spelled(value):
    """拿去和别的文字比的这一段，说得出内容就换成具体的文字，说不出的，比出来什么都不算数。"""
    if not isinstance(value, Murky):
        return value
    text = value._pp_text()
    if text is None and isinstance(MODE.get("world"), Stage):
        MODE["world"].vague = True
    return value if text is None else text


def murky(text, of=None):
    """拼好的文字里有没说清的东西，就记住它没说清。"""
    if not isinstance(text, str) or "‹" not in str.__str__(text) or isinstance(text, Murky) and of is None:
        return text
    out = Murky(text)
    out._pp_of = of
    return out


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


DEEPEST = 12  # 顺着同一个名字一路往下取，替身永远给得出下一个，真的东西早就到头了


class Unscripted(BaseException):
    """剧本里没写到的取值。args是(路径, 需要什么样的值, 参考值)。不继承Exception，避免被业务代码接住。"""


WRITES = frozenset({"set", "put", "save", "store", "write", "setex", "cache_set"})
READS = frozenset({"get", "load", "read", "fetch", "lookup", "cache_get", "peek"})
DROPS = frozenset({"delete", "remove", "invalidate", "evict", "discard"})
HAS, LEFT = frozenset({"exists", "has", "contains", "has_key"}), frozenset({"ttl", "pttl"})
COUNTS = {"incr": 1, "increment": 1, "incrby": 1, "incr_by": 1, "decr": -1, "decrement": -1, "decrby": -1, "decr_by": -1}
ONCE = frozenset({"setnx", "add"})  # 只有第一次写得进去
PIPE = ".pipeline()"
SHAPED = frozenset(
    "append extend popleft appendleft sort reverse items keys values setdefault strip lstrip rstrip lower upper split rsplit splitlines startswith endswith "
    "encode isdigit isalpha isalnum isspace casefold zfill removeprefix removesuffix partition rpartition".split()
)


LOOKS_UP = re.compile(r"_?(?:get|list|find|search|query|fetch|load|read|select|open|execute|run|invoke|call|chat|complete|create)")
DAY_SPEC = re.compile(r"%[A-Za-z]")
EMPTY_FAILS = frozenset("open listdir scandir mkdir makedirs chdir stat remove unlink rmdir rmtree rename replace".split())  # 路径是空文字时一定报错
DISK_GONE = frozenset("remove unlink rmdir removedirs rmtree rename replace renames move".split())  # 做完以后，原来那个地方就没有东西了
DISK_ASKS = frozenset("exists lexists isfile isdir is_file is_dir".split())
DISK_USES = frozenset("open read_text read_bytes write_text write_bytes touch mkdir iterdir stat".split())


class Fake:
    """外部对象。只能取属性、调用、等待、传来传去和判断有没有；要参与计算的值必须是剧本给出的真实Python对象。"""

    def __init__(self, path, stage):
        vars(self).update(_pp_path=path, _pp_stage=stage, _pp_own={}, _pp_from="", _pp_with={})  # _pp_from是用类造出来时给的参数，_pp_with是其中按名字给的

    __name__ = property(lambda self: _called(self._pp_path))

    def _pp_need(self, kind, like=None):
        self._pp_stage.miss(self._pp_path, kind, like)

    def __getattr__(self, name):
        if name.startswith(("__", "_pp_")):
            raise AttributeError(name)
        if name in self._pp_own:
            return self._pp_own[name]
        path, stage = self._pp_path, self._pp_stage
        full = f"{path}.{name}"
        if name == "get" and stage.program.recurs and (up := re.match(r"(.+)\['[^']*'\](?:\[\d+\])?$", path)) and isinstance(stage.cache.get(up[1]), Page):
            return lambda key, default=None: self._pp_need("key", key)  # 树的下一层和上一层是一样的字典，不是别的服务
        if name in self._pp_with:
            stage.same.setdefault(full, 1)
            return self._pp_with[name]
        if self._pp_from and not stage.called(full):
            stage.forks.setdefault(full, set()).add(self._pp_from)  # Path(a).name和Path(b).name说起来是同一个名字
        if full in CLOCKS:
            return lambda: stage.now(full)
        if full.count(f".{name}") > DEEPEST:
            self._pp_need("endless")
        stage.asked.add(full)
        spec = stage.spec(full)
        if spec is not None and "absent" in spec:
            raise AttributeError(name)
        if spec is None and name in SHAPED and _root(path) not in QUIET and not stage.called(full) and path not in stage.program.modules and full not in stage.program.exact:
            self._pp_need("text" if name in STR_METHODS else "names" if name == "keys" else "key" if name in {"items", "values", "setdefault"} else "items")
        return stage.give(full)

    def __setattr__(self, name, value):
        self._pp_own[name] = value
        self._pp_stage.touch(self._pp_path)
        self._pp_stage.event("set", f"{self._pp_path}.{name}", short(value))

    def __delattr__(self, name):
        self._pp_own.pop(name, None)
        self._pp_stage.event("del", f"{self._pp_path}.{name}")

    def __call__(self, *args, **kwargs):
        if NO_RETURN.fullmatch(_plain(self._pp_path)):
            return leaving(self._pp_stage, self._pp_path)(*args, **kwargs)
        giving_up(self._pp_stage, self._pp_path, args, kwargs)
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
        asks = _plain(path)[:-2] in stage.program.asks if path.endswith(")") or "#" in path else bool(word and _flag(word.group(1)) and not path.isidentifier())
        plain = _plain(path)
        if path not in stage.facts and (asks or EXIT_CODE.search(plain) or plain.endswith(")") and _yes_no(plain)) and not any(p.startswith((path + ".", path + "[", path + "(")) for p in (*stage.facts, *stage.touched)):
            self._pp_need("exit" if EXIT_CODE.search(plain) else "yes")
        return True

    def __hash__(self):
        return hash(self._pp_path)

    def __eq__(self, other):
        if isinstance(other, Fake) and other._pp_path == self._pp_path and other._pp_from != self._pp_from:
            self._pp_stage.vague = True  # Path(a)和Path(b)相不相等，要看a和b是不是一样
            return False
        if other is self or other is None or isinstance(other, Fake):
            if other is not self and other is not None:
                self._pp_stage.differ(self._pp_path, other._pp_path)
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
        if "both" in (self._pp_stage.facts.get(self._pp_path) or {}):  # 又取属性又按下标取的东西，例如数组、邮件、响应头
            if (kept := short(key)) in self._pp_with:
                return self._pp_with[kept]
            self._pp_stage.touched[f"{self._pp_path}[{kept}]"] = 1
            return self._pp_stage.give(f"{self._pp_path}[{kept}]")
        if isinstance(key, tuple) and (child := f"{self._pp_path}[{short(key)}]") in self._pp_stage.touched:
            return self._pp_stage.give(child)  # 数组按几维取一块，取出来是什么由它自己说了算
        self._pp_need("items" if isinstance(key, (int, slice)) and not isinstance(key, bool) else "key", key)

    def __setitem__(self, key, value):
        if "both" not in (self._pp_stage.facts.get(self._pp_path) or {}):
            self._pp_need("key", key)
        self._pp_with[short(key)] = value
        self._pp_stage.touch(self._pp_path)
        self._pp_stage.event("set", f"{self._pp_path}[{short(key)}]", short(value))

    def _pp_count(self, *_):
        self._pp_need("number")

    def _pp_order(self, other):
        self._pp_need("above" if isinstance(other, (int, float)) else "text" if isinstance(other, str) else "number", other)

    __lt__ = __le__ = __gt__ = __ge__ = _pp_order
    __int__ = __float__ = __index__ = __neg__ = __abs__ = __round__ = _pp_count
    __sub__ = __rsub__ = __mul__ = __rmul__ = __rtruediv__ = __floordiv__ = __rfloordiv__ = __mod__ = __rmod__ = __pow__ = __rpow__ = _pp_count

    def __truediv__(self, other):
        if (place := joined(self._pp_stage, self._pp_path, other)) is not None:
            if self._pp_from and isinstance(place, Fake):
                self._pp_stage.forks.setdefault(place._pp_path, set()).add(self._pp_from)
            return place
        self._pp_need("number")

    def __add__(self, other):
        self._pp_need("text" if isinstance(other, str) else "items" if isinstance(other, (list, tuple)) else "number")

    def _pp_merge(self, other):
        if _BUILT.search(self._pp_path):
            return self  # Q(a) | Q(b)这样用类造出来的，拼完还是这一类，不是集合
        self._pp_need("number" if isinstance(other, int) else "names" if isinstance(other, dict) else "set")

    __radd__ = __add__
    __or__ = __ror__ = __and__ = __rand__ = __xor__ = __rxor__ = _pp_merge

    def __len__(self):
        return self._pp_size()

    def __iter__(self):
        return iter([self[i] for i in range(self._pp_size())])

    def _pp_size(self):
        """既有自己的属性、又能逐项读的东西，剧本里写明了有几项。"""
        spec = self._pp_stage.facts.get(self._pp_path) or {}
        return spec["n"] if "both" in spec and "n" in spec else self._pp_need("items")

    def __aiter__(self):
        self._pp_need("items")

    def __str__(self):
        return murky(f"‹{self._pp_path}›", self)

    __repr__ = __str__

    def __format__(self, spec):
        if DAY_SPEC.search(spec):  # f"{at:%Y}"，at是日期。写成什么说不准，照样写出是怎么写的
            return murky(f"{{{self}:{spec}}}")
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
            me["_pp_stage"].spec(f"{short(key)} in {me['_pp_path']}")
        elif not dict.__contains__(self, key):
            me["_pp_stage"].miss(f"{me['_pp_path']}[{short(key)}]", "key", None)

    def __getattr__(self, name):
        if name.startswith("_") or not dict.__contains__(self, name):
            raise AttributeError(f"'dict' object has no attribute '{name}'")
        return self[name]

    def __bool__(self):
        return bool(len(self)) or not vars(self)["_pp_gone"]  # 说了没有哪个键、又没有别的键，写出来就是{}

    def __getitem__(self, key):
        self._pp_ask(key)
        return dict.__getitem__(self, key)

    def __setitem__(self, key, value):
        me = vars(self)
        me["_pp_stage"].penned.add(me["_pp_path"])
        if _root(me["_pp_path"]) not in me["_pp_stage"].owned:
            me["_pp_stage"].event("set", f"{me['_pp_path']}[{short(key)}]", short(value))
        me["_pp_stage"].touch(me["_pp_path"])
        dict.__setitem__(self, key, value)

    def __contains__(self, key):
        self._pp_ask(key)
        if key in vars(self)["_pp_first"]:
            vars(self)["_pp_stage"].spec(f"{short(key)} in {vars(self)['_pp_path']}")  # 问过有没有，有也要写明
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

    def _pp_all(self):
        """整个过了一遍，每一项都算读过。"""
        for key in vars(self)["_pp_first"]:
            if dict.__contains__(self, key):
                self._pp_ask(key)

    def __iter__(self):
        self._pp_all()
        return dict.__iter__(self)

    def keys(self):
        self._pp_all()
        return dict.keys(self)

    def values(self):
        self._pp_all()
        return dict.values(self)

    def items(self):
        self._pp_all()
        return dict.items(self)

    def copy(self):
        me = vars(self)
        return page(dict(dict.items(self)), me["_pp_path"], me["_pp_gone"], me["_pp_stage"])

    __copy__ = copy


def page(items, path, gone, stage):
    out = Page(items)
    vars(out).update(_pp_path=path, _pp_stage=stage, _pp_gone=set(gone), _pp_first={k: id(v) for k, v in items.items()})
    return out


def _lacks(stage, path):
    """这一版手里有这个字典，却没有别的版本读过的这一项。"""
    return path.endswith("]") and path not in stage.touched and path not in stage.base and isinstance(stage.cache.get(path[: path.rindex("[")]), Page)


def _untouched(value):
    """外部给的字典原样交了回去。"""
    return isinstance(value, Page) and {k: id(v) for k, v in dict.items(value)} == vars(value)["_pp_first"]


class Line(list):
    """代码把它当队列用时，补上从左边取的两个方法。"""

    def popleft(self):
        return self.pop(0)

    def appendleft(self, item):
        self.insert(0, item)


class Opened(Line):
    """放进with里打开，再逐行读的一串内容。"""

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        return False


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


LIVES = (("ex", 1), ("px", 1000), ("timeout", 1), ("ttl", 1), ("expire", 1), ("expires_in", 1), ("expire_seconds", 1))
FILLS = frozenset({"hset", "hincrby", "lpush", "rpush", "sadd", "zadd"})


def _amount(args, kwargs):
    return args[1] if len(args) > 1 else kwargs.get("amount", kwargs.get("delta", 1))


def _whole(number):
    return int(number) if number == int(number) else round(number, 3)


def _span(items, start, stop):
    return list(items)[start: None if stop == -1 else stop + 1]


def _within(box, low, high):
    """分数落在两端之间的成员。左括号表示不含那一端。"""
    def bound(text):
        return float(str(text).lstrip("(")), str(text).startswith("(")

    (a, a_open), (b, b_open) = bound(low), bound(high)
    return [m for m in sorted(box, key=box.get) if (a < box[m] if a_open else a <= box[m]) and (box[m] < b if b_open else box[m] <= b)]


def _lose(box, names):
    gone = [n for n in names if n in box]
    for name in gone:
        box.pop(name) if isinstance(box, dict) else box.discard(name)
    return len(gone)


def _stow(box, items, nx=False, xx=False):
    """写进去，给回新加了几项。原来就有的只是更新，不算新加。"""
    items = {k: v for k, v in items.items() if not (nx and k in box or xx and k not in box)}
    fresh = sum(k not in box for k in items)
    box.update(items)
    return fresh


BOXED = {  # 按键存着一个容器的那些动作：空的时候是什么，做了之后给回什么
    "hset": (dict, lambda b, field=None, value=None, mapping=None: _stow(b, mapping or {field: value})),
    "hget": (dict, lambda b, field: b.get(field)),
    "hgetall": (dict, lambda b: dict(b)),
    "hexists": (dict, lambda b, field: field in b),
    "hdel": (dict, lambda b, *fields: _lose(b, fields)),
    "hlen": (dict, len),
    "hincrby": (dict, lambda b, field, amount=1: b.update({field: b.get(field, 0) + amount}) or b[field]),
    "lpush": (list, lambda b, *items: b.__setitem__(slice(0, 0), items[::-1]) or len(b)),
    "rpush": (list, lambda b, *items: b.extend(items) or len(b)),
    "lpop": (list, lambda b: b.pop(0) if b else None),
    "rpop": (list, lambda b: b.pop() if b else None),
    "llen": (list, len),
    "lrange": (list, _span),
    "ltrim": (list, lambda b, start, stop: b.__setitem__(slice(None), _span(b, start, stop)) or True),
    "sadd": (set, lambda b, *items: sum(x not in b and not b.add(x) for x in items)),
    "srem": (set, lambda b, *items: _lose(b, items)),
    "sismember": (set, lambda b, item: item in b),
    "smembers": (set, lambda b: set(b)),
    "scard": (set, len),
    "zadd": (dict, lambda b, mapping, nx=False, xx=False, **_: _stow(b, mapping, nx, xx)),
    "zrem": (dict, lambda b, *items: _lose(b, items)),
    "zcard": (dict, len),
    "zscore": (dict, lambda b, item: b.get(item)),
    "zcount": (dict, lambda b, low, high: len(_within(b, low, high))),
    "zrange": (dict, lambda b, start, stop, **_: _span(sorted(b, key=b.get), start, stop)),
    "zrangebyscore": (dict, lambda b, low, high, **_: _within(b, low, high)),
    "zremrangebyscore": (dict, lambda b, low, high: _lose(b, _within(b, low, high))),
}


SHIMS = re.compile(r"‹|\b(?:Fake|Probe|_BoxCall|Reply|Rows|Namespace|Murky|Packed|Ident)\b|\b(?:facades|static_facades|stage_modules)\.<locals>")


def _strange(value, depth=0):
    """替身，或者里面夹着没说清内容的东西。"""
    if isinstance(value, str):
        return "‹" in value
    if depth < 2 and isinstance(value, (list, tuple, set, dict)):
        return any(_strange(v, depth + 1) for v in list(dict.values(value) if isinstance(value, dict) else value)[:20])
    return isinstance(value, (Probe, Fake, Reply, Rows, Namespace))


def _ours(error, trace, raises):
    """这个报错是不是环境引起的：报错里提到替身，对着替身取没有的东西，或者标准库收到替身以后报的错。代码自己raise的不算。"""
    inner, line, here = [], 0, None
    while trace is not None:
        if trace.tb_frame.f_code.co_filename == STUDENT:
            inner, line, here = [], trace.tb_lineno, trace.tb_frame
        else:
            inner.append(trace.tb_frame)
        trace = trace.tb_next
    text = str(error)
    if not inner and line in raises:
        return isinstance(error, TypeError) and "BaseException" in text  # raise not_found("...")：给出异常的那个函数在别处，这里看不到它给的是哪一种
    if isinstance(error, AttributeError) and (thing := getattr(error, "obj", None)) is not None:
        if isinstance(thing, Fake):
            return str(error.name).startswith("__")  # 别的都是情形里写明没有的
        if type(thing).__module__ == __name__ and not isinstance(thing, (dict, list)):
            return True
    if SHIMS.search(text):
        return True
    if inner:
        return (inner[-1].f_code.co_filename != _ours.__code__.co_filename or isinstance(error, TypeError) and "None" not in text) and isinstance(error, (TypeError, ValueError, AttributeError, LookupError, AssertionError)) and any(
            _strange(v) for frame in inner for v in list(frame.f_locals.values()))
    return isinstance(error, (ValueError, IndexError)) and any(isinstance(v, str) and "‹" in v for n, v in list(here.f_locals.items()) if n in _on_line(here.f_code, line))


@functools.cache
def _on_line(code, line):
    """这一行用到了哪些变量。"""
    import dis

    return {n for i in dis.get_instructions(code) if i.positions and i.positions.lineno == line for n in (i.argval if isinstance(i.argval, tuple) else (i.argval,)) if isinstance(n, str)}


class Vault:
    """外部存储按真实含义回应：计数会累加，写进去的读得回来，到期就没了。认得Redis和常见缓存的方法名。"""

    def __init__(self, stage):
        self.stage, self.rows, self.piped, self.seeds = stage, {}, [], {}

    def do(self, owner, leaf, args, kwargs, told, pinned):
        """做一次存取，返回给回去的值。told是剧本写好的回答，pinned表示专门写给这一回的。不归这里管的返回_MISSING。"""
        home, piped, _ = owner.partition(PIPE)
        if piped and leaf == "execute":
            out, self.piped = self.piped, []
            return out if told is _MISSING else told
        value = self._one(home, leaf, args, kwargs, told, pinned) if args else _MISSING
        if piped:
            self.piped.append(True if value is _MISSING else value)
            return _MISSING  # 排进管道的动作，结果要等execute才给
        return value

    def _until(self, life, unit=1):
        return self.stage.clock + (life.total_seconds() if _kind_name(life) == "timedelta" else float(life)) / unit

    def _one(self, home, leaf, args, kwargs, told, pinned):
        key, rest, rows = (home, short(args[0])), args[1:], self.rows
        row = rows.get(key)
        if row and row[1] is not None and self.stage.clock >= row[1]:
            row = rows.pop(key) and None
        if leaf in COUNTS:
            value = told if type(told) in (int, float) else (row[0] if row else 0) + COUNTS[leaf] * _amount(args, kwargs)
            rows[key] = [value, row[1] if row else None]
            return value
        if told is not _MISSING and not pinned and leaf in READS and told is not None:
            mark = json.dumps(encode(told), sort_keys=True, ensure_ascii=False, default=str)
            if self.seeds.get(key) == mark:  # 和上回说的是同一份：它要是已经过期或者被删掉，就读不到了
                told = _MISSING if not row else told
            else:
                self.seeds[key], rows[key] = mark, [told, row[1] if row else None]
                return told
        if leaf in LEFT and type(told) in (int, float) and row and row[1] is None and key in self.seeds:
            row[1] = self._until(told, 1000 if leaf == "pttl" else 1)
            return told
        if told is not _MISSING and (pinned or not row) and leaf in READS | HAS | LEFT:
            return told
        if leaf in READS:
            return row[0] if row else rest[0] if rest else kwargs.get("default")
        if leaf in {"setex", "psetex"} and len(rest) > 1:
            rows[key] = [rest[1], self._until(rest[0], 1000 if leaf == "psetex" else 1)]
        elif (leaf in WRITES or leaf in ONCE) and (rest or "value" in kwargs):
            once = leaf in ONCE or kwargs.get("nx")
            if once and row:
                return None if leaf in WRITES else False
            life = next(((kwargs[n], unit) for n, unit in LIVES if kwargs.get(n) is not None), (rest[1],) if len(rest) > 1 and rest[1] is not None else None)
            rows[key] = [rest[0] if rest else kwargs["value"], self._until(*life) if life else None]
            if once and told is _MISSING:
                return True
        elif leaf in DROPS:
            for name in args:
                rows.pop((home, short(name)), None)
        elif leaf in HAS:
            return bool(row)
        elif leaf in {"expire", "pexpire"} and rest:
            if row:
                row[1] = self._until(rest[0], 1000 if leaf == "pexpire" else 1)
        elif leaf in LEFT:
            return -2 if not row else -1 if row[1] is None else _whole((row[1] - self.stage.clock) * (1000 if leaf == "pttl" else 1))
        elif leaf in BOXED:
            empty, act_on = BOXED[leaf]
            box = row[0] if row and isinstance(row[0], empty) else empty()
            value = act_on(box, *rest, **kwargs)
            if box:
                rows[key] = [box, row[1] if row else None]
            else:
                rows.pop(key, None)
            return value
        return told


def _here():
    """眼下执行到的那一层学生代码。"""
    frame = sys._getframe(2)
    while frame is not None and frame.f_code.co_filename != STUDENT:
        frame = frame.f_back
    return frame


def _nested(frame):
    """这个函数现在套了几层。"""
    code, depth = frame.f_code, 0
    while frame is not None:
        depth, frame = depth + (frame.f_code is code), frame.f_back
    return depth


def _line_now():
    return getattr(_here(), "f_lineno", 0)


def _in_coroutine():
    """眼下这一行是不是写在async def里。同一个外部调用，协程里要等，普通函数里直接用。"""
    frame = _here()
    return frame is None or bool(frame.f_code.co_flags & 0x280)


def _handed(kwargs):
    """User(name=x)以后再读.name，读到的就是x。Popen(stdout=PIPE)这样传的是一个约定好的记号，读到的是别的东西，不算。"""
    return {k: v for k, v in kwargs.items() if not callable(v) or isinstance(v, (Probe, Fake)) and not _leaf(v._pp_path).lstrip("_")[:1].isupper()}


ARRAYS = frozenset("numpy torch pandas tensorflow jax cupy scipy polars pyspark dask xarray".split())
SCALARS = frozenset(  # 这几样给回来的是普通的列表、数、字典
    "shape size ndim columns index dtype dtypes name names tolist to_list to_dict item items keys iterrows itertuples load state_dict param_groups parameters named_parameters children modules grad unique".split()
)


def blanks(tree):
    """对象里一开始写着None、等别处来填的那些属性；以及每个属性名是从谁身上取的。方法里会把它改回None的不算。"""
    empty, reset, owners = set(), set(), {}
    for made in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        for part in made.body:
            method = isinstance(part, DEFS) and part.name != "__init__"
            for n in ast.walk(part):
                for target in (n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else []):
                    if isinstance(n.value, ast.Constant) and n.value.value is None:
                        (reset if method else empty).add(ast.unparse(target) if isinstance(target, ast.Attribute) else f"self.{ast.unparse(target)}")
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute):
            owners.setdefault(n.attr, set()).add(ast.unparse(n.value))
    return empty - reset, owners


def arrayish(tree, entry, homes):
    """哪几个参数标注的全是数组这一类：x: np.ndarray，x: Union[np.ndarray, torch.Tensor]。"""
    owner, _, name = entry.rpartition(".")
    body = next((n.body for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner), tree.body)
    made = next((n for n in body if isinstance(n, DEFS) and n.name == name), None)

    def kinds(note):
        if isinstance(note, ast.Constant) and isinstance(note.value, str):
            try:
                note = ast.parse(note.value, mode="eval").body
            except SyntaxError:
                return [""]
        if isinstance(note, ast.BinOp):
            return [*kinds(note.left), *kinds(note.right)]
        if isinstance(note, ast.Subscript) and _tail(note.value) in {"Union", "Optional", "Annotated"}:
            return [k for part in (note.slice.elts if isinstance(note.slice, ast.Tuple) else [note.slice]) for k in kinds(part)]
        return [] if isinstance(note, ast.Constant) and note.value is None else [homes.get(_root(ast.unparse(note)), "")]

    args = [*made.args.posonlyargs, *made.args.args, *made.args.kwonlyargs] if made else []
    return frozenset(a.arg for a in args if a.annotation and (found := kinds(a.annotation)) and all(k in ARRAYS for k in found))


STERN = {"decimal": ("Decimal",), "fractions": ("Fraction",), "uuid": ("UUID",), "ipaddress": ("ip_address", "ip_network", "ip_interface", "IPv4Address", "IPv6Address", "IPv4Network", "IPv6Network")}


EXACT = {"unicodedata": ("normalize", "category", "combining", "name"), "html": ("escape", "unescape"), "textwrap": ("dedent", "indent", "fill", "wrap", "shorten"),
         "urllib.parse": ("quote", "quote_plus", "unquote", "unquote_plus", "urlencode", "urljoin", "urlparse", "urlsplit", "urlunparse", "parse_qs", "parse_qsl"),
         "fnmatch": ("fnmatch", "fnmatchcase"), "shlex": ("quote", "split", "join")}  # 标准库里结果全由传进去的内容决定的，内容都知道就真的算。fnmatch在Windows上不分大小写，按Linux上的来


def stern(imports, table=STERN):
    """标准库里对内容有要求的几个：Decimal("abc")、UUID("1")会报错。代码里叫它什么，对应哪一个。"""
    import importlib

    found = {}
    for node in imports:
        for alias in node.names:
            home = alias.name if isinstance(node, ast.Import) else node.module
            for leaf in table.get(f"{home}.{alias.name}", ()) if isinstance(node, ast.ImportFrom) else ():  # from urllib import parse
                found[f"{alias.asname or alias.name}.{leaf}"] = (f"{home}.{alias.name}", leaf)
            for leaf in table.get(home, ()):
                if isinstance(node, ast.Import) or alias.name == leaf:
                    found[f"{alias.asname or home}.{leaf}" if isinstance(node, ast.Import) else getattr(node, "shown", alias.asname or leaf)] = (home, leaf)
    return {name: getattr(importlib.import_module(home), "fnmatchcase" if leaf == "fnmatch" else leaf) for name, (home, leaf) in found.items()}


def _own_functions(values):
    for value in values:
        if isinstance(value, (list, tuple)):
            yield from _own_functions(value)
        elif isinstance(value, functools.partial):
            yield from _own_functions([value.func, *value.args, *value.keywords.values()])
        elif isinstance(value, types.MethodType) and not isinstance(value.__self__, (Probe, Fake)) or isinstance(value, types.FunctionType) and value.__code__.co_filename == STUDENT:
            yield value


THREADS = frozenset({"threading", "multiprocessing", "concurrent", "queue", "_thread"})


STIRS = frozenset("append appendleft extend insert add update setdefault pop popleft popitem remove discard clear sort reverse put put_nowait set".split())


def _stirs(own):
    """这个函数会改动自己以外的东西：往外面的列表里加、改外面的变量、改对象的属性。"""
    code = getattr(own, "__func__", own).__code__
    return bool(STIRS & {*code.co_names}) or any(op.opname in {"STORE_SUBSCR", "STORE_SLICE", "DELETE_SUBSCR", "STORE_ATTR"} or op.opname == "STORE_DEREF" and op.argval in code.co_freevars for op in dis.get_instructions(code))


def _out_of_sight(stage, path, leaf, args, kwargs):
    """代码把自己写的函数交给线程、线程池去跑，替身不会真的去跑它：它往列表里加了什么、把哪个数加了一，这里都看不到，看不到就不下结论。
    在函数里现造的队列和事件也一样，放进去几个、有没有人叫醒它，替身没有记。"""
    home = stage.program.homes.get(_root(path), "").partition(".")[0]
    if home in THREADS and "(" in path and leaf in {"empty", "full", "qsize", "get", "get_nowait", "is_set", "locked", "wait"}:
        return True
    if home == "io" and "(" in path and any(p.startswith(path + "()") and "v" in s for p, s in stage.facts.items()):
        return True  # 里面有什么是前面写进去的，不能另外指定
    away = home in THREADS or leaf in {"submit", "run_in_executor"}
    if away and leaf == "join" and stage.lent:
        return True
    for own in _own_functions([*args, *kwargs.values()]):
        if not away or not _stirs(own):
            continue
        if isinstance(own, types.FunctionType):  # 改的是交给它的东西，或者是它从外面带进去的
            held = [*(c.cell_contents for c in own.__closure__ or () if c != types.CellType()), *(own.__defaults__ or ()), *args, *(kwargs.get("args") or ()), *kwargs.values()]
            if any(isinstance(h, (list, dict, set)) for h in held) or "STORE_DEREF" in {op.opname for op in dis.get_instructions(own)}:
                return True
        elif leaf[:1].isupper():
            stage.lent = True  # 自己的方法在另一个线程里跑，不等它就看不到它改了什么
        else:
            return True
    return False


def _turned_down(real, args, kwargs):
    """这样的内容，标准库收不收说不准，或者根本不收。"""
    if real is None:
        return False
    try:
        real(*args, **kwargs)
    except Exception:
        return True
    return False


class Stage:
    """一次实跑。facts是剧本：每个路径取什么值、哪次调用失败。时间是虚拟的，等待不占真实时间。

    给了start就是一连串调用：前几次留下的东西后一次看得到，每一次各有自己的剧本script。
    """

    len_, range_ = staticmethod(len), range
    unsent = {}
    lent, recast = False, frozenset()  # lent：自己的方法交给别的线程去跑了；recast：创建对象时传进来、对象里却没有原样留着的
    sleep = worn = None
    used = property(lambda self: {})
    knobs = property(lambda self: self.facts)

    def __init__(self, program, facts, fixed, touched, handled, limit, start=None, epoch=None):
        self.base, facts = facts, facts if start is None else dict(facts)
        self.program, self.facts, self.fixed, self.touched, self.handled = program, facts, fixed, touched, handled  # touched按读到的先后排列
        self.script, self.turns, self.sure, self.dialed, self.heard, self.past, self.marks = None if start is None else {}, {}, {}, frozenset(), set(), [], {}
        self.vault, self.given, self.loans, self.kept, self.start = Vault(self), {}, {}, {}, start if start is not None else 1000.0 if epoch is None else epoch
        self.limit, self.steps, self.lines = limit, 0, []
        self.events, self.notes, self.cache, self.calls, self.saved = [], [], {}, {}, {}
        self.flying, self.peak, self.beside, self.classes, self.born = {}, {}, set(), {}, {}
        self.clock, self.quiet, self.me, self.owned = self.start, False, None, set()
        self.hit, self.offered, self.muted, self.gap, self.stuck, self.jam, self.loop, self.over = set(), {}, 0, None, "", "", None, False
        self.asked, self.told, self.tested, self.params = set(), [], set(), []
        self.below, self.filed = {}, [0, 0]
        self.began = {}  # 对象刚造好时，各项简单的状态是多少
        self.flows, self.had = {}, set()  # flows是一个取一个少一个的那些，这次调用开始时还剩什么
        self.slips, self.looped = {}, program.looped  # slips记下每一次报错的原话，用来分清是代码的错还是替身的错
        self.floor, self.missed = 0, False  # 这一次调用从第几条记录开始，有没有记不下的
        self.threw = []  # 别处的函数做出来、又被抛出去的异常
        self.zoned, self.dated, self.minded, self.vague, self.joins, self.optional = False, False, False, False, {}, set()  # 按本机时区换算过、看过今天几号、拿没说清内容的文字去读日期
        self.sound = {}  # 哪几段说不清内容的文字被当成了合法的JSON
        self.penned = set()  # 往里写过东西的那些外部字典
        self.mishaps, self.built, self.forks = [], {}, {}  # 每一次抛出来的错，依次记着；同一个外部的类用不同参数造出来的各是一个；同一个说法指的是由哪几种参数造出来的
        self.known, self.rolled, self.spare = {}, {}, {}  # known是已经弄清来历的报错，rolled是用到的随机函数，spare是没有多传东西的*args和**kwargs
        self.limits, self.disk, self.written = {}, {}, set()  # disk：哪些文件已经建出来（True）或者删掉了（False）；written：写进数据库的每一条
        self.same = {}  # User(name=x).name这样，读到的就是造它时按名字传进去的
        self.older = set()  # 造对象时看过几点
        self.moved = False  # 函数自己等过，时钟在这次调用里往前走了
        self.ticked, self.apart, self.unlike = set(), {}, {}  # 会影响结果、剧本里却没有的：看过几点、哪两个传入的东西被当成不相等、哪个被当成不是某种类型

    def begin(self):
        """模块载入和构造函数里的动作不算在这次调用里。"""
        for box in (self.events, self.notes, self.calls, self.saved, self.flying, self.peak, self.beside, self.told):
            box.clear()
        self.clock, self.steps, self.floor, self.ticked = self.start, 0, 0, set()

    def now(self, name):
        """代码自己读了时钟。"""
        (self.older if self.quiet else self.ticked).add(name)
        return self.clock

    def cue(self, script):
        """轮到下一次调用：换上这一次的剧本，外部调用重新从第一回数起，时间接着走。"""
        self.script, self.steps, self.lines, self.heard = script, 0, [], set()
        for box in (self.events, self.notes, self.told, self.turns, self.given):
            box.clear()

    def miss(self, path, kind, like=None):
        self.gap = self.gap or Unscripted(path, kind, like)
        raise self.gap

    def want(self, *_):
        """探查时用来登记线索，实跑不需要。"""

    def get(self, path):
        return self.give(path)

    def print_(self, *args, **_):
        self.event("print", "print", printed(args))

    def event(self, kind, path, detail=""):
        if self.quiet or self.jam or _root(path) in QUIET:
            return
        if len(self.events) - self.floor < EVENT_LIMIT:
            self.events.append([kind, path, clip(detail, DETAIL_LIMIT)])
        else:
            self.missed = True

    def spec(self, path):
        key = path if path in self.facts else _plain(path)
        found = self.facts.get(key)
        if found is not None:
            if self.muted:
                self.offered[key] = 1
            else:
                self.hit.add(key)
        return found

    origins = property(lambda self: self.program.origins)

    def homes_of(self, path):
        return _library(path, self.program.homes, self.origins)

    def mark(self, path):
        """字典里的这一项真的被读到了。"""
        for base in {path, _plain(path)}:
            self.hit.update(k for k in self.offered if k.startswith(base) and not re.sub(r"\[\d+\]", "", k[len(base):]))

    def differ(self, a, b):
        """两个传入的东西被当成不相等。内容没有写明的话，看的人不知道它们不相等。"""
        if not self.quiet:
            self.apart[a, b] = 1

    def told_of(self, name):
        """从别处导入的这个名字，剧本里写明了是什么值。"""
        return self.facts.get(name, {}).keys() & {"v", "n", "d"} or any(k.startswith(name + "[") for k in (*self.facts, *self.touched))

    def called(self, path):
        """剧本里这条路径是被当作外部调用的。"""
        return _plain(path) in self.dialed or path + "()" in self.touched or any(p.startswith((path + "(", "!" + path)) for p in self.facts)

    def _children(self, path):
        """剧本里提到过的下一层下标：键 → 完整路径。"""
        for rank, told in enumerate((self.facts, self.touched)):  # 循环里一次次对外调用时，剧本有几千条，只看新添的
            if len(told) > (done := self.filed[rank]):
                self.filed[rank] = len(told)
                for at, p in enumerate(list(told)[done:], done):
                    last = p.rfind("]", 0, -1) if p.endswith("]") else len(p)
                    for cut in (i for i in range(last + 1, len(p)) if p[i] == "["):
                        self.below.setdefault(p[:cut], []).append((rank, at, p[cut + 1: -1]))
        bare, out = _plain(path), {}
        rows = [*self.below.get(path, ()), *(self.below.get(bare, ()) if bare != path else ())]
        for _, _, inner in sorted(rows) if len(rows) > 1 else rows:
            key = KEYS[inner] if inner in KEYS else self._key(inner)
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
            value = read(ast.parse(re.sub("‹([^‹›]*)›", hold, text), mode="eval").body)
        except (ValueError, SyntaxError, IndexError):
            return _MISSING
        if not refs and isinstance(value, (str, int)):
            KEYS[text] = value
        return value

    def give(self, path):
        if path not in self.cache:
            self.cache[path] = self.build(path, self.spec(path) or {})
        return self.cache[path]

    def build(self, path, spec):
        if "x" in spec:
            value = make_class(spec["x"])
        elif "both" in spec:
            value = Fake(path, self)
        elif "v" in spec:
            value = spec["v"].encode() if "raw" in spec or _raw_text(self.program, path, spec) else _fresh(spec["v"])
        elif "n" in spec:
            value = self._row([f"{path}[{i}]" for i in range(spec["n"])])
        else:
            children = self._children(path)
            names = {k: p for k, p in children.items() if isinstance(k, (str, tuple, Fake))}
            if "d" in spec or names:
                for name in key_names(spec):
                    names.setdefault(name, f"{path}[{name!r}]")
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
            return set(value) if spec.get("as") == "set" else Rows(value) if _leaf(path) in self.program.streams else Opened(value) if _plain(path).endswith(")") and _leaf(path) in self.program.opened else Line(value) if self.program.queues else value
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
                        said = self.facts[key]
                        if said == {"v": _sample_text(key)}:
                            said = {"v": _sample_text(mine)}
                        elif key == model and set(said) == {"v"} and type(_raw(said["v"])) in (int, float):  # 一串数里没说明的那几个依次变化，不跟着全写成一样
                            said = {"v": _tidy(_raw(said["v"]) + _index_of(path[path.rindex("["):]) - _index_of(model[model.rindex("["):]))}
                        self.facts[mine] = said
        return [self.give(p) for p in paths]

    def _there(self, key, child, path):
        said = self.facts.get(f"{short(key)} in {_plain(path)}")
        return "absent" not in (self.facts.get(child) or self.facts.get(_plain(child)) or {}) and said != {"v": False}

    def answer(self, path, args, kwargs):
        """外部调用：按剧本回应。要等待的调用在真正开始执行时才算发生。"""
        if (known := _worked_out(path, self.program.homes, self.program.exact, args, kwargs)) is not None:
            return known
        self.vague |= not self.quiet and path in self.program.exact and any(isinstance(a, Fake) and _plain(a._pp_path) in self.params for a in args)  # 这里只收文字，参数却当成了说不清的东西
        leaf = _leaf(path)
        self.vague |= not self.quiet and _out_of_sight(self, path, leaf, args, kwargs)
        self.vague |= not self.quiet and bool(DECODED.search(_plain(path).rpartition(".")[0]))  # JSON解析出来的只有字典、列表、文字和数，它们的方法不是对外调用
        shown = ", ".join([*(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())])
        if _root(path) in QUIET:
            if not self.quiet and len(self.notes) < 20:
                self.notes.append([leaf, clip(shown, TEXT_LIMIT)])
            return Fake(path + "()", self)
        if self.quiet or not self.program.later(path) or _plain(path) in self.program.plainly and not _in_coroutine():
            return self._respond(path, leaf, shown, args, kwargs, False)[0]
        job = self._run(path, leaf, shown, args, kwargs)
        return Reply(job) if leaf in self.program.entered else job

    def _respond(self, path, leaf, shown, args, kwargs, soon):
        count = self.calls[path] = self.calls.get(path, 0) + 1
        nth = f"{path}()#{count}" if count > 1 or self.script is not None else f"{path}()"
        plain = _plain(path)
        if not self.quiet and ((_line_now(), leaf) in self.program.unpacked or "." in path and "(" not in path and _root(path) in PURE & self.program.modules):
            self.vague = True
        if leaf[:1].isupper() and "." not in path:
            value, ways = self.give(f"{leaf}(…)" if shown else nth), self.built.setdefault(f"{leaf}(…)", {})
            if kwargs:
                self.limits[f"{leaf}(…)"] = kwargs
            if shown and isinstance(value, Fake) and shown not in ways:
                ways[shown] = Fake(value._pp_path, self)
                vars(ways[shown]).update(_pp_from=shown, _pp_with=_handed(kwargs))
            self.vague |= not self.quiet and _turned_down(self.program.stern.get(path), args, kwargs)
            return ways.get(shown, value), None, False
        self.event("call", path, shown)
        if leaf == "wait_for_timeout" and args and type(_raw(args[0])) in (int, float):  # Playwright的page.wait_for_timeout(3000)，等3000毫秒
            self.pass_time(_raw(args[0]) / 1000)
        book, turn = (self.facts, count) if self.script is None else (self.script, self._cast(plain, nth))
        key = next((k for k in (f"!{plain}#{turn}", f"!{plain}") if k in book), None)
        spec = book[key] if key else {}
        if key:
            (self.hit if self.script is None else self.heard).add(key)
        error = make_exception(spec["raise"], self) if "raise" in spec else None
        hang = "hang" in spec
        if not self.quiet and not self.jam:
            self.told.append([path, count, spec if key else None] if self.script is None else [plain, turn, spec if key else None, nth])
        if kwargs:
            self.limits[nth] = kwargs
        if hang and (waits := _patience(path, self, kwargs)) is not False:
            self.vague |= waits is None and not self.quiet
            error, hang = _too_late(path, self, kwargs), False
            if error is None or isinstance(error, Late) and self.program.follows:
                self.vague |= not self.quiet and not self.program.follows
                error = make_exception(next((h for h in self.handled if "timeout" in h.lower()), "TimeoutError"), self)
        if soon and error is not None and "hang" in spec and self.program.races and (own := IMPATIENT.get(self.homes_of(path))):
            told = kwargs.get("timeout", self.origins.get(path.rpartition(".")[0], (0, ...))[1])
            error = error, told if type(told) in (int, float) else own
        if soon:
            return (None if error or hang else self._recall(path, nth, leaf, args, kwargs)), error, hang
        if error is not None:
            raise error
        if hang:
            self.jam = plain  # 同步的调用卡住，整个程序就停在这一行：finally、except:里写的都轮不到，也没有谁能把它接住
            raise Hang(plain)
        self.vague |= not self.quiet and _turned_down(self.program.stern.get(path), args, kwargs)
        self.vague |= not self.quiet and (path in {"abort", "ctx.abort", "ctx.fail", "ctx.exit", "context.abort"} or path == "self.retry" and "." not in self.program.entry)  # 别处来的abort、Celery任务里的self.retry、click和gRPC的ctx.abort也不会回来，可抛出什么看不到
        self.vague |= not self.quiet and leaf == "shuffle" and any(isinstance(a, list) and len(a) > 1 for a in args)  # rng.shuffle(rows)就地打乱，打乱成什么样说不准
        if not self.quiet and leaf in {"writerow", "writerows"} and "DictWriter" in path and self.program.homes.get(_root(path)) == "csv" and args:
            self.vague |= any(isinstance(row, (list, tuple, str, int, float)) for row in ([args[0]] if leaf == "writerow" else args[0] if isinstance(args[0], (list, tuple)) else ()))  # 它只收字典
        value = self._recall(path, nth, leaf, args, kwargs)
        self.vague |= not self.quiet and self._at_odds(path, leaf, args, value)
        return value, None, False

    def _at_odds(self, path, leaf, args, value):
        """前面已经删掉、移走的文件，后面又打得开；前面建出来的，后面又说没有；同样的主键写进去两次都成功。磁盘和数据库不会这样。"""
        owner, home, given = path.rpartition(".")[0], self.homes_of(path), [_raw(a) for a in args]
        if home == "numpy" and re.fullmatch(r"u?int\d*|float\d*", leaf) and given and type(given[0]) in (int, float):  # numpy.uint32(0.7)就是0
            return type(_raw(value)) not in (int, float) or _raw(value) != (float(given[0]) if leaf.startswith("float") else int(given[0]))
        if DRAWS.search(_bare(path)) and type(value := _raw(value)) in (int, float, str, bool, type(None)):
            if leaf in {"uniform", "randint", "triangular"} and len(given) > 1 and all(type(g) in (int, float) for g in (value, *given[:2])):
                return not min(given[:2]) <= value <= max(given[:2])
            return leaf == "choice" and bool(given) and isinstance(given[0], (list, tuple, str)) and value not in given[0]
        if given and type(given[0]) in (list, tuple) and not given[0] and isinstance(value, (list, tuple)) and value and not LOOKS_UP.match(leaf):
            return True  # 传进去的是空列表，交回来的却有东西
        if leaf == "nth" and given and type(given[0]) is int and type(count := (self.facts.get(owner + ".count()") or self.facts.get(_plain(owner) + ".count()") or {}).get("v")) is int:
            return given[0] >= count  # 总共就这么几个，再往后的那一个点不了，也读不到
        if home == "os" and leaf == "walk" and isinstance(value, list) and len(value) > 1:
            tops = [_raw(row[0]) for row in value]
            return all(type(t) is str for t in tops) and (len(set(tops)) < len(tops) or not all(t.rpartition("/")[0] == tops[0] and t.rpartition("/")[2] in value[0][1] for t in tops[1:]))
        if given and type(given[0]) is str and given[0] == "" and leaf in EMPTY_FAILS and (home in {"os", "shutil"} or path == "open"):
            return True
        if leaf in {"execute", "executemany"} and args and re.match(r"\s*insert\s+into\b", str(args[0]), re.I):
            again = (str(args[0]), *(short(a) for a in args[1:])) in self.written
            self.written.add((str(args[0]), *(short(a) for a in args[1:])))
            table = re.escape(re.match(r"\s*insert\s+into\s+(\S+?)\s*(?:\(|\s|$)", str(args[0]), re.I)[1]) if re.match(r"\s*insert\s+into\s+(\S+?)\s*(?:\(|\s|$)", str(args[0]), re.I) else "$^"
            return again and not re.search(r"\bon\s+conflict\b", str(args[0]), re.I) and bool(re.search(r"IntegrityError|UniqueViolation|DuplicateKey", self.program.source) or re.search(
                rf"create\s+table\s+(?:if\s+not\s+exists\s+)?{table}\b(?:(?!create\s+table)[\s\S])*?(?:primary\s+key(?!\s+autoincrement)|\bunique\b)", self.program.source, re.I))
        if home in {"os", "shutil", "zipfile", "tarfile", "aiofiles"} or path == "open":
            names = [short(a) for a in args]
        elif leaf in DISK_GONE | DISK_ASKS | DISK_USES and not args[1:] and (home == "pathlib" or PLACE.search(_plain(owner)) or leaf in {"unlink", "rmdir", "is_file", "is_dir", "read_text", "read_bytes"}):
            names = [f"‹{owner}›", *(short(a) for a in args)]
        else:
            return False
        if not names:
            return False
        first, was = names[0], self.disk.get(names[0])
        if leaf in DISK_ASKS:
            return was is not None and type(value) is bool and value is not was and not (leaf in {"isdir", "is_dir", "isfile", "is_file"} and was)
        makes = leaf in {"makedirs", "mkdir", "touch", "write_text", "write_bytes"} or leaf == "open" and any(isinstance(a, str) and set(a) & set("wax") and len(a) < 4 for a in args[0 if path != "open" and home != "aiofiles" else 1:])
        clash = was is False and not makes
        if leaf in DISK_GONE:
            self.disk[first] = False
            if leaf in {"rename", "replace", "move", "renames"} and len(names) > 1:
                self.disk[names[1]] = True
        elif makes:
            self.disk[first] = True
        elif leaf in {"copy", "copy2", "copyfile", "copytree"} and len(names) > 1:
            self.disk[names[1]] = True
        return clash

    def _cast(self, plain, nth):
        """这个外部调用在这一次里是第几回。剧本给它写了结果时，落到它自己的编号上。"""
        turn = self.turns[plain] = self.turns.get(plain, 0) + 1
        for base in (f"{plain}()#{turn}", f"{plain}()"):
            mine = {k: v for k, v in self.script.items() if k == base or k.startswith((base + ".", base + "["))}
            if mine:
                self.facts.update({nth + k[len(base):]: v for k, v in mine.items()})
                self.sure[nth] = base
                self.heard.update(mine)
                break
        return turn

    def _recall(self, path, nth, leaf, args, kwargs):
        """写进去的东西读得回来，记的数会往上加。剧本单独说了这一次读到什么时听剧本的。"""
        if self.script is not None:
            return self._live(path, nth, leaf, args, kwargs)
        owner = path.rpartition(".")[0]
        if owner and args:
            key, free = (owner, short(args[0])), nth not in self.fixed
            if leaf in COUNTS and free and type(self.saved.get(key)) in (int, float):
                self.saved[key] += COUNTS[leaf] * _amount(args, kwargs)
                self.told[-1][2] = {"kept": self.saved[key]}
                return self.saved[key]
            if leaf in COUNTS:
                self.saved[key] = value = self.give(nth)
                return value
            if (leaf in WRITES or leaf in ONCE) and (len(args) > 1 or "value" in kwargs):
                if (leaf in ONCE or kwargs.get("nx")) and free and self.saved.get(key) is not None:
                    self.told[-1][2] = {"kept": None if leaf in WRITES else False}
                    return self.told[-1][2]["kept"]
                value = self.give(nth)
                if value is not None and value is not False or leaf in WRITES and not kwargs.get("nx"):
                    self.saved[key] = args[-1] if leaf == "setex" else args[1] if len(args) > 1 else kwargs["value"]
                return value
            if leaf in DROPS:
                self.saved[key] = None
            elif leaf in READS and key in self.saved and free:
                self.told[-1][2] = {"kept": encode(self.saved[key])}
                return self.saved[key]
        return self.give(nth)

    def _live(self, path, nth, leaf, args, kwargs):
        """一连串调用里，时钟会走，存进去的读得回来，改动过的对象下次读到的还是它。剧本写明了这一次的，听剧本的。"""
        plain, owner, told = _plain(path), _plain(path.rpartition(".")[0]), self.sure.get(nth)
        if leaf.strip("_") in TICKS and not args and not kwargs and told is None and self._counts(plain + "()"):
            return self._note(plain, _whole(self.clock))
        if owner.partition(PIPE)[0] in self.program.habits["vaults"]:
            said = _MISSING if told is None else self.give(nth)
            value = self.vault.do(owner, leaf, args, kwargs, said, "#" in (told or ""))
            if value is not _MISSING:
                return self._note(plain, value, value is said)
        key = plain, *(short(a) for a in args), *(f"{k}={short(v)}" for k, v in kwargs.items())
        if told is None and key in self.kept:
            return self.kept[key]
        value = self.give(nth)
        self.loans[nth] = key, value
        if told is not None:
            self.given.setdefault(plain, {})[str(self.turns.get(plain, 1))] = encode(value)
        return value

    def _counts(self, path):
        """这个取值是数，而不是一个还要往下取属性的对象。"""
        return type(self.base.get(path, {}).get("v", 0)) in (int, float) and not any(k.startswith((path + ".", path + "[")) for k in (*self.base, *self.touched))

    def _note(self, plain, value, asked=False):
        """外部真实算出来的回答不是布置，另外记下。asked表示这一次给回什么是剧本写明的，要说给人听。"""
        self.told[-1][2] = {"given" if asked else "kept": encode(value)}
        self.given.setdefault(plain, {})[str(self.turns.get(plain, 1))] = encode(value)
        return value

    def touch(self, path):
        """外部给回来的对象被改动了，以后用同样的参数去读，读到的还是它。"""
        for home, (key, value) in self.loans.items():
            if path == home or path.startswith((home + ".", home + "[")):
                self.kept.setdefault(key, value)

    async def _outlast(self, error, seconds):
        import asyncio

        await asyncio.sleep(seconds)
        return error

    async def _run(self, path, leaf, shown, args, kwargs):
        name = _plain(path)
        value, error, hang = self._respond(path, leaf, shown, args, kwargs, True)
        self.flying[name] = self.flying.get(name, 0) + 1
        self.peak[name] = max(self.peak.get(name, 0), self.flying[name])
        self.beside |= {(*sorted((name, other)),) for other, n in self.flying.items() if n and other != name}
        try:
            await _Breath()
            if isinstance(error, tuple):  # 库自己的期限和外面的期限，先到的那个算数
                error = await self._outlast(*error)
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
                self.vague |= _nested(frame) > 50  # 一层套一层地调用自己，真的运行时会先报RecursionError
                raise Stop()
        elif event == "exception" and not self.vague:
            self.blame(*arg[1:])
        return self.trace

    def sifted(self, value):
        """match按形状挑分支。没说清是什么的东西哪一种形状都不像，落到最后一支不是代码的表现。"""
        self.vague |= not self.quiet and _strange(value)
        return value

    def blame(self, error, trace):
        """报错刚冒出来的时候，看它是代码自己的，还是替身、没有值的常量、沙箱缺的东西引起的。后一种就算被代码自己的except接住，接着走的也不是平时会走的路，这个情形不算数。"""
        if self.quiet or not isinstance(error, Exception) or isinstance(error, (StopIteration, StopAsyncIteration)) or id(error) in self.known:
            return
        self.known[id(error)] = error  # 往外经过每一层都会再报一次，只看第一次
        self.vague = _ours(error, trace, self.program.raises) or _miscast(error, self)

    def pass_time(self, seconds):
        """时钟往前走。等到猴年马月的退避，实际上就是停不下来。"""
        self.clock += max(0, seconds)
        self.moved |= seconds > 0 and not self.quiet
        if self.clock - self.start > FOREVER:
            self.over = True
            raise Stop()

    def drive(self, job):
        """协程交给标准库的事件循环去跑，结束后收走没人等的任务。"""
        if not isinstance(job, types.CoroutineType):
            return job
        import asyncio

        loop = self.loop = virtual_loop(self)
        watch, loop.born = sys.gettrace(), []
        try:
            return loop.run_until_complete(job)
        except (Hang, Stop):
            sys.settrace(None)
            self.quiet = True
            for task in [t for t in loop.born if not t.done()]:  # 停在半路的当场收掉。留给垃圾回收的话，finally里的动作什么时候记进来，各个Python版本不一样
                task._log_destroy_pending = False
                with contextlib.suppress(BaseException):
                    task.get_coro().close()
            self.quiet = False
            _LOOP.clear()
            raise
        finally:
            if _LOOP and (left := [t for t in loop.born if not t.done()]):
                sys.settrace(None)
                self.quiet = True
                for task in left:
                    task.cancel()
                loop.run_until_complete(asyncio.gather(*left, return_exceptions=True))
                self.quiet = False
            if sys.gettrace() is not watch:  # 开关一次要重新整理所有代码，没动过就不再设
                sys.settrace(watch)


def guess(path, kind, like, recurs=False):
    """剧本里缺的取值按固定规则补上，和探查时用的是同一套规则。"""
    if kind == "items" and like is None and _deep(path, recurs):
        return {"n": 0}
    if kind == "above":
        step = 1 if isinstance(like, int) or float(like).is_integer() else 0.1
        return {"v": _tidy(_raw(like) + step)}
    if kind in {"like", "text"} and MEMBER.fullmatch(_plain(path)) and (kind == "text" or isinstance(like, str)):
        return {"v": _leaf(path)}
    if kind == "like":
        return {"v": _raw(like)} if isinstance(like, (bool, int, float, str)) else {"o": 1}
    if kind == "number":
        return {"v": _sample_number(path)}
    if kind in {"yes", "exit"}:
        return {"v": True if kind == "yes" else 1}
    if kind == "text":
        return {"v": _sample_text(path)}
    if kind == "set":
        return {"n": 2, "as": "set"}
    if kind == "items":
        need = like + 1 if isinstance(like, int) and not isinstance(like, bool) and like >= 0 else 1
        return {"n": max(need, 1 if "(" in path else 2)}
    return {"d": 1} if kind == "names" else {"d": 1, "size": 2}


_LOOP, KEYS = [], {}


def virtual_loop(stage):
    """事件循环是标准库自己的，只有时钟是假的：没有别的事可做时，时间直接跳到下一个定时点；连定时点都没有，就是永远等下去。"""
    if not _LOOP:
        import asyncio
        import logging
        import math
        import warnings

        class Clock:
            stage = loop = None

            def select(self, timeout=None):
                if timeout is None:
                    raise Hang(self.stage.stuck)
                if timeout > 0:  # 标准库每次最多等一天，退避几十次的等待要醒上百万回，所以一步跳到那一刻
                    self.stage.pass_time(self.loop._scheduled[0].when() - self.stage.clock)
                return ()

            def close(self):
                """没有真的占用系统资源。"""

        class Loop(asyncio.BaseEventLoop):
            _clock_resolution = property(lambda self: max(1e-9, 2 * math.ulp(self.time())), lambda self, _: None)  # 时钟走得很远以后，小数位装不下一点点等待，照样要能到点

            def time(self):
                if sys._getframe(1).f_code.co_filename == STUDENT:
                    self._selector.stage.now(self._selector.stage.program.loop_clock)
                return self._selector.stage.clock

            def create_task(self, *args, **kwargs):
                """这一趟起了哪些任务，自己记着。问标准库要的话，要把历次没收走的都翻一遍。"""
                task = super().create_task(*args, **kwargs)
                self.born.append(task)
                return task

            def _process_events(self, events):
                """没有真实的网络事件。"""

            def _write_to_self(self):
                """只有一个线程，不需要唤醒。"""

        logging.getLogger("asyncio").disabled = True
        warnings.simplefilter("ignore")
        loop = Loop()
        loop._selector = Clock()
        loop._selector.loop = loop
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
    def tell(name):
        return lambda: stage.now("time." + name)

    def pause(seconds=0):
        stage.event("sleep", "sleep", short(seconds))
        stage.pass_time(float(seconds))

    base["time"] = Namespace("time", time=tell("time"), monotonic=tell("monotonic"), perf_counter=tell("perf_counter"), sleep=pause, strftime=base["time"].strftime)
    if "asyncio" not in names:
        return base
    import asyncio

    async def asleep(seconds=0, result=None):
        stage.event("sleep", "sleep", short(seconds))
        return await asyncio.sleep(seconds, result)

    async def to_thread(function, *args, **kwargs):
        await _Breath()
        try:
            return function(*args, **kwargs)
        except Hang as error:  # 卡住的是那个线程，事件循环还在转，等它的人可以等到超时
            stage.stuck, stage.jam = str(error), ""
        await asyncio.get_running_loop().create_future()

    def create_task(job, **_):
        stage.event("call", "asyncio.create_task", getattr(job, "__name__", SAY["task"]))
        return asyncio.create_task(job)

    def racing(name):
        """几个一起跑，谁先回来说不准，结果跟着先后变的就不能说死。"""
        def run(jobs, **options):
            jobs = list(jobs)
            stage.vague |= not stage.quiet and len(jobs) > 1
            return getattr(asyncio, name)(jobs, **options)

        return run

    base["asyncio"] = Namespace("asyncio", sleep=asleep, run=stage.drive, to_thread=to_thread, gather=asyncio.gather, create_task=create_task,
                                **{n: racing(n) if n in {"as_completed", "wait"} else getattr(asyncio, n) for n in ASYNC_NAMES})
    return base


def _stage_isinstance(stage):
    def test(value, kinds):
        kinds = kinds if isinstance(kinds, tuple) else (kinds,)
        real = tuple(k for k in kinds if isinstance(k, type))
        if real and isinstance(value, real):
            return True
        if not isinstance(value, Fake):
            return False
        flag = f"{_plain(value._pp_path)} 是 {'/'.join(_type_name(k) for k in kinds)}"
        said = stage.spec(flag)
        if said is None and not real and _rivals(stage.program.homes, flag, {**stage.facts, **{_plain(k): {"v": v} for k, v in stage.unlike.items()}}):
            return False
        faulty = all(issubclass(k, BaseException) for k in real)
        if said is None and not stage.quiet and "§" not in value._pp_path and not (real and faulty):
            stage.unlike[f"{value._pp_path} 是 {'/'.join(_type_name(k) for k in kinds)}"] = len(real) < len(kinds)
        return bool(said["v"]) if said else len(real) < len(kinds)

    return test


def _stage_type(value):
    if isinstance(value, Fake):
        return Fake(f"type({_plain(value._pp_path)})", value._pp_stage)
    return dict if isinstance(value, (Page, Bag)) else list if isinstance(value, Line) else str if isinstance(value, Murky) else type(value)


def unfold(program, call, world, supply):
    """调用后返回的是代码里另写的小函数时，接着用下去：装饰器套在替身函数上，再调用套好的那一个。套好的留着，同一个情形里之后每次都调用它。"""
    if program.entry not in program.makers:
        return call

    def own(value):
        return isinstance(value, types.FunctionType) and value.__code__.co_filename == STUDENT

    def run():
        if world.worn is None:
            value, at, chain = call(), program.entry, 0
            while own(value) and value.__code__.co_qualname in program.makers and chain < 3:
                at, chain = value.__code__.co_qualname, chain + 1
                args, kwargs = supply(value, False)
                value = value(*args, **kwargs)
            on = program.makers[at]
            if on and isinstance(value, (Probe, Fake)) and vars(value)["_pp_path"] == on:  # 有的条件下装饰器把函数原样交回，照样要调用它才看得出表现
                world.worn = {"fn": value, "on": on, "name": on}
                return value()
            if not own(value):
                return value
            world.worn = {"fn": value, "on": program.makers[at] or program.makers.get("~" + value.__code__.co_qualname, ""), "name": value.__code__.co_name}
        if isinstance(world.worn["fn"], (Probe, Fake)):
            return world.worn["fn"]()
        args, kwargs = supply(world.worn["fn"], True)
        return world.worn["fn"](*args, **kwargs)

    return run


def furnish(box, path, stage):
    """给已有的空容器放上剧本里说好的内容。"""
    make = getattr(box, "default_factory", None)
    whole = stage.spec(path) or {}
    if isinstance(whole.get("v"), dict):
        box.clear()
        box.update({k: make(v) if isinstance(make, type) and isinstance(v, list) else v for k, v in _fresh(whole["v"]).items()})
        return
    children = stage._children(path)
    for name in key_names(whole):
        children.setdefault(name, f"{path}[{name!r}]")
    for key, child in children.items():
        if "absent" in (stage.spec(child) or {}) or dict.__contains__(box, key):
            continue
        value = stage.give(child)
        if isinstance(value, Fake) and make is not None:
            value = make()
        (OrderedDict if isinstance(box, OrderedDict) else dict).__setitem__(box, key, make(value) if isinstance(make, type) and isinstance(value, list) and not isinstance(value, make) else value)


def blank(cls):
    """不经过构造函数的空对象。"""
    return cls.__new__(cls) if issubclass(cls, (dict, list, set, tuple, str, int, float, BaseException)) else object.__new__(cls)


def furnish_all(program, env, stage):
    """对象状态和模块级变量按剧本布置成真实的Python对象。"""
    for unit in program.units:
        if not unit[2]:
            settle_box(env, unit[0], unit[0], stage)
    owner = program.entry.rpartition(".")[0]
    if not owner:
        return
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
    me = blank(cls)
    init = None if stage.script is None and isinstance(vars(cls).get(program.entry.rpartition(".")[2]), (staticmethod, classmethod)) else vars(cls).get("__init__")
    if init is not None:
        stage.quiet = True
        args, kwargs, _ = _inputs(init, stage, skip=1, prefix="self.")
        try:
            init(me, *args, **kwargs)
        except (Exception, *LEAVES) as error:  # 构造函数走不完时，用到的属性再按剧本补
            hollow = "NoneType" in str(error) and any(k[5:] in program.habits["inits"] and k[:5] == "self." and v.get("v", 0) is None for k, v in stage.fixed.items() if isinstance(v, dict))  # list(None)
            if any(k.startswith("self.") for k in stage.fixed) and (program.refuses(error) or hollow):
                raise Unsupported("no_scenario") from None  # 特意安排的取值被构造函数挡下了，这样的对象造不出来
        stage.begin()
        stage.quiet = False
    for key in list(vars(me)):
        settle_box(vars(me), key, f"self.{key}", stage)
        if _kind_name(vars(me)[key]) in {"list_iterator", "tuple_iterator", "str_iterator", "str_ascii_iterator"}:
            stage.flows[f"self.{key}"] = list(copy.copy(vars(me)[key]))
    for path, spec in stage.facts.items() if MODE["live"] else ():
        if (field := re.fullmatch(r"self\.(\w+)", path)) and "o" in spec and getattr(me, field[1], 0) is None:  # 说了已经填好的字段，换掉构造时放的None
            vars(me)[field[1]] = stage.give(path)
            stage.tested.add(path)  # 写进情形：它不是空的
    stage.me, stage.had = me, {f"self.{k}" for k in vars(me)}
    stage.began = {f"self.{k}": {"~": _plain(v._pp_path).removeprefix("self.")} if isinstance(v, Fake) else _raw(v) for k, v in vars(me).items() if v is None or isinstance(v, (Fake, int, float, str))}
    if init is not None:
        usual = init.__defaults__ or ()
        passed = {**dict(zip(init.__code__.co_varnames[init.__code__.co_argcount - len(usual):], usual, strict=False)), **(init.__kwdefaults__ or {}), **dict(zip(init.__code__.co_varnames[1:], args, strict=False)), **kwargs}
        stage.recast = {f"self.{k}" for k, v in passed.items() if k not in vars(me) or not _as_given(vars(me)[k], v)}
        code = init.__code__  # def __init__(self, *steps)一个都没传：对象里留着空的，后面又会用到，就要说明
        kept = [k for k, v in vars(me).items() if isinstance(v, (tuple, list, dict)) and not v and len(re.findall(rf"\bself\.{k}\b", program.source)) > 1]
        extra = code.co_varnames[code.co_argcount + code.co_kwonlyargcount:][: bool(code.co_flags & 4) + bool(code.co_flags & 8)]
        if any(re.search(rf"\bself\.{k}\b[^\n=]*=[^\n=]*\b{n}\b", program.source) for k in kept for n in extra):
            stage.unsent = {f"self.{n}": [] if code.co_flags & 4 and not i else {} for i, n in enumerate(extra)}


def _as_given(kept, passed):
    """对象里留着的就是创建时传进来的那一个，或者照抄的一份。self.ttl = ttl * 60、self.tools = {t.name: t for t in tools}都不是。"""
    if kept is passed or isinstance(kept, Fake) and isinstance(passed, Fake) and kept._pp_path == passed._pp_path:
        return True
    if isinstance(kept, (Fake, dict)) or isinstance(passed, (Fake, dict)) or kept is None or passed is None:
        return isinstance(kept, dict) and isinstance(passed, dict) and shape(kept) == shape(passed)
    if isinstance(kept, (list, tuple, set)) and isinstance(passed, (list, tuple, set)):
        return shape(list(kept)) == shape(list(passed))
    return type(_raw(kept)) is type(_raw(passed)) and shape(kept) == shape(passed) if isinstance(kept, (int, float, str)) else False


def dial(program, env, stage, name="", mark=""):
    """备好一次调用。mark是第几步的记号：那一步单独说明的参数用自己的，其余的各次共用同一份。"""
    owner, _, leaf = program.entry.rpartition(".")
    if not owner:
        fn = env[leaf]
        args, kwargs, params = _inputs(getattr(fn, "__wrapped__", fn), stage, mark=mark)
        return unfold(program, lambda: fn(*args, **kwargs), stage, lambda f, last: _more(f, stage, mark if last else "")), params
    cls, me = env[owner], stage.me
    raw = getattr(cls, name, None) if name else vars(cls).get(leaf)
    if isinstance(raw, (property, functools.cached_property)):
        return (lambda: (raw.fget if isinstance(raw, property) else raw.func)(me)), {}
    fn = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
    if not isinstance(getattr(fn, "__wrapped__", fn), types.FunctionType):
        raise Unsupported("no_scenario")
    args, kwargs, params = _inputs(getattr(fn, "__wrapped__", fn), stage, skip=0 if isinstance(raw, staticmethod) else 1, mark=mark)
    lead = [] if isinstance(raw, staticmethod) else [cls if isinstance(raw, classmethod) else me]
    call = lambda: fn(*lead, *args, **kwargs)  # noqa: E731
    return call if name else unfold(program, call, stage, lambda f, last: _more(f, stage, mark if last else "")), params


def _more(fn, stage, mark):
    """里面那个小函数自己的参数，接在原来那些参数后面。"""
    known, owned = stage.params, stage.owned
    args, kwargs, _ = _inputs(fn, stage, mark=mark)
    if not mark:
        stage.params, stage.owned = [*known, *(p for p in stage.params if p not in known)], owned | stage.owned
    return args, kwargs


def _streaming(value):
    """self.text = iter(text)：构造函数存下的是一个取一个少一个的东西，不能换回原来那串文字。"""
    return hasattr(type(value), "__next__") and not isinstance(value, (Probe, Fake))


def settle_box(space, key, path, stage):
    """已有的变量按剧本换成指定的值，容器的种类不变。"""
    value = space.get(key)
    if _streaming(value):
        return
    spec = stage.facts.get(path)
    if isinstance(value, dict) and not (spec and "n" in spec):
        furnish(value, path, stage)
    elif isinstance(value, Fake):
        if value._pp_path != path:
            space[key] = stage.give(path)
    elif spec is not None and "default" not in spec and "o" not in spec and not callable(value):
        given = stage.give(path)
        kind = _kind_name(value)
        if isinstance(value, dict) and isinstance(given, list):  # 传进来的是一串，对象里放的是拿它另做的字典，换不进去
            stage.vague |= path.removeprefix("self.") not in stage.program.habits["inits"]
            return
        space[key] = type(value)(given, value.maxlen) if kind == "deque" and isinstance(given, list) else type(value)(given) if kind in {"set", "tuple"} else given


def _inputs(fn, stage, skip=0, prefix="", mark=""):
    """有默认值又没有特别说明的参数不传，让代码自己的默认值生效。一连串调用里，当前时间这样的参数每次都传那一刻的时间。"""
    code = fn.__code__
    names = code.co_varnames[: code.co_argcount][skip:]
    extra = code.co_varnames[code.co_argcount: code.co_argcount + code.co_kwonlyargcount]
    count = len(fn.__defaults__ or ())
    optional = {*(names[len(names) - count:] if count else ()), *(fn.__kwdefaults__ or {})}
    args, kwargs, params = [], {}, {}
    for name in (*names, *extra):
        path = prefix + name
        own = path + mark if mark and any(k == path + mark or k.startswith((f"{path}{mark}.", f"{path}{mark}[")) for k in stage.facts) else path
        spec = stage.facts.get(own)
        if name in optional and (spec is None or "default" in spec):
            stage.spec(own)
            continue
        ticking = spec is not None and ("tick" in spec or mark and own == path and name in TIMES and type(spec.get("v")) in (int, float))
        value = params[name] = _whole(stage.clock) if ticking else stage.give(own)
        if name in extra or name in optional or kwargs:
            kwargs[name] = value
        else:
            args.append(value)
    if not prefix and not mark:
        stage.params, stage.optional = [*names, *extra], optional
        if code.co_flags & 4 and not optional and code.co_name in stage.program.spreads and stage.spec(rest := code.co_varnames[code.co_argcount + code.co_kwonlyargcount]) and isinstance(more := stage.give(rest), list):
            stage.params.append(rest)
            args += more
        else:
            rest = ""
        spare = code.co_varnames[code.co_argcount + code.co_kwonlyargcount:][: bool(code.co_flags & 4) + bool(code.co_flags & 8)]
        stage.spare.update({n: {} if i or not code.co_flags & 4 else {"~t": []} for i, n in enumerate(spare) if n != rest and n in stage.program.reads})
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
    """情形里的一个取值。外部对象只写代码读过的那几项，同一个列表里的几条写得一样全。一层列表套一层字典就占去两层，层数给少了，最里面读过的那个数就没有写出来。"""
    if isinstance(value, Fake) and depth < 9:
        path, stage = value._pp_path, value._pp_stage
        names = sorted(_read(value, asked) | {k for k in kin if isinstance(k, str) and k.isidentifier() and f"{path}.{k}" in stage.touched})
        there = {n: sketch(stage.give(f"{path}.{n}"), asked, depth + 1) for n in names if "absent" not in (stage.spec(f"{path}.{n}") or {})}
        return {"~": path, **({"f": there} if there else {"t": 1} if path in stage.tested else {})}
    if isinstance(value, Page) and depth < 9:
        me = vars(value)
        read = _read(value, asked) | {k for k in kin if k in me["_pp_first"] or k in me["_pp_gone"]}
        rows = [(k, sketch(v, asked, depth + 1)) for k, v in dict.items(value) if k in read]
        rows += [(k, {"~": f"{me['_pp_path']}[{short(k)}]"}) for k in sorted(kin, key=short) if k not in read and rows]
        gone = [short(k) for k in me["_pp_gone"] if k in read]
        if not rows and not gone:
            return {"~": me["_pp_path"]} if dict.__len__(value) else {}  # 空的字典，写在or {}前面时一个键都没读就换掉了，也要说它是空的
        plain_keys = all(isinstance(k, str) and not k.startswith("~") for k, _ in rows)
        out = {"~at": me["_pp_path"], **(dict(rows) if plain_keys else {"~d": [[encode(k), v] for k, v in rows]})}
        return {**out, "~gone": sorted(gone)} if gone else out
    if type(value) is dict and depth < 9:
        rows = [(k, sketch(v, asked, depth + 1)) for k, v in value.items()]
        return dict(rows) if all(isinstance(k, str) and not k.startswith("~") for k, _ in rows) else {"~d": [[encode(k), v] for k, v in rows]}
    if isinstance(value, Rows):
        value = value._pp_rows
    if isinstance(value, (list, tuple, set)) and depth < 9:
        items = sorted(value, key=short) if isinstance(value, set) else list(value)
        same = frozenset().union(*(_read(v, asked) for v in items))
        rows = [sketch(v, asked, depth + 1, same) for v in items]
        return {"~s": rows} if isinstance(value, set) else {"~t": rows} if isinstance(value, tuple) else rows
    return encode(value)


def _weighed(node):
    """清单里只写了名字、代码又拿它判断过真假的外部对象。不说明它是真是假，照着条件推的人不知道走哪一边。"""
    if isinstance(node, dict):
        if node.get("t"):
            yield node["~"]
        node = list(node.values())
    if isinstance(node, list):
        for inner in node:
            yield from _weighed(inner)


def _unsaid(stage, runs, facts, fresh, hit, listed, shown=""):
    """读到过、会影响结果，清单里却还没有写出来的：外部对象没有某个属性、外部集合有几项、现在几点、两个传入的东西不相等。漏写一条，照着条件推的人就会被冤枉。"""
    told, rows = fresh.hit | fresh.offered.keys(), []
    for path, spec in facts.items():
        if path not in hit or path[0] in "!@" or "default" in spec or "tick" in spec or "§" in path or " in " in path or " 是 " in path or stage.flows and path.startswith("self.") or stage.script is not None and "()" in path:
            continue  # 一连串调用里，外部调用每一步给回什么已经各自写在那一步
        if "both" in spec:
            rows += [{"k": "also", "p": path, "v": {"n": spec["n"]}}] if "n" in spec else []
            continue
        if "absent" in spec and path.endswith("]") and any(path.startswith((p + "[", p + ".")) for p in listed):
            continue  # 整个字典已经列出来了，没列的就是没有
        if path.endswith("]") and "absent" not in spec and any(p.startswith(path[path.rindex("[") + 1: -1] + " in ") and _plain(p.partition(" in ")[2]) == _plain(path[: path.rindex("[")]) and not s.get("v") for p, s in facts.items()):
            continue  # 已经写明没有这个键，改动版里假设它有几项的话不能写在一起
        if spec == {"o": 1} and re.search(r"(?:\.joinpath_[a-p]{8}\(\)|[A-Z]\w*\(…\))$", path):
            continue  # 接出来的路径、造出来的对象，本来就不会没有
        spec = {**spec, "t": 1} if spec == {"o": 1} and path in fresh.tested else spec
        if "o" in spec and path in stage.optional and not any(_root(p) == path for p in listed):
            rows.append({"k": "also", "p": path, "v": spec})  # 平常不传的参数，这次传了
            continue
        if "absent" in spec and not path.endswith("]") or path not in told and spec != {"o": 1}:
            rows.append({"k": "also", "p": path, "v": spec})
    held = {} if stage.script is not None else {name: value for name, value in stage.program.habits.get("held", {}).items()
                                                if not any(p == name or p.startswith((name + ".", name + "[")) for p in (*listed, *(p for p in facts if value is not ... or p in hit)))}
    began = {name: stage.began[name] for name, value in held.items() if value is BEGAN and name in stage.began}
    held = {**{name: value for name, value in held.items() if value is not BEGAN}, **began}
    rows += [{"k": "also", "p": name, "v": {"n": 0}} if value is ... else {"k": "arg", "p": name, "v": value} for name, value in held.items() if value is not CLOCKS]
    rows += [{"k": "arg", "p": name, "v": empty} for name, empty in stage.program.habits.get("blank", {}).items() if not any(_root(k) == name for k in (*listed, *(p for p, s in facts.items() if p in hit and "absent" not in s and s.get("v", 1) is not False)))]
    latest = max(r.clock for r in runs)  # 结果里就写着现在几点，或者从现在算起再过多久；也可能换算成了毫秒
    moving = {"run": 1} if any(r.clock > r.start and stage.script is None or r.moved for r in runs) else {}  # 看完时间又等过，后来再看就不是一开始那个数
    clock = bool(stage.ticked or stage.older) and any("." in n and float(n) >= stage.start or any(stage.start * scale <= float(n) <= latest * scale for scale in (1, 10**3, 10**6, 10**9))
                                       for n in re.findall(r"(?<![\w.])\d{4,}(?:\.\d+)?(?![\w.])", shown))
    if clock and stage.script is not None:
        rows += [{"k": "arg", "p": name + "()", "v": stage.start, **moving} for name in sorted(stage.ticked | stage.older)]
    spoken, places = "\n".join((*(p for r in runs for p in r.asked | r.hit), shown)), []
    joins = list({k: v for run in runs for k, v in run.joins.items()}.items())
    for i, ((base, name), place) in reversed([*enumerate(joins)]):  # 接出来又没人用的不写
        if sum(b == base for (b, _), _ in joins[:i]) < (8 if (base, name) in stage.joins else 3) and place in spoken:
            spoken += "\n" + base
            places.append({"k": "join", "p": place, "by": f"‹{base}› / {name}", "v": {"~": place}})
    rows += reversed(places)
    rows += [{"k": "arg", "p": name, "v": empty} for name, empty in {k: v for r in runs for k, v in r.spare.items()}.items()]  # def f(**options)一样都没传
    rows += [{"k": "same", "p": path, "v": None} for path in {k: 1 for r in runs for k in r.same}]
    rows += [{"k": "luck", "p": name, "v": None} for name in {k: 1 for r in runs for k in r.rolled} if name != "uuid" or "uuid" in shown or any("uuid" in str(k) for k in joins)]
    if any(r.zoned for r in runs):
        rows.append({"k": "zone", "p": "", "v": ZONE})
    if any(r.dated and r.minded for r in runs) or any(r.dated for r in runs) and re.search("2026-?0", shown + json.dumps([s.get("v") for p, s in facts.items() if p in hit], default=str)):
        rows.append({"k": "arg", "p": "datetime.now()", "v": "2026-01-15 09:00:00", **moving})
    if stage.script is None:
        number = clock or any(type(v) in (int, float) for v in began.values()) or any(type(s.get("v")) in (int, float) and "default" not in s and p in hit and p[0] not in "!@" and not (p.startswith("self.") and p[5:] in stage.program.habits["inits"]) for p, s in facts.items())
        rows += [{"k": "arg", "p": name + "()", "v": stage.start, **moving} for name in sorted(stage.ticked | (stage.older if clock else set())) if number]  # 有数字要和当前时间比，才说现在几点
        rows += [{"k": "arg", "p": name, "v": stage.start} for name, value in held.items() if value is CLOCKS and number and stage.ticked]  # self.last = time.monotonic()：和现在差多久，结果就看它
    rows += [{"k": "apart", "p": a, "with": b, "v": None} for run in runs for a, b in run.apart]
    kinds = {path: is_ for run in runs for path, is_ in run.unlike.items()}
    denied = {k.partition(" 是 ")[0] for k, v in (*kinds.items(), *((p, s.get("v")) for p, s in facts.items() if p in hit and " 是 " in p)) if not v}
    rows += [{"k": "flag", "p": path, "v": is_} for path, is_ in kinds.items() if not any(path.startswith((d + "[", d + ".")) for d in denied)]  # 已经说了不是列表，就不再说它的第一项是什么
    return [r for i, r in enumerate(rows) if r not in rows[:i]]


def setup(program, stage, others, before=(), shown=""):
    """把情形写成一份布置清单：参数和状态各是什么，每个外部调用依次给回什么。只写真的会用到的。一连串调用时，前面每一步单独一条。"""
    runs = (stage, *others)
    facts = {k: v for s in reversed(runs) for k, v in s.facts.items()}
    fresh = Stage(program, facts, stage.fixed, dict.fromkeys(p for s in runs for p in s.touched), stage.handled, 0)
    fresh.tested = set().union(*(s.tested for s in runs))
    asked, hit = set().union(*(s.asked for s in runs)), set().union(*(s.hit for s in runs))
    # 对象状态和模块级变量是真的字典，读它们没有登记，所以整个列出来
    asked |= {k for k in facts if k.startswith("self.") or k.split("[")[0] in {u[0] for u in program.units if not u[2]}}
    fresh.quiet = True
    rows, seen, calls = [], set(), {}

    def put(path, value, into=rows):
        """外部对象按读过的属性逐条列，其余整个列出。"""
        shown = sketch(value, asked)
        if path.startswith("self.") and isinstance(shown, dict):
            shown.pop("~gone", None)
        if isinstance(shown, dict) and "~" in shown and "t" not in shown:
            for name in shown.get("f", ()):
                put(f"{path}.{name}", fresh.give(f"{path}.{name}"), into)
        else:
            into.append({"k": "arg", "p": path, "v": shown, **({"init": 1} if path in stage.recast else {})})

    steps, varied = [], list(dict.fromkeys(_root(k) for k in facts if re.match(r"\w+§", k)))
    for i, step in enumerate(before, 1):
        told, args = step.get("facts") or {}, []
        for top in varied if step.get("times", 1) and not step.get("call") else [t for t in varied if any(_root(k) == t for k in told)]:
            own = f"{top}§{i}" if any(re.match(rf"{top}§{i}\b", k) for k in facts) else top
            put(own, fresh.give(own), args)
        heard = stage.marks.get(i, ())
        steps.append({"k": "step", "n": step.get("times", 1), "a": [{"p": _plain(a["p"]), "v": a["v"]} for a in args], "f": [[k, v] for k, v in told.items() if k in heard],
                      **{short_: step[long_] for short_, long_ in (("w", "wait"), ("c", "call"), ("v", "every")) if step.get(long_)}})
    for key, spec in list(facts.items()):  # 写出一项时可能又补上别的
        if key.startswith(("!", "@")) or key not in hit or "§" in key or "tick" in spec:
            continue
        if "default" in spec and not (stage.script is None and (key in program.habits["moved"] or key[:5] == "self." and key[5:] in program.habits["inits"] and spec.get("v", 0) is None)
                                      or key in program.unfilled and spec.get("v", 0) is None):  # 创建时不传就是None的那一项，只看这个方法的人不知道传没传
            continue  # 平常的默认值不用说；会被别的方法改掉的状态、请求里没带的那一项要说
        if " in " in key or " 是 " in key:
            rows.append({"k": "flag", "p": key, "v": bool(spec.get("v"))})
        elif "(" not in key and (root := key.split("[")[0]) not in seen:
            top = ".".join(root.split(".")[:2]) if root.startswith("self.") else root.split(".")[0]
            seen.add(root)
            if (top not in seen or root == top) and not (stage.flows and top.startswith("self.") and (top in stage.flows or top not in stage.had)):
                seen.add(top)
                put(top, fresh.give(top))
    rows += [{"k": "arg", "p": path, "v": sketch(left, asked)} for path, left in stage.flows.items()]  # 构造时传进来的已经取走了几个，说还剩下的才对得上
    for path in sorted({m[1] for k in (*facts, *asked, *hit) if (m := re.match(r"!?(json\.loads\((?:[^()]|\(\))*\))", k)) and (k in hit or k in asked)}):  # 收到的文字按JSON解析出来是什么，不写就看不出这几种情形差在哪
        if "()" in path and "!" + path not in facts:
            continue  # 从文件或响应里读来的，能解析时，读到了哪些内容另外逐条写
        rows.append({"k": "parsed", "p": path[11:-1], **({"bad": 1} if "!" + path in facts else {"v": sketch(fresh.give(path), asked)})})
    for path in stage.sound:  # 解析出来的内容没有人看，也得是合法的JSON才走得到这里
        if stage.script is None and not any(k.startswith((path, "!" + path)) for k in (*facts, *asked, *hit)):
            rows.append({"k": "parsed", "p": path[11:-1], "ok": 1, "v": None})
    for path in sorted(p for p in fresh.tested | asked if "(" not in p and not p.startswith("self.")):
        if (top := _root(path)) not in seen and top in stage.params:
            seen.add(top)
            put(top, fresh.give(top))
    listed = [r["p"] for r in rows if r["k"] == "arg"]
    rows = [r for r in rows if r["k"] != "flag" or not r["v"] or not (box := r["p"].partition(" in ")[2]) or box not in listed and not ("(" in box and any(k.startswith(box + "[") for k in facts))]  # 整个字典已经写出来了，有这个键不用再说一遍
    rows += [{"k": "arg", "p": path, "v": empty, "init": 1} for path, empty in stage.unsent.items()]
    for run in runs:
        for path, count, special, *nth in run.told:
            answers = calls.setdefault(path, [])
            if count == len(answers) + 1 and len(answers) < 12:
                answers.append({"~" + next(iter(special)): next(iter(special.values()))} if special else sketch(fresh.give(nth[0] if nth else f"{path}()#{count}" if count > 1 else f"{path}()"), asked))
    place = {name: i for i, name in enumerate(stage.params)}
    rows.sort(key=lambda r: (r["k"] == "flag", place.get(_root(r["p"]), len(place))))
    rows += _unsaid(stage, runs, facts, fresh, hit, [r["p"] for r in rows], shown)
    if stage.start is not None:  # 每一步都不同的参数，最后这一次的取值放在各步之后说
        rows = [{**r, "m": 1} if any(r["p"] == b or r["p"].startswith((b + ".", b + "[")) for b in program.habits["boxes"]) else r for r in rows if _root(r["p"]) not in varied] + steps + [
            {**r, "last": 1} for r in rows if _root(r["p"]) in varied]
        calls = {p: a for p, a in calls.items() if not all(isinstance(x, dict) and "~kept" in x for x in a)}  # 真的算出来的回答是结果，不是布置
        heard = set().union(*stage.marks.values()) if stage.marks else set()
        for root in dict.fromkeys(k[: k.index("()")] for k in stage.fixed if "()" in k and not k.startswith("!") and k in heard):
            if root not in calls and root not in {_call_of(k) for s in before for k in s.get("facts") or {}}:  # 只在前面几次用到的，也要说清一开始给回什么
                calls[root] = [sketch(fresh.give(root + "()"), asked)]
    if program.bare:
        rows.insert(0, {"k": "bare", "p": "@" + " @".join(program.bare), "v": None})
    if stage.worn:
        rows.insert(0, {"k": "wrap", "p": stage.worn["name"], "by": program.entry, "on": stage.worn["on"], "v": None})
    last = {p for p, a in calls.items() if any(isinstance(x, dict) and "~given" in x for x in a)}
    rows += [{"k": "full", "p": path, "v": {"~": path}} for path in dict.fromkeys(_weighed([r["v"] for r in rows if r["k"] == "arg" and not (isinstance(r["v"], dict) and "t" in r["v"])] + list(calls.values())))]
    rows += [{"k": "arg", "p": k, "v": v["v"], **({"last": 1} if before else {})} for k, v in dict(stage.fixed).items() if tells_time(k, v) and _call_of(k) not in calls]
    for path in (p for p in stage.sound if "()" in p and stage.script is None and "!" + p not in facts):  # 从文件里读来、又按JSON解析的，读到了什么没有别处写，就在这里写
        told = [r for r in rows if r["p"].startswith(path)]
        if all(r["k"] == "also" for r in told):
            rows = [r for r in rows if r not in told] + [{"k": "parsed", "p": path[11:-1], "v": sketch(fresh.give(path), asked)}]
    return rows + [{"k": "call", "p": path, "a": [x["~given"] if isinstance(x, dict) and "~given" in x else x for x in answers], **({"last": 1} if path in last else {})} for path, answers in calls.items()]


CHAIN_LIMIT = 120


def _call_of(path):
    """剧本里这一条说的是哪个外部调用：!store.incr#2 和 store.incr()#2.count 都是 store.incr。"""
    return _plain(path[1:] if path.startswith("!") else path[: path.rindex("()")] if "()" in path else "")


def anew(program, facts, told, hints, before):
    """一连串调用从全新的状态开始：探查时假设容器里已经有的东西都不算，情形里写明的除外。返回布置好的剧本。"""
    habit, out = program.habits, {}
    mine = {u[0] for u in program.units if not u[2]} | {f"self.{n}" for n in habit["born"] - set(habit["inits"])}

    def top(path):
        found = re.match(r"(?:self\.)?\w+", path.rpartition(" in ")[2])
        return found.group() if found else ""

    def boxy(name):
        known = facts.get(name, {})
        return name in habit["params"] and (name in habit["boxes"] or name in habit["loose"] and (known.keys() & {"n", "d"} or hints.get(name) in ("dict", "list", "set", "entries")))

    boxes = {n: habit["boxes"].get(n, {"kind": hints.get(n), "fields": {}}) for n in (*habit["boxes"], *habit["loose"]) if boxy(n)}
    for path, spec in facts.items():
        if path.startswith("!") or "#" in path or _call_of(path).rpartition(".")[2].strip("_") in {*COUNTS, *TICKS}:
            continue  # 只归它所在的那一次
        if path not in told:
            if top(path) in boxes or top(path) in mine:
                continue
            if path in TIMES and path in habit["params"] and type(spec.get("v")) in (int, float):
                spec = {"tick": 1}
            elif _leaf(path) in habit["tallies"] and type(spec.get("v")) in (int, float):
                spec = {"v": 0}
        out[path] = spec
    sources = [*(s.get("facts") or {} for s in before), told]
    for name, box in boxes.items():  # 开头是什么样，以最早写明的为准，之后由代码自己改
        first = next((s for s in sources if any(top(k) == name for k in s)), {})
        said = {k: v for k, v in first.items() if top(k) == name}
        for path in [k for k in out if top(k) == name]:
            del out[path]
        whole = said.get(name, {})
        if said and not isinstance(whole.get("v", {}), dict) or "n" in whole:
            out.update(said)
            continue
        if box["kind"] in {"list", "set"} and not said:
            out[name] = {"n": 0, **({"as": "set"} if box["kind"] == "set" else {})}
            continue
        start = {**box["fields"], **(whole.get("v") or {})}
        for path, spec in said.items():
            inner = re.fullmatch(r"\w+\[(['\"])(.+?)\1\]", path)
            if inner and "v" in spec:
                start[inner.group(2)] = spec["v"]
        out[name] = {"v": start}
    last = {}
    for i, step in enumerate(before, 1):
        for path, spec in (step.get("facts") or {}).items():
            if path.startswith("!") or "(" in path or top(path) in boxes or path.startswith("self."):
                continue
            if _root(path) not in program.takes:  # os.environ这样的不是参数，各次读到的是同一份
                if told.get(path, spec) != spec:
                    raise Unsupported("no_scenario")
                out[path] = spec
                continue
            last.setdefault(_root(path), {})[path] = spec
            if told.get(path) != spec or path in TIMES:  # 当前时间不写就会跟着时钟走，所以写明了的一定要留下
                out[re.sub(r"^\w+", lambda m, i=i: f"{m.group()}§{i}", path)] = spec
    for root, rows in last.items():  # 只在前面几步写过的参数，最后一次沿用
        if not any(top(k) == root for k in told):
            for path in [k for k in out if k == root or k.startswith((root + ".", root + "["))]:
                del out[path]
            out.update(rows)
    return out


def tells_time(path, spec):
    """剧本里写明现在几点的那一条：clock()、time.time()、self.now_fn() 给回一个数。"""
    return not path.startswith("!") and _call_of(path).rpartition(".")[2].strip("_") in TICKS and type(spec.get("v")) in (int, float)


def oclock(before, told):
    """第一步是几点。剧本没写明时间就从1000开始。只写明了最后一次是几点，就往回扣掉中间过去的时间，这样没写时间的几步和它对得上。"""
    def stamp(book):
        return next((float(spec["v"]) for path, spec in book.items() if tells_time(path, spec) or path in TIMES and type(spec.get("v")) in (int, float)), None)

    marks, last = [stamp(s.get("facts") or {}) for s in before], stamp(told)
    if last is None and all(m is None for m in marks):
        return 1000.0
    if any(m is not None for m in marks):
        return 0.0
    return max(0.0, last - sum(s.get("wait", 0) + s.get("every", 0) * max(0, s.get("times", 1) - 1) for s in before))


def together(call, count, stage):
    """同一时刻来几个一样的调用，谁等外部调用时别人就接着跑。各自的结果按先后排成列表，抛了异常的和一直没等到的写成文字。"""
    import asyncio

    out = [SAY["waiting"]] * count

    async def one(k):
        try:
            out[k] = await call()
        except Exception as error:
            out[k] = SAY["raised"] + type(error).__name__
            stage.mishaps.append((type(error).__name__, str(error)))

    async def crowd():
        await asyncio.gather(*(one(k) for k in range(count)))

    def run():
        try:
            stage.drive(crowd())
        except Hang:
            if all(x == SAY["waiting"] for x in out):
                raise
        return out

    return run


def relive(program, env, stage, before, last="", count=1):
    """前面几步和最后一次在同一个世界里依次执行：容器、对象和外部存储里留下什么，后一次就看到什么。last是最后一次改叫哪个方法，count是最后同时来几个。"""
    furnish_all(program, env, stage)
    shared = stage.lasting = {u[0]: env.get(u[0]) for u in program.units if not u[2]}
    final = {k: v for k, v in stage.fixed.items() if k.startswith("!") or "(" in k}
    usual = {k: v for k, v in final.items() if not k.startswith("!") and "#" not in k and _call_of(k).rpartition(".")[2].strip("_") not in {*COUNTS, *TICKS}}
    books = [{**usual, **{k: v for k, v in (s.get("facts") or {}).items() if k.startswith("!") or "(" in k}} for s in before]
    stage.dialed = frozenset(_call_of(k) for book in (*books, final) for k in book)
    past, since, size, start = [], stage.clock, sum(s.get("times", 1) for s in before), {}

    def ring(book, mark, name=""):
        """换上这一次的剧本，写明了现在几点就把时钟拨过去。"""
        stage.cue(book)
        clocks = {k: v["v"] for k, v in book.items() if tells_time(k, v)}
        stage.heard.update(clocks)  # 代码自己读时间不算外部调用，写明了几点也要说给人听
        told = [*clocks.values(), *(stage.facts[n + mark].get("v") for n in TIMES if n + mark in stage.facts)]
        stage.clock = next((float(t) for t in told if type(t) in (int, float)), stage.clock)
        return dial(program, env, stage, name, mark)

    def contents(params):
        """容器和对象此刻的内容。"""
        if not MODE["values"]:
            return {}
        out = {k: encode(v) for k, v in {**shared, **params}.items() if isinstance(v, (list, dict, set))}
        if stage.me is not None and not isinstance(stage.me, dict):
            out.update({f"self.{k}": encode(v) for k, v in vars(stage.me).items() if not k.startswith("_pp_") and not isinstance(v, Fake)})
        return out

    for index, (step, book) in enumerate(zip(before, books, strict=False), 1):
        for n in range(max(1, step.get("times", 1))):
            stage.clock += step.get("every", 0) if n else step.get("wait", 0)
            if not step.get("times", 1):
                break  # 只是过了这么久，没有调用
            call, own = ring(book, f"§{index}", step.get("call", ""))
            waited, start = stage.clock - since, {**contents(own), **start}  # 每样东西第一次用到时是什么样
            seen = observe(call, stage)
            if seen["o"] in {"loop", "hang"} or "unsupported" in seen:
                raise Unsupported("no_scenario")
            stage.marks.setdefault(index, set()).update(stage.heard)
            row = {k: seen[k] for k in ("o", "v", "r", "m", "d", "e", "p", "cut") if k in seen}
            row.update(s=index, **({"c": step["call"]} if step.get("call") else {}), **({"w": _whole(waited)} if waited else {}), **({"g": {k: dict(v) for k, v in stage.given.items()}} if stage.given and size <= 12 else {}))
            if past and {k: v for k, v in past[-1].items() if k != "n"} == row:
                past[-1]["n"] += 1
            else:
                past.append({**row, "n": 1})
            since = stage.clock
    call, params = ring(final, "", last)
    if count > 1:
        if not program.awaits(last):
            raise Unsupported("no_crowd")
        call = together(call, count, stage)
    waited, prior = stage.clock - since, contents(params)
    result = act(call, {**shared, **params}, stage, False, False)
    stage.hit |= stage.heard
    stage.past = past
    extra = {"earlier": past, "prior": prior, "then": [k for k, v in prior.items() if k in start and json.dumps(start[k]) != json.dumps(v)], "w": _whole(waited),
             "g": {k: dict(v) for k, v in stage.given.items()}, "many": count if count > 1 else 0}
    return {**result, **{k: v for k, v in extra.items() if v}}


def play(program, facts, touched, handled, **more):
    """按剧本执行一遍。当场核对时，报错是因为引擎自己把一样东西猜错了样子，就换一种样子再来。换成了什么样子会写进情形。"""
    result, stage = perform(program, facts, touched, handled, **more)
    if not MODE["live"]:
        return result, stage
    facts, fixed, swaps = dict(facts), dict(more.pop("fixed", ())), {}
    for _ in range(6):
        looks = other_looks(program, result, stage, fixed, swaps, "before" in more)
        for look in looks:
            if MODE["spare"] <= 0:
                break
            MODE["spare"] -= 1
            path = next(iter(look))
            told = {**fixed, **look} if path in fixed else fixed
            tried, seen = perform(program, {**facts, **look}, touched, handled, fixed=told, **more)
            sure = stage.wrong is not None and stage.cache.get(path) is stage.wrong and tried["o"] != "unsupported" and (tried["v"], seen.mishaps[-1:]) != (result["v"], stage.mishaps[-1:])
            further = tried["o"] != "unsupported" and seen.steps > stage.steps  # 走得更远了，只是后面还有别的没猜对
            if sure or further or tried["o"] != "unsupported" and "unsupported" not in tried and not unfit(program, tried, seen) and not hollow(program, tried, seen, told):
                facts, fixed, swaps = {**facts, **look}, told, {**swaps, **look}
                result, stage = tried, seen
                break
        else:
            break
        if not looks:
            break
    stage.swapped = {k: v for k, v in swaps.items() if k in fixed}
    if stage.threw and not (len(stage.threw) == 1 and result["o"] == "raise" and result["v"] == type(stage.threw[0]).__name__):  # 说不出是哪一种异常，会不会被哪个except接住也就说不准
        result = {**result, "unsupported": "no_scenario"}
    return result, stage


def _family(path):
    """同一处问的同一句话。接出来的路径名字各不相同，问的是一样的事。"""
    return re.sub(r"joinpath_[a-p]{8}", "joinpath", _plain(path))


def unfit(program, result, stage):
    """结果是类型对不上的报错，代码里又没有提到这种错误，也不是因为碰到了None。一行拆成几个名字、随手摆的项数对不上，也算。"""
    if result["o"] == "raise" and result["v"] == "ValueError" and stage.mishaps:
        return "values to unpack" in stage.mishaps[-1][1]
    return result["o"] == "raise" and result["v"] in {"TypeError", "AttributeError"} and result["v"] not in program.source and bool(stage.mishaps) and not NIL.search(stage.mishaps[-1][1])


def hollow(program, result, stage, fixed):
    """碰到了None才报错，而这个None不是检查员写明的，是对象刚造好、还没填上的字段。"""
    return (result["o"] == "raise" and result["v"] in {"TypeError", "AttributeError"} and result["v"] not in program.source and bool(stage.mishaps) and bool(NIL.search(stage.mishaps[-1][1]))
            and not any(s.get("v", 0) is None or "absent" in s for p, s in {**stage.facts, **fixed}.items() if p in stage.hit and isinstance(s, dict) and "default" not in s))


NICKNAME = re.compile(r"[A-Za-z]\w*")
OF_SETS = {*dir(set)} - {*dir(list)}


def opened(path, value):
    """检查员把对象写成了字典：里面的每一项照旧，只是改成按属性读。"""
    if isinstance(value, dict) and all(isinstance(k, str) and k.isidentifier() for k in value):
        return {path: {"o": 1, "both": 1}, **{f"{path}.{k}": {"v": v} for k, v in value.items()}}
    if isinstance(value, list) and any(isinstance(v, dict) for v in value):
        return {path: {"n": len(value)}, **{k: v for i, one in enumerate(value) for k, v in opened(f"{path}[{i}]", one).items()}}
    return {path: {"v": value}}


def other_looks(program, result, stage, fixed, swaps, chained):
    return [look if isinstance(look, dict) else dict([look]) for look in _other_looks(program, result, stage, fixed, swaps, chained)]


NIL = re.compile(r"(?<!or )None")


def _other_looks(program, result, stage, fixed, swaps, chained):
    """哪些东西的样子是引擎自己定的，换成什么样子可能说得通。检查员写明的只有一种会换：给外部调用的结果随手起的名字，说的是那样东西，不是一段文字。"""
    if hollow(program, result, stage, fixed):  # 构造时先放个None、后来由别的方法填上的字段：当成已经填好了
        used = {n.attr for n in ast.walk(program.tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self"}
        blanks = {t.id for n in ast.walk(program.tree) if isinstance(n, ast.ClassDef) and n.name == program.entry.rpartition(".")[0] for m in n.body if isinstance(m, (ast.Assign, ast.AnnAssign)) for t, v in assigned(m) if isinstance(v, ast.Constant) and v.value is None}
        return [(p, {"o": 1}) for p in dict.fromkeys([*(p for p, v in stage.began.items() if v is None), *(f"self.{n}" for n in sorted(blanks))]) if p not in {*swaps, *fixed, *stage.facts} and p[5:] in used][:6]
    if not unfit(program, result, stage):
        return []
    slip, found = stage.mishaps[-1][1], []
    lacks = re.search(r"has no attribute '(\w+)'", slip)
    if count := re.search(r"values to unpack \(expected (\d+)", slip):
        return [(p, {"n": int(count[1])}) for p, s in reversed(stage.facts.items()) if p in stage.hit and p not in {*fixed, *swaps} and s.keys() == {"n"} and s["n"] != int(count[1])][:6]
    raw = re.search(r"bytes|'str' object has no attribute 'decode'", slip)
    for path, spec in reversed(stage.facts.items()):
        if path not in stage.hit or path[0] in "!@" or " " in path or swaps.get(path, {"o": 1}) != {"o": 1} or "default" in spec or not spec.keys() & {"v", "n", "d"}:
            continue
        if path in fixed:
            name = spec.get("v")
            if not chained and "'dict' object has no attribute" in slip and len(look := opened(path, name)) > 1:
                found.append(look)
                continue
            if chained or not _plain(path).endswith("()") or not isinstance(name, str) or not NICKNAME.fullmatch(name) or name in program.source:
                continue
            found.append((path, {"o": 1}))
        elif raw and type(spec.get("v")) is str and "raw" not in spec:
            found.append((path, {**spec, "raw": 1}))
        elif spec.get("v") is True and "'bool' object has no attribute" in slip:
            found.append((path, {"o": 1}))  # 先当条件用过，又读它的属性，是个对象，不是真假
        elif path in MODE["typed"] or isinstance(spec.get("v", ""), bool) or spec.get("v", 0) is None:
            continue
        elif lacks and lacks[1] in OF_SETS and "n" in spec:
            found.append((path, {**spec, "as": "set"}))
        else:
            found.append((path, {"o": 1, "both": 1} if spec.keys() & {"n", "d"} else {"o": 1}))
    if stage.wrong is not None:
        mine = next((p for p, v in stage.cache.items() if v is stage.wrong), "")
        if mine and fixed.get(mine, {"o": 1}) == {"o": 1} == swaps.get(mine, {"o": 1}) and not stage.facts.get(mine, {}).keys() & {"v", "n", "d"}:  # 只因为按键、按下标取过，就当成了字典、列表
            return [(mine, {"n": len(stage.wrong), "as": "set"} if isinstance(stage.wrong, list) and lacks and lacks[1] in OF_SETS else {"o": 1, "both": 1})]
        found = [row for row in found if not isinstance(row, dict) and row[0] == mine] or found
    return found[:6]


def perform(program, facts, touched, handled, *, fixed=(), repeat=False, memo=False, limit=LINE_LIMIT, before=None, last="", count=1):
    """按剧本原样执行一遍。中途要用到剧本没写的取值时，补上再从头来。before是在它之前已经调用过的几步。"""
    facts, touched = dict(facts), dict.fromkeys(touched)
    stage, start = None, None if before is None else oclock(before, fixed)
    epoch = next((float(v["v"]) for k, v in dict(fixed).items() if tells_time(k, v)), None) if start is None else None
    for _ in range(120 if MODE["live"] else 40):
        stage = Stage(program, facts, fixed, touched, handled, limit, start, epoch)
        try:
            env = program.namespace(stage, plain=True)
            if before is not None:
                result = relive(program, env, stage, before, last, count)
            else:
                furnish_all(program, env, stage)
                call, params = dial(program, env, stage)
                shared = stage.lasting = {u[0]: env.get(u[0]) for u in program.units if not u[2]}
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
        if kind == "endless":
            break
        if before is not None and _plain(path) not in facts:
            path = _plain(path)  # 每一次都照同一个样子补
        child = f"{path}[{short(like)}]" if kind == "key" and like is not None else path if kind == "key" and path.endswith("]") else ""
        if child:
            if child in touched:
                break
            touched[child] = 1
        elif path in facts and "o" not in facts[path] and "default" not in facts[path]:
            break
        else:
            given = guess(path, kind, like, program.recurs)
            if MODE["live"] and kind == "yes" and sum(s.get("v") is True and _family(p) == _family(path) for p, s in facts.items()) > 1:
                given = {"v": False}  # while target.exists()：一直说有就永远出不来，问到第三次说没有了
            facts[path] = {**facts[path], "n": given["n"]} if "both" in facts.get(path, ()) and "n" in given and "n" not in facts[path] else given
    return {"o": "unsupported", "v": ["no_scenario"], "e": []}, stage


# ---------- 结果整理 ----------


def clip(text, size):
    return text if len(text) <= size else text[: size - 1] + "…"


def printed(args):
    """打印出来的一段。太长时只留开头，并且写明后面还有，不从名字中间切开。"""
    text = " ".join(str(a) for a in args)
    if len(text) <= TEXT_LIMIT:
        return text
    head = text[:TEXT_LIMIT]
    while head.count("‹") > head.count("›"):
        head = head[: head.rindex("‹")]
    return head + "…" + SAY["cut"]


def patience(ticks):
    """改动版允许的步数。跑到原代码的25倍还没结束，就按停不下来处理。"""
    return min(STEP_LIMIT, max(400, ticks * 25))


def brief(text, most=80, note=None, cut=None):
    """长文字只写开头和结尾，并注明一共多少个字，不然截断过的和没截断的看起来一样。"""
    if len(text) <= most:
        return repr(text)
    if "‹" in text:  # 里面有没说清内容的东西，真的有多少个字数不出来
        head, tail = text[: most // 2], text[-10:]
        while head.count("‹") > head.count("›"):  # 不从名字中间切开
            head = head[: head.rindex("‹")]
        while tail.count("›") > tail.count("‹"):
            tail = tail[tail.index("›") + 1:]
        return repr(head + "…" + tail) + (cut or SAY["cut"])
    return repr(text[: most // 2] + "…" + text[-10:]) + (note or SAY["long"]).format(n=len(text))


def short(value, depth=0):
    """只读地描述一个值，不触发新的取值决定。"""
    if type(value) is str:  # 十次有八次是普通文字，先认出来
        return brief(value)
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
        near = repr(round(float(value), 6))
        return near if float(near) == value or "e" in near else f"{value:.6f}"  # 舍掉过的写满六位，看得出后面还有
    if isinstance(value, int):
        return repr(int(value)) if abs(value) < 10**24 else "很大的整数"
    if isinstance(value, str):
        return brief(str(value))
    if isinstance(value, bytes):
        return repr(value[:60])
    if depth > 3:
        return "…"
    if isinstance(value, dict):
        rows = [f"{short(k, depth + 1)}: {short(v, depth + 1)}" for k, v in list(_pairs(value))[:8]]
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
    if isinstance((getattr(value, "__dict__", None) or {}).get("_name_"), str) and isinstance(getattr(type(value), "__members__", None), types.MappingProxyType):
        return f"{kind}.{value._name_}"  # 枚举的成员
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
    if type(value).__module__.startswith("asyncio.") or kind == "Loop":  # 标准库自己的东西，不把里面的账本写出来
        inside = _insides(value)
        return f"{kind}({inside['_value'] if '_value' in inside else short(list(inside['_queue']), depth + 1) if inside.get('_queue') else ''})"
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and depth < 3:
        body = ", ".join(f"{k}={short(v, depth + 1)}" for k, v in list(state.items())[:6] if not k.startswith("_pp_"))
        return f"{kind}({body})"
    if callable(value):
        return f"函数 {getattr(value, '__name__', kind)}"
    return kind


def _insides(value):
    """对象里记着什么。asyncio的锁、队列只取数目和内容，等它的人、跑它的事件循环是执行器自己的，不算这段代码改了什么。"""
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and type(value).__module__.startswith("asyncio."):
        return {k: v for k, v in state.items() if k in {"_value", "_locked", "_queue", "_maxsize"}}
    return {} if type(value).__name__ == "Loop" else state


def plain(value, depth=0):
    if isinstance(value, Probe):
        return plain(value._pp_value) if value._pp_value is not _MISSING and not isinstance(value._pp_value, Probe) else str(value)
    if isinstance(value, Fake):
        return str(value)
    if value is None or isinstance(value, (bool, str, int, float)):
        return _raw(value)
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in _pairs(value)}
    if isinstance(value, (list, tuple, set)):
        return [plain(v, depth + 1) for v in value]
    return short(value)


def _pairs(value):
    """字典里的键值对，按它自己认的先后。OrderedDict挪过位置以后，底层字典记的还是旧次序。"""
    return OrderedDict.items(value) if isinstance(value, OrderedDict) else dict.items(value)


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
            return value[:LONGEST + 1000]
        return value if value is None or abs(value) < 10**24 else {"~o": short(value)}
    if isinstance(value, dict):
        rows = [(_raw(k), encode(v, left, depth + 1)) for k, v in list(_pairs(value))[:120]]
        if all(isinstance(k, str) and not k.startswith("~") for k, _ in rows):
            return dict(rows)
        return {"~d": [[encode(k, left, depth + 1), v] for k, v in rows]}
    if isinstance(value, (set, frozenset)):
        return {"~s": [encode(v, left, depth + 1) for v in sorted(value, key=short)[:200]]}
    if isinstance(value, (list, tuple)) or _kind_name(value) in LISTLIKE:
        rows = [encode(v, left, depth + 1) for v in list(value)[:200]]
        return {"~t": rows} if isinstance(value, tuple) else rows
    state = _insides(value)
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
        kind = _kind_name(_raw(value))
        return "v", "int" if kind == "float" else kind, _raw(value)  # 0写成0.0，数没有变
    if isinstance(value, dict):
        return "d", tuple((shape(k, depth + 1), shape(v, depth + 1)) for k, v in _pairs(value))
    if isinstance(value, (list, tuple)) or _kind_name(value) == "deque":
        return "l", tuple(shape(v, depth + 1) for v in value)
    if isinstance(value, (set, frozenset)):
        return "s", frozenset(shape(v, depth + 1) for v in value)
    state = _insides(value)
    if isinstance(state, dict) and not isinstance(value, type) and not callable(value):
        return "o", id(value), tuple((k, shape(v, depth + 1)) for k, v in state.items() if not k.startswith("_pp_"))
    return "o", id(value)


PLENTY = 60


async def _collect_async(gen):
    out = []
    async for item in gen:
        out.append(item)
        if len(out) >= PLENTY:
            break
    return out


_BLANK = (types.FunctionType, types.MethodType, types.BuiltinFunctionType, functools.partial, type(functools.lru_cache(lambda: 0)), type,
          types.CoroutineType, types.GeneratorType, types.AsyncGeneratorType)


def opaque(value, depth=0):
    """交回来的是函数、类、生成器、协程这类东西，只看它本身看不出会做什么。装着的全是这类东西的也算。"""
    if isinstance(value, Probe):
        value = value._pp_value
    if isinstance(value, (Probe, Fake)):
        return False
    if depth < 3 and isinstance(value, (list, tuple, set, frozenset, dict)):
        items = [v for _, v in _pairs(value)] if isinstance(value, dict) else list(value)
        return bool(items) and all(opaque(v, depth + 1) for v in items)
    return isinstance(value, _BLANK)


def blind(result):
    """这份记录里有没有哪一次交回的是看不出行为的东西。有的话，不能拿它说谁对谁错。"""
    return any("blank" in one for one in (result, result.get("again") or {}, *result.get("earlier", ())))


async def _inside_loop(call):
    """普通函数，但里面要用正在跑的事件循环，平时都是由协程来调用的。"""
    value = call()
    return await value if isinstance(value, types.CoroutineType) else value


_WATCHED = []  # 正在数步数的是哪一趟，没有在跑时是空的


def _relay(frame, event, arg):
    """数步数的总开关一直开着，由它转给正在跑的那一趟。每一趟都开一次关一次的话，解释器要把所有代码重新整理两遍。"""
    if frame.f_code.co_filename != "<学生代码>" or not _WATCHED:
        return None
    _WATCHED[0](frame, event, arg)
    return _relay


def _watch(world):
    _WATCHED[:] = [world.trace]
    if sys.gettrace() is not _relay:
        sys.settrace(_relay)
    return True


def observe(call, world):
    """执行一次调用，记录返回、异常、对外动作。"""
    start, world.last = len(world.events), None
    world.floor, world.missed = start, False
    world.peak.clear()
    world.beside.clear()
    traced = world.trace and _watch(world)
    try:
        value = world.drive(_inside_loop(call)) if world.looped else call()
        if isinstance(value, types.CoroutineType):
            value = world.drive(value)
        kind, world.last = "return", value
        if isinstance(value, types.AsyncGeneratorType):
            kind, value = "yield", world.drive(_collect_async(value))
        elif isinstance(value, types.GeneratorType):
            items = []
            for item in value:
                items.append(item)
                if len(items) >= PLENTY:
                    break
            kind, value = "yield", items
        if kind == "yield" and len(value) >= PLENTY and isinstance(world, Stage):
            world.vague = True  # 一直往外给，收不完。写成依次产出这60个，或者写成停不下来，都不对
        out = {"o": kind, "v": clip(short(value), VALUE_LIMIT), **({"blank": 1} if opaque(value) else {})}
        if MODE["values"]:
            out["r"] = encode(value)
    except Unscripted:
        raise
    except Stop:
        out = {"o": "loop", "v": ""}
    except Hang as error:
        out = {"o": "hang", "v": str(error)}
    except RecursionError:
        slip = ""
        out = {"o": "raise", "v": "RecursionError"} if isinstance(world, Stage) else {"o": "loop", "v": ""}
        if isinstance(world, Stage) and world.calls:
            world.vague = True  # 每次都给回新的一份，才会一直往里走，真的数据有尽头
    except BaseException as error:
        message, slip = "", str(error)
        if error.args and not isinstance(error, (TypeError, AttributeError, NameError)):
            message = short(error.args[0])
        out = {"o": "raise", "v": type(error).__name__, "m": message[:TEXT_LIMIT]}
        if MODE["live"] and isinstance(world, Stage) and error.args and world.program.refuses(error):
            named = {k: v for k, v in vars(error).items() if not k.startswith("_") and any(v is a for a in error.args)}
            given = [*(short(a) for a in error.args if not any(a is v for v in named.values())), *(f"{k}={short(v)}" for k, v in named.items())]
            out["d"] = clip(", ".join(given), 160)  # 代码自己抛的，带了什么话、什么状态码。404还是500全看它
        world.wrong = getattr(error, "obj", None) if isinstance(error, AttributeError) else None
        if isinstance(error, Late) and isinstance(world, Stage):
            world.vague = True
        if isinstance(error, (TypeError, AttributeError, NameError)) and any(name in str(error) for name in ("Probe", "Fake", "_BoxCall", "Reply", "Rows")):
            out["unsupported"] = str(error)[:TEXT_LIMIT]
    finally:
        if traced:
            _WATCHED.clear()
    if world.jam:
        out = {"o": "hang", "v": world.jam}
    if world.over:
        out = {"o": "loop", "v": ""}
    if out["o"] == "raise":
        world.slips[id(out)] = out, slip
        world.mishaps.append((out["v"], slip))
    out["e"] = [list(e) for e in world.events[start: start + 40 if out["o"] == "loop" else None]]
    if world.missed and out["o"] != "loop":
        out["cut"] = 1  # 后面还有，没有记下来
    busy = {k: n for k, n in world.peak.items() if n > 1}
    if busy:
        out["p"] = busy  # 同一个外部调用最多有几次同时在进行
    if world.beside:
        out["t"] = sorted(map(list, world.beside))  # 哪些不同的外部调用同时在进行，两两一组
    return out


def _snap(boxes, me):
    return {k: shape(v) for k, v in boxes.items() if isinstance(v, (list, dict, set))}, _state(me)


def _moved(was, boxes, world):
    """传进去的容器、对象状态和模块级变量，跟was那时比有哪些变了。"""
    before, state = was
    moved = {k: boxes[k] for k, v in before.items() if shape(boxes[k]) != v}
    moved.update({f"self.{k}": getattr(world.me, k, None) for k, v in _state(world.me).items() if state.get(k, world.born.get(k)) != v})
    if not moved:
        return {}
    own = [k for k in moved if k in world.lasting]
    return {"changed": {k: short(v) for k, v in moved.items()}, **({"after": {k: encode(v) for k, v in moved.items()}} if MODE["values"] else {}), **({"own": own} if own else {})}


def _whole_of(value):
    """返回的是一整个容器时给出它本身。"""
    value = value._pp_value if isinstance(value, Probe) else value
    return value if isinstance(value, (list, dict, set)) else None


def _lent(world):
    """返回的是不是一直留着的那份东西本身：对象的字段、模块级变量、参数的默认值。"""
    held = {**world.lasting, **{f"self.{k}": v for k, v in (vars(world.me) if hasattr(world.me, "__dict__") else {}).items() if not k.startswith("_pp_")}}
    return next((name for name, v in held.items() if v is world.last), "") if _whole_of(world.last) is not None else ""


def _add_one(value):
    """调用方拿到返回值以后，往里加了一项。"""
    if isinstance(value, dict):
        dict.__setitem__(value, "added", 1)
    elif isinstance(value, set):
        set.add(value, "added")
    elif value is not None:
        list.append(value, "added")


def act(call, boxes, world, repeat, memo):
    """执行一次，看结果和状态的变化。repeat为2时用同样的参数再来一次，为edit时调用方先往拿到的东西里加一项再来。"""
    was, began = _snap(boxes, world.me), world.clock
    result = observe(call, world)
    if began != 1000.0 and MODE["values"]:
        result["at"] = _whole(began)  # 这一次开始时是几点
    stopped = result["o"] in {"loop", "hang"}
    if not stopped:
        result.update(_moved(was, boxes, world))
    if MODE["values"] and world.notes:
        result["l"] = [list(n) for n in world.notes]
    if repeat == "edit" and not stopped:
        mine, was = world.last, _snap(boxes, world.me)
        _add_one(_whole_of(mine))
        result["again"] = observe((lambda: mine) if memo else call, world)
        result["again"].update(_moved(was, boxes, world))
    elif repeat and not stopped:
        if isinstance(world, Stage) and world.program.registers:
            world.vague = True  # 同一个应用上，同名的路由登记第二次会报错
        result["again"] = {"o": result["o"], "v": result["v"], "e": []} if memo else observe(call, world)
    return result


def execute(program, knobs, hints, handled, *, memo=False, limit=STEP_LIMIT):
    """探查：用替身走一遍，找出这段代码在意哪些取值。它只负责提出情形，结论一律以实跑为准。"""
    world = World({k: v for k, v in knobs.items() if not k.startswith("@")}, hints, handled, limit)
    world.recurs = program.recurs
    world.switches, world.spreads, world.homes, world.exact, world.modules = program.switches, program.spreads, program.homes, program.exact, program.modules
    world.late, world.derived, world.toggles, world.origins = program.late, program.derived, program.toggles, program.origins
    world.raw_out, world.nullable, world.kin = program.raw_out, program.nullable, program.kin
    world.ranks, world.widest = program.ranks, program.widest
    world.guards, world.takes, world.awaited = program.guards, program.takes, program.awaited
    try:
        env = program.namespace(world)
        call, params = bind(program, env, world)
    except (Stop, Hang, Unsupported) as error:
        return {"o": "unsupported", "v": list(error.args) if isinstance(error, Unsupported) else ["no_scenario"], "e": []}, world
    result = act(call, params, world, knobs.get("@repeat"), memo)
    world.shared = "" if "@repeat" in knobs else _lent(world)
    for path in [p for p, s in world.used.items() if s == {"o": 1} and world.in_environ(p)]:  # 环境变量里“有”就是有一段文字
        text = getattr(world.cache.get(path), "_pp_value", None)
        world.used[path] = {"v": str(text) if isinstance(text, str) else _sample_text(path)}
    return result, world


def script(program, knobs, hints, handled):
    """把一个情形写成完整的剧本：指定的取值，加上探查时用到的默认取值。"""
    _, world = execute(program, knobs, hints, handled)
    told = {k: v for k, v in knobs.items() if not k.startswith("@")}
    out = {"facts": {**world.used, **told}, "touched": list(world.cache), "handled": handled, "fixed": told, "repeat": knobs.get("@repeat")}
    if (before := knobs.get("@before")) is not None:
        if sum(s.get("times", 1) for s in before) > CHAIN_LIMIT:
            before = []
        out.update(facts=anew(program, out["facts"], told, hints, before), before=before, last=knobs.get("@call", ""), count=knobs.get("@together", 1))
    return out, world


def _state(me):
    """对象自己记下的状态。空字典由替身接管，写入时已经登记过，不再重复。"""
    if me is None or isinstance(me, dict):
        return {}
    return {k: shape(v) for k, v in vars(me).items() if not k.startswith("_pp_") and not isinstance(v, (Probe, TDict))}


def bind(program, env, world):
    """准备调用参数。有默认值的参数使用默认值，其余交给替身或类型提示。"""
    owner, _, name = program.entry.rpartition(".")
    world.lasting = {u[0]: env.get(u[0]) for u in program.units if not u[2]}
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
        world.me = self_obj = blank(cls)
        world.quiet = True
        init, given = None if isinstance(vars(cls).get(name), (staticmethod, classmethod)) else vars(cls).get("__init__"), set()  # 用类名直接调的，不用先造一个对象
        if isinstance(init, types.FunctionType):
            code = init.__code__
            given = {f"self.{n}" for n in code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]}
        if init is not None:
            try:
                args, kwargs = arguments(init, world, skip=1, prefix="self.")
                init(self_obj, *args, **kwargs)
            except (Stop, Hang):
                raise
            except (Exception, *LEAVES):
                pass
        world.quiet = False
        world.begin()
        for key, value in list(vars(self_obj).items()):
            path = f"self.{key}"
            found, spec = world.lookup(path)
            if _streaming(value):
                continue
            made = path in given and value is not None and (spec or world.used.get(path) or {"v": 0}).get("v", 0) is None  # 没传这个参数时，构造函数自己造了一个：self.tools = tools or Registry()
            if made and found:
                raise Unsupported("no_scenario")  # 构造完以后它不可能还是None
            if made and isinstance(value, Probe):
                world.used[path] = {"o": 1}
            if found and path in given and isinstance(value, (dict, list, set)) and isinstance(value, dict) != isinstance(world.get(path), dict) and not isinstance(world.get(path), (Probe, Fake)):
                continue  # self.tools = {t.name: t for t in tools}：对象里放的是另做的一份，传进来的那份换不进去
            elif found:
                vars(self_obj)[key] = world.get(path)
            elif type(value) is bool and key in world.switches:
                world.want(path, {"v": value}, {"v": not value})  # 对象自己的开关，两边都看看
            elif type(value) in (int, float, str):
                vars(self_obj)[key] = track(value, path, world)
            elif tracked(value, path, world) is not None:
                vars(self_obj)[key] = tracked(value, path, world)
            elif isinstance(value, Probe) and value._pp_value is _MISSING:
                vars(self_obj)[key] = world.get(path)
            if made and path in world.wants:
                world.wants[path] = [s for s in world.wants[path] if s != {"v": None}]
        raw = vars(cls).get(name)
        fn = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
        if isinstance(raw, (property, functools.cached_property)):
            return (lambda: (raw.fget if isinstance(raw, property) else raw.func)(self_obj)), {}
        skip = 0 if isinstance(raw, staticmethod) else 1
        args, kwargs, params = arguments(fn, world, skip=skip, named=True)
        lead = [] if isinstance(raw, staticmethod) else [cls if isinstance(raw, classmethod) else self_obj]
        return unfold(program, lambda: fn(*lead, *args, **kwargs), world, lambda f, _: arguments(f, world, named=True)[:2]), params
    fn = env[name]
    target = getattr(fn, "__wrapped__", fn)
    args, kwargs, params = arguments(target, world, named=True)
    return unfold(program, lambda: fn(*args, **kwargs), world, lambda f, _: arguments(f, world, named=True)[:2]), params


def arguments(fn, world, skip=0, prefix="", named=False):
    code = fn.__code__
    names, defaults = code.co_varnames[: code.co_argcount][skip:], fn.__defaults__ or ()
    optional = {**dict(zip(names[len(names) - len(defaults):] if defaults else (), defaults, strict=False)), **(fn.__kwdefaults__ or {})}
    if named:
        world.lasting.update({k: v for k, v in optional.items() if isinstance(v, (list, dict, set))})
    args, kwargs, params, skipped = [], {}, {}, False
    for i, name in enumerate((*names, *code.co_varnames[code.co_argcount: code.co_argcount + code.co_kwonlyargcount])):
        path, default = prefix + name, optional.get(name)
        if name not in optional or world.lookup(path)[0] is not None:
            value = world.get(path)
        elif type(default) in (int, float, str, bool):
            world.used.setdefault(path, {"v": default, "default": 1})
            if type(default) is bool and name in world.switches:  # 布尔值自己记不住被谁用过，凭代码里有没有拿它做判断来定
                world.want(path, {"v": default}, {"v": not default})
            value = track(default, path, world)
        else:  # 让代码自己的默认值生效
            if default is None:
                world.want(path, {"v": None}, world.usual(path, world.hints.get(path), path) or {"o": 1})
            if not default and (default is None or isinstance(default, (list, dict))):
                world.used.setdefault(path, {"v": copy.copy(default), "default": 1})
            skipped = True
            continue
        params[name] = value
        if skipped or i >= len(names):
            kwargs[name] = value
        else:
            args.append(value)
    if named and code.co_flags & 4 and not optional and code.co_name in world.spreads:
        path = code.co_varnames[code.co_argcount + code.co_kwonlyargcount]
        args += world.get(path) if world.lookup(path)[0] is not None else world.settle(path, {"n": 2})
    return (args, kwargs, params) if named else (args, kwargs)


def _empty_inputs(world):
    """在原有探查次数内，优先把空容器和缺键与其他参数的边界值一起试。"""
    empty = []
    for path, choices in world.wants.items():
        if path in world.takes:
            empty.extend({path: spec} for spec in choices if spec.get("n") == 0 or spec.get("size") == 0)
        elif {"absent": 1} in choices and (item := re.fullmatch(r"(\w+)\[0\]\['(\w+)'\]", path)) and item[1] in world.takes:
            empty.append({item[1]: {"n": 1}, path: {"absent": 1}})
            if {"v": ""} in choices:
                # 只给这一项，其他键都缺。提问时能把这条记录原样说清楚。
                empty.append({item[1]: {"v": [{item[2]: ""}]}})
    yield from empty
    for name, choices in world.wants.items():
        if name in world.takes:
            for spec in choices:
                if type(spec.get("v")) in (int, float):
                    yield from ({**case, name: spec} for case in empty if name not in case)


def explore(program, hints, handled, limit, variants=(), late=lambda: False):
    """从默认场景出发，每次改动一个取值，直到没有新的分歧线索或达到上限。"""
    seen, queue, found, shapes, usual, lent, reach, stuck = set(), [({}, 0)], [], {}, set(), set(), 0, False
    programs = [program, *variants]
    while queue and len(found) < limit and not (found and late()):
        knobs, depth = queue.pop(0)
        key = json.dumps(knobs, sort_keys=True, ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        try:
            result, world = execute(program, knobs, hints, handled)
        except Exception:
            continue
        if result["o"] == "unsupported":
            if found:
                continue
            return [], result["v"]
        if result["o"] == "loop" and sum(world.calls.values()) > 100 and any(len(s["v"]) > 500 for s in knobs.values() if isinstance(s, dict) and isinstance(s.get("v"), str)):
            continue  # 几千字按一两个字一段送出去，只是慢，不是停不下来，也没人会拿来问
        used = {k: v for k, v in world.used.items() if k not in knobs}
        if not any(k.startswith("!") for k in knobs):
            usual |= {_plain(e[1]) for e in result["e"] if e[0] == "call"}
        found.append({"knobs": knobs, "assumed": used, "steps": world.ticks, "depth": depth})
        if world.shared and world.shared not in lent and "@repeat" not in knobs:
            lent.add(world.shared)
            queue.insert(0, ({**knobs, "@repeat": "edit"}, depth + 1))
        worded = all(not p.startswith("@") and type(s.get("v")) is str for p, s in knobs.items())
        # 随手编的文字常常第一关就过不去。找到第一个走得通、看得更多的写法，就从它重新出发
        # 随手编的数字可能一上来就停不下来，也从第一个停得下来的重新出发
        stuck = stuck or not depth and result["o"] == "loop"
        better = depth and reach and result["o"] in {"return", "yield"} and (stuck or worded and len(world.wants) > reach)
        reach, depth, ahead = 0 if better else reach or not depth and len(world.wants), 0 if better else depth, len(queue)
        if depth >= 5 or knobs.get("@repeat") == "edit":
            continue
        # 行为一样的场景只深入前几个，把次数留给没见过的走法。
        # 文字要连过几关才看得出不同，走得多远也算进去
        shape = json.dumps([result["o"], result["v"], result["e"], "again" in result, sum(map(len, world.wants.values())) if worded else 0], ensure_ascii=False)
        shapes[shape] = shapes.get(shape, 0) + 1
        if depth and shapes[shape] > (5 if worded else 8):
            continue
        if not depth and MODE["values"]:
            queue.extend((case, 1) for case in itertools.islice(_empty_inputs(world), 20))
        wants = dict(world.wants)
        if depth <= 1 and result["o"] != "loop":  # 原代码都停不下来的取值，每个改动版再各跑一遍，时间就全花在这上面了
            for other in programs[1:]:
                try:
                    _, w = execute(other, knobs, hints, handled, limit=patience(world.ticks))
                except Exception:  # noqa: S112
                    continue
                if w.shared and w.shared not in lent and "@repeat" not in knobs:  # 有一版交出去的是留着的那份，其余各版也这样试一次
                    lent.add(w.shared)
                    queue.insert(0, ({**knobs, "@repeat": "edit"}, depth + 1))
                for path, specs in w.wants.items():
                    if path.endswith("()") and path not in world.wants and not _looks_up(path):  # 改动版多看了一眼它是不是空的，原来的代码没防，名字也看不出会查不到
                        specs = [s for s in specs if s.get("v", 0) is not None]
                    if path.startswith("!") and world.calls.get(path[1:].partition("#")[0]):  # 改动版给它加了超时、套了try，不等于它就会超时、会出错
                        specs = [s for s in specs if s in world.wants.get(path, ())]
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
            wants[passed[1:-1]] = [] if OS_SOLID.search(passed[1:-1]) and world.homes.get(_root(passed[1:-1])) == "os" or _never_none(passed[1:-1], world.homes) else [{"n": 0}] if SEVERAL.search(passed[1:-1]) and _leaf(passed[1:-1]) not in world.nullable else [{"v": None}] if _looks_up(passed[1:-1]) else []  # 原样交回的结果从没被检查过，看看它是空的会怎样
        for path, spec in knobs.items():  # 一直失败时一共试了几次，就看看只有最后一次成功会怎样。没完没了地重试时，看先失败两次
            tried = world.calls.get(path[1:], 0) if path.startswith("!") and "#" not in path and "raise" in spec and sum(k.startswith("!") for k in knobs) == 1 else 0
            if tried > 2:
                early = {f"{path}#{n + 1}": spec for n in range(tried - 1 if tried <= 6 and result["o"] != "loop" else 2)}
                queue.append(({**{k: v for k, v in knobs.items() if k != path}, **early}, depth + 1))
        for path, specs in wants.items():
            current = knobs.get(path, world.used.get(path))
            for spec in specs[:14]:
                bare = {k: v for k, v in (current or {}).items() if k != "default"}
                if spec == bare or path in knobs and _next_to(spec, bare):
                    continue
                # 两处同时出错太少见。后一处本来就是为前一处出错准备的，才两处一起看，例如备用服务也挂了
                if path.startswith("!") and (faults := [k for k in knobs if k.startswith("!")]) and (len(faults) > 1 or "#" in path or _plain(path[1:]) in usual):
                    continue
                if "absent" in spec and "[" not in path and "." not in path:
                    continue
                queue.append(({**knobs, path: spec}, depth + 1))
        if depth == 0:
            queue.append(({**knobs, "@repeat": 2}, 1))
        if better:
            queue = [*queue[ahead:], *queue[:ahead]]
    return found, ""


def _next_to(spec, other):
    """已经换过的数字再挪一格。和循环次数比大小时会一格一格挪下去，看到的都是同一件事。"""
    a, b = spec.get("v"), other.get("v")
    return type(a) is int and type(b) is int and abs(a - b) == 1


def episodes(program, hints, handled, found, late):
    """有状态的函数要连着调用几次才看得出门道。从全新的状态开始反复调用，找到表现突变的那一次，围着它布置情形。"""
    habit, plans = program.habits, []
    if not habit["lasting"]:
        return []
    figures = habit["figures"]
    spans = {k for k in figures if SPANS & set(k.removeprefix("self.").lower().split("_"))}
    limits = {k: (3 if v > 4 else v) for k, v in figures.items() if k not in spans and isinstance(v, int) and v > 1}
    common = {k: {"v": v} for k, v in limits.items() if v != figures[k]}  # 上限很大时换成3，连着调几次就能碰到
    waits = sorted({float(figures[k]) for k in spans if figures[k] > 0} | {float(n) for n in habit["numbers"] if 5 <= n <= 86400})[:5]
    waits = waits or ([1.0, 10.0, 60.0, 3600.0] if habit["ticks"] else [])  # 代码会看时间，却没有写明多久
    many = min(12, 2 + max([3, *limits.values(), *(n for n in habit["numbers"] if isinstance(n, int) and 2 <= n <= 10)]))
    kept_in = {*habit["boxes"], *habit["loose"], *(f"self.{n}" for n in habit["born"] - set(habit["inits"])), *(u[0] for u in program.units if not u[2])}

    def add(steps, main=None):
        knobs = {**common, **(main or {}), "@before": [s for s in steps if s.get("times", 1) or s.get("wait")]}
        if knobs not in plans:
            plans.append(knobs)

    def watch(steps, main=None):
        """真的连着做一遍，返回每一次的表现。走不通时返回空。"""
        if late():
            return []
        try:
            setting, _ = script(program, {**common, **(main or {}), "@before": steps}, hints, handled)
        except Unsupported:
            return []
        result, stage = play(program, **setting)
        rows = [*(r for r in stage.past for _ in range(r["n"])), result]
        if any(r["o"] == "unsupported" or "unsupported" in r for r in rows):
            return []
        return [_plain(json.dumps([r["o"], r["v"], r.get("m", ""), [e[:2] for e in r["e"]]], ensure_ascii=False)) for r in rows]

    def turns(rows):
        return [i for i in range(1, len(rows)) if rows[i] != rows[i - 1]][:3]

    def later(steps, main=None):
        """过多久表现又变了。返回那个时长，没有就是0。"""
        now = watch(steps, main)
        for wait in waits if now else ():
            if (then := watch([*steps, {"times": 0, "wait": wait}], main)) and then[-1] != now[-1]:
                add([*steps, {"times": 0, "wait": _whole(wait)}], main)
                add([*steps, {"times": 0, "wait": _whole(wait - 1 if wait > 1 else wait / 2)}], main)
                return wait
        return 0

    # 单次调用的几种表现：第一种是能正常走通的，其余是出错、查不到、被拒绝这些，各取最简单的
    def preset(path):
        """这个条件其实是之前的调用才会留下的：容器里已经有什么、计数到了几、存储里读到什么、现在几点。上限、时长这类配置也不该一次一个样。"""
        owner, _, leaf = _call_of(path).rpartition(".")
        stored = not path.startswith("!") and (leaf in COUNTS or leaf.strip("_") in TICKS or owner.partition(PIPE)[0] in habit["vaults"])
        return stored or path in TIMES or path in figures or any(re.search(rf"(?<![\w.]){re.escape(b)}(?!\w)", path) for b in kept_in)

    options = [i["knobs"] for i in sorted(found, key=lambda i: cost(i["knobs"], hints))
               if len(i["knobs"]) <= 2 and not any("#" in p or p.startswith("@") or "hang" in s or preset(p) for p, s in i["knobs"].items())]
    first = watch([])
    if not first or json.loads(first[0])[0] == "raise":
        for knobs in [k for k in options if not any("(" in p or p.startswith("!") for p in k)][:12]:
            if (seen := watch([], knobs)) and json.loads(seen[0])[0] != "raise":
                common.update(knobs)
                first = seen
                break
    moods, looks, broken = [], set(first), 0
    for knobs in options[:40]:
        fault = any(p.startswith("!") for p in knobs)
        if len(moods) < 5 and broken + fault <= 2 and (seen := watch([], knobs)) and seen[0] not in looks:
            looks.add(seen[0])
            moods.append(knobs)
            broken += fault
    if program.awaits() and first:  # 几个一样的调用同时来，先查后写的地方才会露馅
        for count in dict.fromkeys((2, min(6, 1 + max(limits.values(), default=1)))):
            alone, crowd = watch([{"times": count - 1}]), watch([], {"@together": count})
            if alone and crowd:
                add([], {"@together": count})
    same = turns(watch([{"times": many - 1}]))
    edge = (same[-1], {}) if same else None
    for c in same:
        add([{"times": c}])
        add([{"times": c - 1}])
    if same and (wait := later([{"times": same[-1]}])):
        part = _whole(round(wait * 2 / 3, 1))
        add([{"times": 1}, {"times": 1, "wait": part}, {"times": 0, "wait": part}])  # 中间用过一次，会不会续期
    for mood in moods:
        after = [first[-1:], *(watch([{"times": n, "facts": mood}])[-1:] for n in range(1, many))]  # 这样来过几次之后，正常的一次还走不走得通
        flips = [n for n in range(1, len(after)) if after[n] and after[n] != after[n - 1]][:2]
        for c in flips:
            edge = edge or (c, mood)
            add([{"times": c, "facts": mood}])
            add([{"times": c - 1, "facts": mood}])
        if c := flips[-1] if flips else 0:
            if c > 1:
                add([{"times": c - 1, "facts": mood}, {"times": 1}, {"times": c - 1, "facts": mood}])  # 中间成功一次，会不会重新数
            if wait := _whole(later([{"times": c, "facts": mood}])):
                add([{"times": c, "facts": mood}, {"times": 1, "wait": wait, "facts": mood}])
                add([{"times": c, "facts": mood}, {"times": 1, "wait": wait}, {"times": 1, "facts": mood}])
        for c in turns(watch([{"times": many - 1, "facts": mood}], mood))[:1]:
            add([{"times": c, "facts": mood}], mood)
        if any(p.startswith("!") for p in mood):
            add([{"times": 1, "facts": mood}])  # 失败一次之后再来
    for key in habit["keys"][:1]:
        kind = hints.get(key)
        names = kind["literal"][:4] if isinstance(kind, dict) and "literal" in kind else [1, 2, 3, 4] if kind == "int" else ["a", "b", "c", "d"]
        if len(names) < 2:
            continue
        which = [{key: {"v": n}} for n in names]
        add([{"times": edge[0] if edge else 1, "facts": {**(edge[1] if edge else {}), **which[0]}}], which[1])
        room = next((v for v in limits.values() if v <= 3), 2)
        if habit["evicts"] and len(names) > room:  # 装满之后再来一个，走的是最早的还是最久没用的
            full = [{"facts": w} for w in which[:room]]
            for steps in ([*full, {"facts": which[room]}], [*full, {"facts": which[0]}, {"facts": which[room]}]):
                add(steps, which[0])
                add(steps, which[1])
    for name in list(habit.get("others", ()))[:4]:  # 同一个对象的其他方法配合着用
        for steps in ([{"call": name}], [{"times": 1}, {"call": name}], *([[{"times": same[-1]}, {"call": name}]] if same and same[-1] > 1 else [])):
            seen = watch(steps)
            if seen and seen[-1] != (watch(steps[:-1]) or first)[-1:][0]:
                add(steps)
    return plans[:26]


def _found_later(knobs):
    """同样的请求来两次，第一次查不到，第二次查到了。"""
    return "@repeat" in knobs and any(path.endswith("#2") and spec == {"o": 1} and knobs.get(path[:-2]) == {"v": None} for path, spec in knobs.items() if not path.startswith("@"))


def cost(knobs, hints=None):
    """场景越简单越好懂。改动越多、取值越怪，代价越高。"""
    total = 0.0
    for path, spec in knobs.items():
        if path == "@before":  # 步数越少越好懂，同一件事重复几遍不算难
            total += 1.0 + sum(0.4 + 0.01 * s.get("times", 1) for s in spec)
            continue
        if (nth := re.fullmatch(r"(!.+#)(\d+)", path)) and knobs.get(f"{nth[1]}{int(nth[2]) - 1}") == spec:
            total += 0.1  # 连着几次都这样失败，是一件事
            continue
        total += 1.0
        if isinstance(spec, dict) and spec.get("v", 0) is None and path.isidentifier() and (hints or {}).get(path) != "optional":
            total += 1.2  # 必填参数传None，很少有人这样调用
        if path in {"@repeat", "@together"}:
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


# 等人输入、打开文本文件逐行读、把文字切开、读出整个文件，给回来的只会是文字，不会是None。用类造出来的是一个对象，也不会是None、{}
_TEXTS = re.compile(r"^input\(\)$|(?:(?:^|\.)open|\.(?:readlines|splitlines|split|rsplit))\(\)\[[^\]]*\]$|\.(?:read_text|read_bytes)\(\)$")
_BUILT = re.compile(r"(?:^|\.)_*(?:[A-Z]\w*\(…\)|(?=\w*[a-z])[A-Z]\w*\(\))$")


def _made_up(result, stage, source):
    """对象自己的容器里，那些实例是探查时摆进去的，和别处记着的对不上：字典里有这个节点，链表里却没有。真实的对象由它自己的方法维护，
    不会这样，所以这时的报错不算数。摆进去的根本不是实例，整个情形都不算数。"""
    if stage.vague or any("v" in s and p in stage.hit and (isinstance(s["v"], str) and "‹" in s["v"] or _BUILT.search(_plain(p)) or s["v"] is None and _TEXTS.search(_plain(p))) for p, s in stage.facts.items()):
        return True
    if any(len(ways) > 1 for ways in stage.forks.values()):
        return True
    if any(" 是 " in p and s.get("v") is True and _rivals(stage.program.homes, p, {**stage.facts, **{_plain(k): {"v": v} for k, v in stage.unlike.items()}}) for p, s in stage.facts.items()):
        return True  # 又是np.ndarray又是torch.Tensor
    for path, spec in stage.facts.items():  # 一边说字典里有这个键，一边说它不存在
        key, among, box = path.partition(" in ")
        if among and spec.get("v") is True and any("absent" in s and _plain(p) == f"{_plain(box)}[{key}]" for p, s in stage.facts.items()):
            return True
    if _odd_reply(stage) or _mimics(stage, result, source):
        return True
    if any(p in stage.hit and p[0] not in "!@" and s.keys() & {"n", "d"} and (home := stage.program.homes.get(_root(p))) in LOCAL and home != "concurrent" for p, s in stage.facts.items()):
        return True  # locale.getlocale()给回的一定是两段文字，说成有几项的列表是探查时编的
    if result.get("again") and stage.script is None and any("#" in p and (called := _call_of(p)) and stage.calls.get(called) == 2 and _repeats(called, stage.program.homes) for p in stage.facts if p in stage.hit):
        return True  # 参数一样，zlib.decompress不会第一次报错、第二次又解得开
    for thing, ways in stage.built.items():  # Path(a)和Path(b)说起来是同一个名字：返回的是它本身，就说不清是哪一个
        if len(ways) > 1 and (any(f"'{thing}'" in str(r.get(k)) or f"‹{thing}›" in str(r.get(k)) for r in (result, result.get("again") or {}) for k in ("v", "changed"))):
            return True
    put = [(p, s) for p, s in stage.facts.items() if p in stage.hit and "absent" not in s and s.get("n") != 0 and any(p == b or p.startswith(b + "[") for b in stage.program.housed)]
    if any(p.endswith("]") and "v" in s for p, s in put):
        return True
    return bool(put) and any(r and r["o"] == "raise" and r["v"] not in source for r in (result, result.get("again")))


def _mimics(stage, result, source):
    """numpy、torch、pandas给回来的东西看着像列表、像数，算起来却不一样：两个数组相加是逐项相加，除以零也不报错。替身只能给出普通的列表和数，
    照它们说出来的不是真的。"""
    arrays = {t.partition(" 是 ")[0] for t, v in (*((p, s.get("v")) for p, s in stage.facts.items() if " 是 " in p and p in stage.hit), *stage.unlike.items())
              if v is True and stage.program.homes.get(_root(t.partition(" 是 ")[2])) in ARRAYS} | stage.program.arrays
    numbers = False
    for path, spec in (*stage.facts.items(), *((p, {"d": 1}) for p in stage.penned)):
        if path not in stage.hit | stage.penned or path[0] in "!@" or " in " in path or " 是 " in path:
            continue
        plain = _plain(path)
        if not (stage.program.homes.get(_root(plain)) in ARRAYS and "()" in plain or ".numpy()" in plain or any(plain == a or plain.startswith((a + ".", a + "[")) for a in arrays)):
            continue
        parts = re.findall(r"\w+", plain)
        if SCALARS & set(parts) or any(p[0].isupper() and p not in arrays and p not in {"Tensor", "DataFrame", "Series"} for p in parts):
            continue
        if "n" in spec or "d" in spec or isinstance(spec.get("v", 0), (str, list, dict)) or spec.get("v", 0) is None and plain.endswith("()"):
            return True
        numbers |= type(spec.get("v")) in (int, float)
    return numbers and any(r and r["o"] == "raise" and r["v"] not in source for r in (result, result.get("again")))


ROW = re.compile(r"\.(?:fetchall|fetchmany)\(\)(?:#\d+)?\[\d+\]$|\.fetchone\(\)(?:#\d+)?$")  # 从数据库里查出来的一行
SINGLE = re.compile(r"(?:^|[._])(?:get_default_\w+|get_instance|instance|current_app|get_current_\w+)$")  # 每次拿到的是同一个


def _clashes(stage, others=()):
    """一个情形里的条件互相打架，真实的对象凑不出来。"""
    facts, told = {k: v for s in (*others, stage) for k, v in s.facts.items()}, {_plain(p): n for p, n in stage.calls.items()}
    read = {k: 1 for s in (stage, *others) for k in (*s.facts, *s.touched)}
    for path in told:
        owner, _, leaf = path.rpartition(".")
        if SINGLE.search(path) and stage.calls.get(path, 0) > 1:
            return True  # 每次拿到同一个对象的，不能说第二次给回另一个
        if leaf in OF_DICTS and owner and any(_plain(k).startswith(owner + "['") for k in read):
            return True  # 一边写明了字典里有什么，一边又安排它的get给回别的
        if leaf in {"isdir", "is_dir"} and any((facts.get(p) or {}).get("v") is True for p in (path + "()",)) and any((facts.get(f"{owner}.{other}()") or {}).get("v") is True for other in ("isfile", "is_file")):
            return True
    for path, spec in facts.items():
        if path.endswith(".ndim") and type(spec.get("v")) is int and "n" in (shape := facts.get(path[:-4] + "shape", {})) and shape["n"] != spec["v"]:
            return True
        if ROW.search(path) and "n" in spec and stage.program.widest and spec["n"] != stage.program.widest:
            return True
        if path.endswith(".shape") and "n" in spec and spec["n"] < stage.program.ranks.get(_plain(path[:-6]), 0):
            return True
        if path in stage.hit and re.match(r"Pure\w*Path\(…\)(?:#\d+)?\.(?:parts|name|stem|suffix)\b", path) and "()" not in path:
            return True  # 由传进去的文字决定，不能另外安排
    return False


def _odd_reply(stage):
    """回来的状态码是400，raise_for_status()却没有报错；或者状态码是200，它反而报错、ok反而是False。真实的响应不会这样。"""
    for path, spec in stage.facts.items():
        owner, _, leaf = path.rpartition(".")
        if leaf not in {"status_code", "status"} or type(spec.get("v")) is not int or spec["v"] < 100:
            continue
        bad, check = spec["v"] >= 400, f"{owner}.raise_for_status"
        fell = any(p.startswith("!" + _plain(check)) and "raise" in s and p in stage.hit | stage.heard for p, s in stage.facts.items())
        # 只写了一次是501，之后每次都给回同样的一份，那么后面几次也是501
        same = [c for c in stage.calls if c == check or _plain(c) == check and not any(f"{c.rpartition('.')[0]}.{n}" in stage.facts for n in ("status_code", "status"))]
        if same and fell != bad:
            return True
        if any(type(stage.facts.get(f"{owner}.{n}", {}).get("v")) is bool and stage.facts[f"{owner}.{n}"]["v"] == bad for n in ("ok", "is_success")):
            return True
    return False


def _misfit(result, stage, source):
    """类型对不上而报错，又不是因为给了None或缺了键，多半是探查时配错了输入，不能算这段代码的表现。"""
    again = result.get("again")
    if again and _misfit(again, stage, source) and not ("None" in stage.slips[id(again)][1] and "changed" in result and not _unset(stage, stage.slips[id(again)][1])):  # 前一次把自己的什么改成了None，后一次才出错，那是真的
        return True
    if stage.script is not None:  # 一连串调用里，哪一次都不能是这样。前一次把什么改成了None，后一次才出错，同样算真的
        return any(_clumsy(kind, slip, stage, source) and not (i and "None" in slip and not _unset(stage, slip)) for i, (kind, slip) in enumerate(stage.mishaps))
    return result["o"] == "raise" and id(result) in stage.slips and _clumsy(result["v"], stage.slips[id(result)][1], stage, source)


def _unset(stage, slip):
    """用到了对象里一开始是None、要由别处填上的东西。这时因为None报错，不是前一次留下的，是探查时没有填。"""
    if (leaf := re.search(r"has no attribute '(\w+)'", slip)) and (owners := stage.program.owners.get(leaf[1])) and owners <= stage.program.blanks:
        return True
    return any(p in stage.hit and p.startswith("self.") and "default" in s and s.get("v", 0) is None for p, s in stage.facts.items())


def _clumsy(kind, slip, stage, source):
    if kind not in {"TypeError", "AttributeError"} or kind in source:
        return False
    for path, spec in ((p, s) for p, s in stage.facts.items() if p in stage.hit):
        if "absent" in spec and ("None" in slip or _leaf(path).strip("[]'\"") in slip):
            return False
        # 对象里一开始就是None、后来才会填上的，和别的条件凑在一起往往是不会出现的状态，不拿它当理由
        if spec.get("v", 0) is None and ("None" in slip or "must be" in slip) and ("default" not in spec or not path.startswith("self.")):
            return False
    return True


def _miscast(error, stage):
    """探查时给错了种类：要的是字节，给的是文字。没人接的时候_misfit会认出来，被代码自己的except接住的也一样不算数。"""
    kind, slip = type(error).__name__, str(error)
    thrown = {str(s["raise"]).rpartition(".")[2] for s in stage.facts.values() if isinstance(s, dict) and s.get("raise")}
    if thrown & set(re.findall(r"'(\w+)' object", slip)):
        return False  # 把接住的报错当成别的东西用：这个报错是条件里写明的，不是给错了种类
    return kind in {"TypeError", "AttributeError"} and "None" not in slip and _clumsy(kind, slip, stage, stage.program.source)


def _unheard(step, heard):
    asked = {k for k in step.get("facts") or {} if k.startswith("!") or "(" in k}
    return bool(asked) and not asked & set(heard)


def _wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace")


def _fit_record(out):
    """最后一个场景也可能把整份记录撑破。只交回放得下的完整场景和它们引用的结果。"""
    if len(_wire(out)) <= ROOM:
        return out
    rows, pool = out["scenarios"], out["outcomes"]
    out.update(truncated=True, scenarios=[], outcomes=[])
    left = ROOM - len(_wire(out))
    order = {}
    for row in rows:
        extra = []
        for old in (row["base"], *row["cells"].values()):
            if old not in order:
                left -= len(_wire(pool[old])) + bool(order)  # 数组里从第二项起还有一个逗号
                order[old] = len(order)
                extra.append(pool[old])
        row.update(base=order[row["base"]], cells={vid: order[cell] for vid, cell in row["cells"].items()})
        left -= len(_wire(row)) + bool(out["scenarios"])
        if left < 0:
            break
        out["scenarios"].append(row)
        out["outcomes"].extend(extra)
    if not out["scenarios"]:  # 连第一条都交不回，不能让回放方以为已经成功
        return {"ok": False, "why": ["crashed"], "truncated": True}
    return out


def main():
    import time

    sys.setrecursionlimit(400)
    task = json.loads(sys.stdin.read())
    busy, wall, allowed = time.process_time(), time.perf_counter(), task.get("seconds", 7.0)
    by = task.get("by", 1e18)
    keep_all = task.get("scenarios") is not None or task.get("keep_all", False)

    out = {"ok": True}
    MODE["live"] = bool(task.get("live"))
    MODE["bytes"] = _byte_keys(task["source"]) if MODE["live"] else frozenset()
    SAY.update(WORDS.get(task.get("lang"), WORDS["en"]) if task.get("lang") else WORDS["zh"])
    try:
        original = Program(task["source"], task["entry"])
    except Unsupported as error:
        return {"ok": False, "why": list(error.args)}
    except (SyntaxError, ValueError, RecursionError):
        return {"ok": False, "why": ["unparsable"]}
    MODE["foreign"] = original.foreign
    hints, handled = task.get("hints", {}), task.get("handled", [])
    MODE["values"] = bool(task.get("values"))
    MODE["typed"] = {name for name, kind in hints.items() if kind not in ("service", "optional")}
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
    ready = time.process_time()
    remaining = allowed - (ready - busy)

    def late(share):
        """出题按场景数和执行步数封顶。留全记录时，编译完再分配剩下的处理器时间。"""
        return time.time() > by or keep_all and time.process_time() - ready > remaining * share

    if task.get("scenarios") is None:
        scenarios, reason = explore(original, hints, handled, task.get("limit", MAX_SCENARIOS), [v[1] for v in variants], lambda: late(1 / 3))
        if not scenarios:
            return {"ok": False, "why": reason or ["no_scenario"]}
    else:
        scenarios = [{"knobs": k, "assumed": {}, "steps": 0, "depth": 0} for k in task["scenarios"]]
    pool, index, size = [], {}, [0]

    def alike(result):
        """只差2和2.0写法的，是同一个结果：心里算的是2，不能因为代码交回2.0就说人记错了。引号里的是文字，照原样比。"""
        def plain(value):
            if isinstance(value, dict):
                return {k: plain(v) for k, v in value.items()}
            if isinstance(value, list):
                return [plain(v) for v in value]
            return FIGURES.sub(lambda m: str(int(float(m[0]))) if m[1] and float(m[0]).is_integer() else m[0], value) if isinstance(value, str) else value
        return json.dumps(plain(result), sort_keys=True, ensure_ascii=False)

    def intern(result):
        key = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if key not in index:
            index[key] = len(pool)
            pool.append(result)
            size[0] += len(key.encode("utf-8", "backslashreplace")) + 1
        return index[key]

    def enough(share):
        """时间快用完了，或者记录已经大到收不下，就先交已经跑完的，不要整个作废。"""
        return late(share) or size[0] > ROOM * share

    def trial(result, stage, setting):
        """各个改动版在同一个情形里依次跑一遍。跑不起来的不算。"""
        setting.update(facts={**{_plain(k): {"v": v} for k, v in stage.unlike.items()}, **stage.base}, touched=stage.touched)  # 原来那一版把它当成了哪种类型，各个改动版也一样
        out = []
        for vid, program, memo in variants:
            if memo and "before" in setting:
                continue
            if late(1.2):  # 只跑完一部分改动版的情形不能留，已经跑完的几种照样交
                raise TimeoutError
            other, seen = play(program, **setting, memo=memo, limit=min(LINE_LIMIT, max(1500, stage.steps * 25)))
            if other["o"] != "unsupported" and "unsupported" not in other and not _made_up(other, seen, task["source"]):
                out.append((vid, other, seen))
        return out

    kept, groups, unsupported, known, hidden, murky = [], {}, 0, set(), 0, set()
    scenarios.sort(key=lambda s: (s["steps"] >= STEP_LIMIT, cost(s["knobs"], hints)))  # 停不下来的最费时间，放到最后
    if keep_all and task.get("scenarios") is None:
        try:
            series = episodes(original, hints, handled, scenarios, lambda: late(1 / 2))
        except Exception:  # 连续调用排不出来，单次调用的照样有用
            series = []
        scenarios += [{"knobs": k, "assumed": {}, "steps": 0, "depth": 0} for k in series]
    line = list(enumerate(scenarios))
    if keep_all:  # 第一次查不到、第二次查到了，是重复请求最常见的样子，说得最全却排在最后。先跑它，时间不够时丢掉的才不会是它
        line.sort(key=lambda row: not _found_later(row[1]["knobs"]))
    for spot, item in line:
        if enough(0.7 if "@before" not in item["knobs"] and "@before" in scenarios[-1]["knobs"] else 1):
            out["truncated"] = True
            if "@before" in item["knobs"] or "@before" not in scenarios[-1]["knobs"]:
                break
            continue  # 单次调用的情形先停下，留出时间看连续调用的
        knobs = item["knobs"]
        try:
            setting, world = script(original, knobs, hints, handled)
            result, stage = play(original, **setting)
            if blind(result) and task.get("scenarios") is None:
                hidden += 1
                continue
            runs = trial(result, stage, setting) if result["o"] != "unsupported" else []
            # 这一版原样交回、没看过内容的东西，别的版本会去看。看的人知道它是什么，所以各版都照这份内容重跑，不然同一个结果会写成两种样子。
            # 字典里的某一项只有别的版本读过时也一样：条件会写上原来就有这一项，各版的字典里就都得有它，不然一写入，这一项看上去就没了
            for _ in range(4):  # 照新的内容重跑，还可能再读到别的
                more = {k: v for _, _, seen in runs for k, v in seen.base.items() if k not in stage.base}
                asked = dict.fromkeys(p for _, _, seen in runs for p in seen.touched if p.endswith("]"))
                fill = dict.fromkeys(p for p in asked if any(_lacks(s, p) for s in (stage, *(r[2] for r in runs))))
                shown = json.dumps(result, ensure_ascii=False)  # 也可能只写了名字，例如报错里说“这是什么类型”
                if "before" in setting:
                    more = {k: v for k, v in more.items() if k in fill}
                if not fill and ("before" in setting or not any(k in shown or k.endswith("]") and f"{k[: k.rindex('[')]}›" in shown and k[: k.rindex("[")].endswith("]") for k in more)):
                    break
                result, stage = play(original, **{**setting, "facts": {**stage.base, **more}, "touched": {**stage.touched, **fill}})
                runs = trial(result, stage, setting)
            else:  # 总有一版多读到一项，各版看到的对不齐，这个情形不下结论
                unsupported += 1
                continue
        except Exception:  # 是执行器在这一种情形里没走通，不是这段代码的表现，只丢掉这一种
            unsupported += 1
            continue
        if result["o"] == "unsupported" or "unsupported" in result:
            unsupported += 1
            if task.get("scenarios") is None:
                continue
        if task.get("scenarios") is None and (_misfit(result, stage, task["source"]) or _made_up(result, stage, task["source"])):
            unsupported += 1
            continue
        if task.get("scenarios") is None and any(_unheard(s, stage.marks.get(i, ())) for i, s in enumerate(setting.get("before") or (), 1)):
            continue  # 安排的故障根本没走到，和不安排是一回事
        knobs = {**knobs, **getattr(stage, "swapped", {})}
        base = intern(result)
        cells, hit, others, same = {}, set(stage.hit), [], {} if keep_all else {alike(result): base}
        murky |= {vid for vid, other, _ in runs if blind(other)}
        for vid, other, seen in runs:
            cell = intern(other) if keep_all else same[key] if (key := alike(other)) in same else same.setdefault(key, intern(other))
            if cell != base:
                cells[vid] = cell
                hit |= seen.hit
                others.append(seen)
        if not keep_all:
            # 从没被读到的条件不写进情形，免得题面里出现和结果无关、甚至互相矛盾的话
            knobs = {k: v for k, v in knobs.items() if k in hit or k.startswith("@")}
            key = json.dumps(knobs, sort_keys=True, ensure_ascii=False)
            if key in known or not cells:
                continue
            known.add(key)
        try:
            story = setup(original, stage, others, setting.get("before") or (), json.dumps([result, *(r for _, r, _ in runs)], ensure_ascii=False))
        except Exception:  # 条件写不出来的情形不能拿来问，别的照旧
            unsupported += 1
            continue
        if task.get("scenarios") is None and any(_clashes(s, (stage, *others)) for s in (stage, *others)):
            unsupported += 1
            continue
        # 分组只看哪些版本彼此不同，同一种分法保留最简单的几个场景。布置得一样的只留一个。
        shape = json.dumps([sorted(k for k, c in cells.items() if c == value) for value in sorted(set(cells.values()))])
        if not keep_all:
            told = json.dumps([story, knobs.get("@repeat"), base, cells], sort_keys=True, ensure_ascii=False)
            fine = result["o"] in {"return", "yield"}
            if told in known or groups.get(shape, 0) >= 3 and not (fine and groups.get("", 0) < 3):  # 前面几种都是报错时，正常的写法也留几个
                continue
            groups[""] = groups.get("", 0) + fine
            known.add(told)
            groups[shape] = groups.get(shape, 0) + 1
        kept.append({
            "spot": spot, "knobs": knobs, "params": stage.params, "assumed": {k: {**v, "init": 1} if k in stage.recast else v for k, v in stage.base.items() if k in stage.hit and k not in knobs},
            "asked": sorted(world.wants), "idle": [k for k in knobs if not k.startswith("@") and k not in stage.hit],
            "cost": cost(knobs, hints), "base": base, "cells": cells, "setup": story, **({"none": 1} if MODE["live"] and no_one_there(result, stage) else {}),
        })
        size[0] += len(_wire(kept[-1])) + 1  # 即使结果相同，条件、路径和参数也要逐个交回
    if not keep_all and time.time() > by:
        return {"ok": False, "why": ["too_slow"]}  # 半副牌会改掉题目和选项
    kept.sort(key=lambda row: row.pop("spot"))
    if keep_all:  # 记录的编号照原来的先后，不随跑的次序变
        order = {old: new for new, old in enumerate(dict.fromkeys(n for row in kept for n in (row["base"], *row["cells"].values())))}
        pool = [pool[old] for old in order]
        for row in kept:
            row.update(base=order[row["base"]], cells={vid: order[cell] for vid, cell in row["cells"].items()})
    for row in kept:  # 改动版交回的看不出行为，和原代码一样不一样都说不准，这一版就不用
        row["cells"] = {vid: cell for vid, cell in row["cells"].items() if vid not in murky}
    out.update(opaque=hidden, scenarios=kept, outcomes=pool, explored=len(scenarios), unsupported=unsupported,
               variants=[v[0] for v in variants], skipped=original.skipped, ms=round((time.perf_counter() - wall) * 1000))
    return _fit_record(out)


if __name__ == "__main__":
    answer = main()
    sys.stdout.buffer.write(_wire(answer))
