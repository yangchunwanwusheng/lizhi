"""固定题库的隔离执行服务；不提供任意镜像、挂载或网络参数。"""

import ast
import asyncio
import json
import os
import secrets
import sys
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx

from proofpilot.core.errors import DomainError


class JudgeUnavailable(DomainError):
    http_status = 503

    def __init__(self):
        super().__init__("判题服务暂不可用，本次未记成绩。请保留代码，稍后再试。")

INSTANCE = os.environ.get("PROOFPILOT_RUNNER_INSTANCE", "proofpilot-v2")

SAFE_ATTR_METHODS = frozenset(
    {
        "get",
        "items",
        "keys",
        "values",
        "append",
        "add",
        "extend",
        "pop",
        "strip",
        "lstrip",
        "rstrip",
        "lower",
        "upper",
        "split",
        "startswith",
        "endswith",
        "copy",
        "setdefault",
        "update",
        "discard",
        "remove",
        "count",
        "index",
        "join",
        "replace",
        "isdigit",
        "isalpha",
        "isalnum",
    }
)


async def reap_finished(client: httpx.AsyncClient, *, now: float) -> None:
    """回收本实例因进程中断而遗留的已退出容器，保留一分钟供正常路径读取日志。"""
    labels = {"proofpilot.instance": INSTANCE, "proofpilot.challenge": "true"}
    filters = {"label": [f"{k}={v}" for k, v in labels.items()], "status": ["exited", "dead"]}
    response = await client.get("/containers/json", params={"all": "1", "filters": json.dumps(filters)})
    response.raise_for_status()
    for container in response.json():
        if container["State"] not in ("exited", "dead") or now - container["Created"] <= 60:
            continue
        actual = container.get("Labels") or {}
        if any(actual.get(k) != v for k, v in labels.items()):
            continue
        # 和正常清理并发时容器可能已经消失。即使状态变化也不强制停止。
        result = await client.delete(f"/containers/{container['Id']}", params={"v": "1"})
        if result.status_code != 404:
            result.raise_for_status()


@asynccontextmanager
async def lifespan(app):
    """仅在启用容器且明确指定实例名称时后台清理。"""
    if os.environ.get("SANDBOX_MODE", "local").lower() != "docker" or not os.environ.get("PROOFPILOT_RUNNER_INSTANCE"):
        yield
        return

    async def reap():
        while True:
            try:
                transport = httpx.AsyncHTTPTransport(uds="/var/run/docker.sock")
                async with httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=10, trust_env=False) as client:
                    await reap_finished(client, now=time.time())
            except (httpx.HTTPError, ValueError, KeyError):
                print("ProofPilot: stale challenge cleanup failed; will retry", flush=True)
            await asyncio.sleep(30)

    cleaner = asyncio.create_task(reap())
    try:
        yield
    finally:
        cleaner.cancel()
        await asyncio.gather(cleaner, return_exceptions=True)


def official_case_count(task: dict) -> int:
    """统计题库用例和每次执行时生成的边界用例。"""
    if "generator_version" in task:
        return len(task["tests"])
    generated = 6 if task["kind"] == "python" and task["function"] in {"maximum", "shortest"} else 0
    return len(task["tests"]) + generated


def official_cases(task: dict) -> list[dict]:
    """生成一套完整判题用例，工作台在登记挑战时保存该集合。"""
    tests = list(task["tests"])
    extra_cases = 0 if task.get("family_id") == "project-example" else official_case_count(task) - len(tests)
    for index in range(extra_cases):
        if task["function"] == "maximum":
            values = [secrets.randbelow(20001) - 10000 for _ in range(secrets.randbelow(12) + 1)]
            expected = max(values)
        else:
            values = [secrets.token_hex(secrets.randbelow(8)) for _ in range(secrets.randbelow(12) + 1)]
            expected = min(values, key=len)
        tests.append({"name": f"隐藏边界 {index + 1}", "input": [values], "expected": expected})
    return tests


def required_arity(task: dict) -> int:
    """按题目起始签名计算调用所需的位置参数数量。"""
    required = ast.parse(task["starter"]).body[0].args
    return len(required.posonlyargs) + len(required.args)


def wrong_arity(task, function) -> int | None:
    """助手提案、调试与正式提交遵循相同的函数签名。"""
    args = function.args
    positional_count = len(args.posonlyargs) + len(args.args)
    expected_count = required_arity(task)
    if positional_count != expected_count or args.vararg or any(default is None for default in args.kw_defaults):
        return expected_count
    return None


async def execute(task: dict, source: str) -> dict:
    """外部判分器拥有预期结果；提交代码无法改写判分器与测试定义。"""
    tests = list(task["tests"])
    custom = task.get("custom", False)
    if task["kind"] == "python":
        try:
            function = validate_function(source, task["function"])
            if task.get("workbench"):
                if (expected_count:=wrong_arity(task, function)) is not None:
                    return {**_invalid_source(), "feedback": f"题目函数需要 {expected_count} 个位置参数，请核对函数签名。"}
        except _DisallowedOutput:
            if task.get("workbench"):
                return {"passed": False, "tests": [], "feedback": "请只返回函数结果", "execution": "invalid_output"}
            return _invalid_source()
        except SyntaxError as error:
            if task.get("workbench"):
                where = f"第{error.lineno}行" if error.lineno else "代码中"
                return {**_invalid_source(), "feedback": where + "有语法错误，请检查缩进、括号和冒号。"}
            return _invalid_source()
        except UnsupportedOperation as error:
            return {**_invalid_source(), "feedback": str(error)} if task.get("workbench") else _invalid_source()
        except (ValueError, RecursionError):
            return _invalid_source()
        if not custom and "generator_version" not in task:
            tests = official_cases(task)
        script = (
            "import json\nnamespace={'__builtins__': {name: getattr(__import__('builtins'),name) for name in "
            + repr(SAFE_BUILTINS)
            + "}}\n"
        )
        if task.get("workbench"):
            try:
                script += _workbench_script(source, task, tests)
            except (ValueError, RecursionError):
                return {"passed": False, "tests": [], "feedback": "输入无法编码", "execution": "invalid_output"}
        else:
            script += "exec(" + repr(source) + ", namespace)\nresults=[]\n"
            script += (
                "for args in " + repr([case["input"] for case in tests])
                + ":\n results.append(namespace[" + repr(task["function"]) + "](*args))\n"
            )
            script += "print(json.dumps(results, ensure_ascii=False))"
    else:
        script = "import sqlite3,json\nresults=[]\n"
        script += "for setup in " + repr([case["input"] for case in tests]) + ":\n"
        script += (
            " db=sqlite3.connect(':memory:')\n db.executescript(setup)\n db.set_authorizer"
            "(lambda action,*_: sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT,sq"
            "lite3.SQLITE_READ,sqlite3.SQLITE_FUNCTION) else sqlite3.SQLITE_DENY)\n"
        )
        script += " db.set_progress_handler(lambda: 1,100000)\n results.append(db.execute(" + repr(source) + ").fetchall())\n"
        script += "print(json.dumps(results, ensure_ascii=False))"
    sandbox_mode = os.environ.get("SANDBOX_MODE", "local").lower()
    try:
        if sandbox_mode=="local":
            return await _execute_local_subprocess(script, task, tests)
        if sandbox_mode!="docker" or not os.path.exists("/var/run/docker.sock"):
            raise JudgeUnavailable()
        return await _execute_docker(script,task,tests)
    except (OSError,httpx.HTTPError) as exc:
        raise JudgeUnavailable() from exc


async def _execute_docker(script: str, task: dict, tests: list[dict]) -> dict:
    # 分段传递源码，避免完整脚本触发 Linux 单参数长度上限。
    chunks = [script[start:start + 16000] for start in range(0, len(script), 16000)]
    config = {
        "Image": os.environ.get("CHALLENGE_IMAGE", "python:3.12-slim"),
        "Cmd": [
            "python",
            "-I",
            "-c",
            "import subprocess,sys\ntry:\n sys.exit(subprocess.run([sys.executable,'-I','-'],"
            "input=''.join(sys.argv[1:]).encode('utf-8'),timeout=8).returncode)\n"
            "except subprocess.TimeoutExpired:\n sys.exit(124)",
            *chunks,
        ],
        "User": "65534:65534",
        "WorkingDir": "/tmp",
        "NetworkDisabled": True,
        "Env": ["PYTHONIOENCODING=utf-8"],
        "Labels": {"proofpilot.challenge": "true", "proofpilot.instance": INSTANCE},
        "HostConfig": {
            "NetworkMode": "none",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "PidsLimit": 32,
            "Memory": 134217728,
            "MemorySwap": 134217728,
            "NanoCpus": 500000000,
            "Tmpfs": {"/tmp": "rw,noexec,nosuid,size=16777216"},
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "64k", "max-file": "1"}},
        },
    }
    transport = httpx.AsyncHTTPTransport(uds="/var/run/docker.sock")
    async with httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=15, trust_env=False) as docker:
        response = await docker.post("/containers/create", params={"name": "proofpilot-test-" + uuid4().hex}, json=config)
        response.raise_for_status()
        container_id = response.json()["Id"]
        try:
            (await docker.post(f"/containers/{container_id}/start")).raise_for_status()
            try:
                result = await docker.post(f"/containers/{container_id}/wait", params={"condition": "not-running"}, timeout=10)
                result.raise_for_status()
            except httpx.TimeoutException:
                await docker.post(f"/containers/{container_id}/kill")
                return {"passed": False, "tests": [], "feedback": "执行超过 10 秒，请检查死循环或查询复杂度", "execution": "timeout"}
            output = await docker.get(
                f"/containers/{container_id}/logs",
                params={"stdout": "1", "stderr": "0" if task.get("workbench") else "1"},
            )
            output.raise_for_status()
            raw = output.content
            chunks = []
            offset = 0
            while offset + 8 <= len(raw):
                size = int.from_bytes(raw[offset + 4 : offset + 8], "big")
                chunks.append(raw[offset + 8 : offset + 8 + size])
                offset += 8 + size
            text = b"".join(chunks).decode("utf-8", errors="replace")[:32000]
            if result.json()["StatusCode"] == 124:
                return {"passed": False, "tests": [], "feedback": "执行超过 8 秒，请检查循环或查询复杂度", "execution": "timeout"}
            if result.json()["StatusCode"] != 0:
                return {
                    "passed": False,
                    "tests": [],
                    "feedback": "代码或查询执行失败，请检查语法和函数名称",
                    "output": text[-2000:],
                    "execution": "error",
                }
            if task.get("family_id") == "project-example" or task.get("workbench"):
                return _build_eval_result(task, tests, text)
            try:
                actual = json.loads(text.strip())
            except ValueError:
                return {"passed": False, "tests": [], "feedback": "请只返回函数结果，不打印额外内容", "execution": "invalid_output"}
            checks = [
                {"name": case["name"], "passed": isinstance(actual, list) and len(actual) == len(tests) and output_matches(actual[i], case["expected"])}
                for i, case in enumerate(tests)
            ]
            passed = all(check["passed"] for check in checks)
            completed = {
                "passed": passed,
                "tests": checks,
                "feedback": "所有测试用例通过" if passed else "部分边界用例未通过，请根据用例名称检查实现",
                "execution": "completed",
            }
            if task["kind"] == "sql" and task.get("sql_skills"):
                completed["sql_observations"] = sql_observations(task["sql_skills"], tests, actual)
            return completed
        finally:
            await docker.delete(f"/containers/{container_id}", params={"force": "1", "v": "1"})


def _invalid_source() -> dict:
    """保留已有无效源码响应。"""
    return {
        "passed": False,
        "tests": [],
        "feedback": "本题仅接受目标函数定义，支持循环、条件、列表和常用内建函数；请移除导入、属性访问、装饰器及顶层执行代码。",
        "execution": "invalid_source",
    }


def _workbench_script(source: str, task: dict, tests: list[dict]) -> str:
    """在子进程中编码有限大小的结果，只留下失败类别。"""
    inputs = json.dumps([case["input"] for case in tests], ensure_ascii=False, allow_nan=False)
    return f"""
import sys
try:
    executable = compile({source!r}, '<candidate>', 'exec')
except SyntaxError:
    print('{{"execution":"invalid_source"}}')
else:
    parts = []
    size = 2
    try:
        exec(executable, namespace)
        for args in json.loads({inputs!r}):
            result = namespace[{task["function"]!r}](*args)
            try:
                part = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
            except (ValueError, TypeError, OverflowError, RecursionError):
                print('{{"execution":"invalid_output"}}')
                break
            size += len(part) + bool(parts)
            if size > 32000:
                print('{{"execution":"invalid_output"}}')
                break
            parts.append(part)
        else:
            sys.stdout.buffer.write(b'[' + b','.join(parts) + b']')
    except Exception:
        print('{{"execution":"error"}}')
"""


def sql_observations(skills: list[str], tests: list[dict], actual: list) -> dict[str, str]:
    """比较 SQL 实际输出与用例，按作答汇总可观测现象；不为缺失的行推断计数。"""
    observations = {skill: [] for skill in skills}
    if not isinstance(actual, list) or len(actual) != len(tests):
        return dict.fromkeys(skills, "unobserved")
    has_counts = "count_matches" in observations
    for case, rows in zip(tests, actual, strict=True):
        # 各题的第一列是整数实体 ID。输出结构不可比时，保留整题评分，跳过细粒度归因。
        if not isinstance(rows, list) or any(not isinstance(row, list) or len(row) != 2 or type(row[0]) is not int for row in rows):
            for outcomes in observations.values():
                outcomes.append("unobserved")
            continue
        by_key: dict[int, list] = {}
        for key, value in rows:
            by_key.setdefault(key, []).append(value)
        for key, expected in case["expected"]:
            values = by_key.get(key, [])
            if "preserve_rows" in observations and (expected is None or (has_counts and expected == 0)):
                preserved = bool(values) if has_counts else values == [None]
                observations["preserve_rows"].append("matched" if preserved else "mismatched")
            if has_counts:
                if len(values) != 1:
                    observations["count_matches"].append("unobserved")
                else:
                    observations["count_matches"].append("matched" if values[0] == expected else "mismatched")

    summary = {}
    for skill, outcomes in observations.items():
        if "mismatched" in outcomes:
            summary[skill] = "mismatched"
        elif outcomes and "unobserved" not in outcomes:
            summary[skill] = "matched"
        else:
            summary[skill] = "unobserved"
    return summary


SAFE_BUILTINS = (
    "len",
    "min",
    "max",
    "sum",
    "range",
    "enumerate",
    "zip",
    "sorted",
    "reversed",
    "abs",
    "all",
    "any",
    "list",
    "tuple",
    "set",
    "dict",
    "int",
    "str",
    "float",
    "bool",
)


class _DisallowedOutput(ValueError):
    """工作台候选函数禁止调用标准输出函数。"""


def output_matches(actual, expected) -> bool:
    """按 JSON 类型比较输出，数值按值比较，布尔值不能充当数字。"""
    todo = [(actual, expected)]
    while todo:
        a, b = todo.pop()
        if type(a) is not type(b):
            if type(a) not in {int, float} or type(b) not in {int, float}:
                return False
        if isinstance(a, list):
            if len(a) != len(b):
                return False
            todo.extend(zip(a, b, strict=True))
        elif isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            todo.extend((a[key], b[key]) for key in a)
        elif a != b:
            return False
    return True


def _preview(value) -> str:
    """对外只给有上限的安全JSON文本，无法完整显示时明确标注。"""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    raw = raw.encode("utf-8", "backslashreplace").decode("utf-8")
    return raw if len(raw) <= 512 else raw[:500] + "…（已截断）"


def _build_eval_result(task: dict, tests: list[dict], text: str) -> dict:
    """统一将执行器 stdout 转为结构化判分结果，工作台不返回底层异常细节。"""
    try:
        actual = json.loads(text.strip())
    except (ValueError, RecursionError):
        return {"passed": False, "tests": [], "feedback": "请只返回函数结果，不打印额外内容", "execution": "invalid_output"}
    project = task.get("family_id") == "project-example"
    if project and (not isinstance(actual, list) or len(actual) != len(tests)):
        return {"passed": False, "tests": [], "feedback": "项目样例未取得完整输出", "execution": "invalid_output"}
    if task.get("workbench") and isinstance(actual, dict):
        execution = actual.get("execution")
        if execution == "invalid_source":
            return _invalid_source()
        if execution == "invalid_output":
            return {"passed": False, "tests": [], "feedback": "输出超限或包含非法返回值", "execution": "invalid_output"}
        return {"passed": False, "tests": [], "feedback": "代码执行失败，请检查边界条件。", "execution": "error"}
    if task.get("custom"):
        if not isinstance(actual, list) or len(actual) != len(tests):
            return {"passed": False, "tests": [], "feedback": "输出长度不匹配", "execution": "invalid_output"}
        return {"passed": True, "tests": [], "feedback": "运行完成", "execution": "completed", "actual": actual}
    checks = []
    for i, case in enumerate(tests):
        ok = (isinstance(actual, list) and len(actual) == len(tests)
              and output_matches(actual[i], case["expected"]))
        item: dict = {"name": case["name"], "passed": ok}
        if task.get("workbench") and i in task.get("public_indices", ()) and isinstance(actual, list) and len(actual) == len(tests):
            # 下标由判题端从冻结题面确定，不接受客户端提交的可见性。
            item["actual_preview"] = _preview(actual[i])
            item["expected_preview"] = _preview(case["expected"])
        elif not task.get("workbench") and (project or not ok) and isinstance(actual, list) and i < len(actual):
            item["actual_preview"] = repr(actual[i])[:180]
            item["expected_preview"] = repr(case["expected"])[:180]
        checks.append(item)
    passed = all(check["passed"] for check in checks)
    completed = {
        "passed": passed,
        "tests": checks,
        "feedback": "所有测试用例通过" if passed else "部分边界用例未通过，请根据失败用例检查实现",
        "execution": "completed",
    }
    if task["kind"] == "sql" and task.get("sql_skills"):
        completed["sql_observations"] = sql_observations(task["sql_skills"], tests, actual)
    return completed


async def _execute_local_subprocess(script: str, task: dict, tests: list[dict]) -> dict:
    """零 Docker 开源模式：以独立隔离参数 (-I) 运行受限子进程，严格控制超时与输出长度。"""
    piped = task.get("workbench", False)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        *(["-"] if piped else ["-c", script]),
        stdin=asyncio.subprocess.PIPE if piped else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(input=script.encode("utf-8") if piped else None), timeout=8.0)
    except (TimeoutError,asyncio.CancelledError) as exc:
        if proc.returncode is None:
            proc.kill()
        await proc.communicate()
        if isinstance(exc,asyncio.CancelledError):
            raise
        return {"passed": False, "tests": [], "feedback": "执行超过 8 秒，请检查死循环或查询复杂度", "execution": "timeout"}
    if proc.returncode != 0:
        err_text = (stderr or stdout).decode("utf-8", errors="replace")[:2000]
        return {
            "passed": False,
            "tests": [],
            "feedback": "代码或查询执行失败，请检查语法和函数名称",
            **({} if task.get("workbench") else {"output": err_text}),
            "execution": "error",
        }
    if task.get("workbench") and len(stdout) > 32000:
        return {"passed": False, "tests": [], "feedback": "输出超限", "execution": "invalid_output"}
    text = stdout.decode("utf-8", errors="replace")[:32000]
    return _build_eval_result(task, tests, text)


class UnsupportedOperation(ValueError):
    """供作者定位未获准的调用；不返回源代码或内部测试。"""

    def __init__(self, node: ast.Call | ast.Attribute, operation: str):
        super().__init__(f"第{node.lineno}行的 {operation[:48]} 不在本题允许的调用范围内。")


def validate_function(source: str, name: str):
    """受限函数 AST 校验：允许安全数据结构方法，严禁导入、反射、魔术属性和任意调用。"""
    tree = ast.parse(source)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef) or tree.body[0].name != name:
        raise ValueError("Expected one target function")
    function = tree.body[0]
    if function.decorator_list:
        raise ValueError("No decorators")
    forbidden = (
        ast.Import,
        ast.ImportFrom,
        ast.Global,
        ast.Nonlocal,
        ast.ClassDef,
        ast.AsyncFunctionDef,
        ast.With,
        ast.AsyncWith,
    )
    for node in ast.walk(tree):
        if isinstance(node, forbidden) or (isinstance(node, ast.Name) and node.id != "_" and node.id.startswith("_")):
            raise ValueError("Unsupported syntax")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr not in SAFE_ATTR_METHODS:
                raise UnsupportedOperation(node, node.attr)
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in {"print", "input"}:
                    raise _DisallowedOutput("Disallowed IO call")
                if node.func.id not in (*SAFE_BUILTINS, name):
                    raise UnsupportedOperation(node, node.func.id)
            elif isinstance(node.func, ast.Attribute):
                if node.func.attr.startswith("_") or node.func.attr not in SAFE_ATTR_METHODS:
                    raise UnsupportedOperation(node, node.func.attr)
            else:
                raise ValueError("Unsupported call target")
    return function
