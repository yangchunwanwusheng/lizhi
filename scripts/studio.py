"""本机单地址入口。准备材料和前端资源不必等待可选工作流完成冷启动。"""

import asyncio
import json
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
PORT = int(os.getenv("STUDIO_PORT", "18962"))
FLOW = int(os.getenv("STUDIO_WORKFLOW_PORT", "18960"))


def start_flow():
    if os.getenv("JIUWEN_URL") or not all(
        os.getenv(s) for s in ("BASE_URL", "MODEL", "API_KEY")
    ):
        return None
    if PORT == FLOW:
        raise RuntimeError("网页和工作流需要不同的端口。")
    root = ROOT / "services" / "jiuwen"
    python = (
        root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    )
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
    app.state.workflow_state = "starting"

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
        os.environ["JWT_SECRET_KEY"] = secrets.token_hex(32)
    os.environ.setdefault(
        "CORS_ORIGINS", f"http://127.0.0.1:{PORT},http://localhost:{PORT}"
    )
    workflow = start_flow()
    try:
        sys.path.insert(0, str(ROOT / "backend"))
        from proofpilot.api.main import app

        if workflow is not None:
            bind_workflow(app, workflow)
        app.add_middleware(
            TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"]
        )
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
