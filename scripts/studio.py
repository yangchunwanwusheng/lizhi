"""本机单地址入口。准备材料和前端资源不必等待可选工作流完成冷启动。"""

import asyncio
import json
import mimetypes
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

import uvicorn
from dotenv import load_dotenv
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
if not os.getenv("STUDIO_PROXY_PUBLIC_HOSTS"):
    # 这个入口只绑在本机、自己用。开着代理软件时，贴进来的网址也要能读；连接始终校验原站证书。
    os.environ["STUDIO_PROXY_PUBLIC_HOSTS"] = "*"
PORT = int(os.getenv("STUDIO_PORT", "18962"))
FLOW = int(os.getenv("STUDIO_WORKFLOW_PORT", "18960"))


def session_key(path):
    """登录凭证的密钥要跨重启保留：体验身份没有密码，密钥一换，它的记录就再也打不开了。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="ascii") as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    value = path.read_text("ascii").strip()
    if len(value) < 32:
        raise RuntimeError(f"{path}内容不完整，删掉它再启动。")
    return value


def bind_children():
    """网页进程被强杀时收不了尾，工作流会留下来占着端口，下次启动不了。交给系统一起结束。"""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):
        _fields_ = [("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    api = ctypes.WinDLL("kernel32")
    api.CreateJobObjectW.restype = api.GetCurrentProcess.restype = wintypes.HANDLE
    api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = api.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE；句柄随本进程关闭
    if api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        api.AssignProcessToJobObject(job, api.GetCurrentProcess())


def has_provider():
    return all(os.getenv(s) for s in ("BASE_URL", "MODEL", "API_KEY"))


def start_flow():
    if os.getenv("JIUWEN_URL"):
        return None
    if not has_provider() and (os.getenv("JIUWEN_RECEIPT_URL") or os.getenv("STUDIO_LOCAL_RECEIPTS", "1") != "1"):
        return None
    if PORT == FLOW:
        raise RuntimeError("网页和工作流需要不同的端口。")
    root = ROOT / "services" / "jiuwen"
    python = (
        root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
    if not has_provider() and not python.is_file():
        print("未安装本机工作流，内置实验仅展示执行记录。", flush=True)
        return None
    if not os.environ.get("JIUWEN_SERVICE_TOKEN"):
        os.environ["JIUWEN_SERVICE_TOKEN"] = secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", FLOW))
    return subprocess.Popen(
        [
            str(python),
            "-B",
            "-X",
            "utf8",
            "-m",
            "uvicorn",
            "server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(FLOW),
            "--log-level",
            "warning",
            "--no-access-log",
        ],
        cwd=root,
    )


def is_ready(client, url):
    try:
        with client.open(url + "/health", timeout=0.55) as response:
            status = json.load(response)
            return (
                status.get("engine") == "openjiuwen" and status.get("status") == "ready"
            )
    except (OSError, ValueError, AttributeError):
        return False


async def watch_flow(app, workflow):
    """只轮询本机子进程。启动阶段不误报在线，进程意外退出时不悄悄切换到本地提纲。"""
    url = f"http://127.0.0.1:{FLOW}"
    if not has_provider():
        # 复核服务启动不阻塞提纲面试，也不启用面试/讲评模型。
        os.environ["JIUWEN_RECEIPT_URL"] = url
        try:
            while workflow.poll() is None:
                await asyncio.sleep(2)
        finally:
            os.environ.pop("JIUWEN_RECEIPT_URL", None)
        print("本机回执复核服务已退出，内置实验仍可查看运行记录。", file=sys.stderr, flush=True)
        return
    client = build_opener(ProxyHandler({}))
    started = time.monotonic()
    while workflow.poll() is None:
        if app.state.workflow_state == "starting":
            if await asyncio.to_thread(is_ready, client, url):
                os.environ["JIUWEN_URL"] = url
                app.state.workflow_state = "ready"
                print(
                    f"openJiuwen已就绪，用时{time.monotonic() - started:.1f}秒",
                    flush=True,
                )
            elif time.monotonic() - started >= 150:
                app.state.workflow_state = "slow"
        elif app.state.workflow_state == "slow" and await asyncio.to_thread(
            is_ready, client, url
        ):
            os.environ["JIUWEN_URL"] = url
            app.state.workflow_state = "ready"
        await asyncio.sleep(1 if app.state.workflow_state == "starting" else 4)
    app.state.workflow_state = "unavailable"
    print(
        "本机工作流已退出，已保存的材料和复盘仍可查看。请检查工作流日志。",
        file=sys.stderr,
        flush=True,
    )


def bind_workflow(app, workflow):
    lifespan = app.router.lifespan_context
    app.state.workflow_state = "starting" if has_provider() else "offline"

    @asynccontextmanager
    async def including_workflow(application):
        async with lifespan(application):
            watcher = asyncio.create_task(watch_flow(application, workflow))
            try:
                yield
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    app.router.lifespan_context = including_workflow


def main():
    dist = ROOT / "frontend/dist"
    if not (dist / "index.html").is_file():
        raise RuntimeError("前端尚未构建，请先运行启动脚本。")
    if not os.environ.get("JWT_SECRET_KEY"):
        os.environ["JWT_SECRET_KEY"] = session_key(ROOT / "data" / "session.key")
    os.environ.setdefault(
        "CORS_ORIGINS", f"http://127.0.0.1:{PORT},http://localhost:{PORT}"
    )
    bind_children()
    workflow = start_flow()
    try:
        sys.path.insert(0, str(ROOT / "backend"))
        from proofpilot.api.main import app

        if workflow is not None:
            bind_workflow(app, workflow)
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"]
        )
        # 部分 Windows 注册表将 .svg 映射为浏览器无法解码的 image/svg。
        mimetypes.add_type("image/svg+xml", ".svg")
        app.mount("/", StaticFiles(directory=dist, html=True), name="studio")
        print(f"砺知 http://127.0.0.1:{PORT}/", flush=True)
        uvicorn.run(
            app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False
        )
    finally:
        if workflow and workflow.poll() is None:
            workflow.terminate()
            workflow.wait(timeout=10)


if __name__ == "__main__":
    main()
