"""对本机独立的Compose测试项目执行双账号恢复和容器生命周期检查。

会写入合成数据并重启该项目的API，禁止对已有用户或共享的实例运行。
"""
from __future__ import annotations

import argparse
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError

from check_recovery import Client, check, seed_one, snapshot


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True, encoding="utf-8", timeout=90).strip()


def service(project: str, name: str) -> str:
    containers = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
                        "--filter", f"label=com.docker.compose.service={name}").splitlines()
    if len(containers) != 1:
        raise SystemExit(f"{project}需有一个正在运行的{name}容器")
    return containers[0]


def verify(base: str, state: dict) -> None:
    errors = check(base, state)
    if errors:
        raise SystemExit("\n".join(errors))


def check_events(text: str) -> int:
    """事件数量相同不能证明是同一批容器。按ID配对，不接受缺失或重复的生命周期。"""
    events = {}
    for line in text.splitlines():
        action, _, container = line.partition(" ")
        if action in {"create", "start", "die", "destroy"} and container:
            events.setdefault(container, []).append(action)
    if not events or any(row != ["create", "start", "die", "destroy"] for row in events.values()):
        raise SystemExit("未取得完整的判题容器事件，请检查事件缓冲区和其他并发任务")
    return len(events)


def run(project: str) -> None:
    api = service(project, "api")
    host, _, port = docker("port", service(project, "frontend"), "80/tcp").partition(":")
    if host != "127.0.0.1" or not port.isdecimal():
        raise SystemExit("只支持前端单独绑定到127.0.0.1的本机项目")
    base = f"http://127.0.0.1:{port}"
    if docker("exec", api, "printenv", "SANDBOX_MODE") != "docker" or (
        docker("exec", api, "printenv", "PROOFPILOT_RUNNER_INSTANCE") != project
    ):
        raise SystemExit("请使用隔离配置，且实例标识应为测试项目名")
    label = f"label=proofpilot.instance={project}"
    if docker("ps", "-aq", "--filter", label):
        raise SystemExit("项目已有判题容器，先检查其他任务是否还在使用")
    start = int(time.time())
    with ThreadPoolExecutor(max_workers=2) as pool:
        accounts = list(pool.map(lambda _: seed_one(base, uuid.uuid4().hex[:8]), range(2)))
    state = {"accounts": accounts, "snapshots": {a["mark"]: snapshot(base, a)[0] for a in accounts}}
    verify(base, state)
    then = time.monotonic()
    docker("restart", api)
    while time.monotonic() - then < 120:
        try:
            if Client(base).call("GET", "system/ready")[0] == 200:
                break
        except (URLError, ConnectionError):
            pass
        time.sleep(1)
    else:
        raise SystemExit("重启后API未就绪")
    print(f"重启至就绪用时{time.monotonic() - then:.1f}秒")
    verify(base, state)
    events = docker("events", "--since", str(start), "--until", str(int(time.time()) + 1),
                    "--filter", "type=container", "--filter", label, "--format", "{{.Action}} {{.Actor.ID}}")
    count = check_events(events)
    if docker("ps", "-aq", "--filter", label):
        raise SystemExit("判题容器有残留，请检查实例")
    print(f"双账号隔离与恢复通过，{count}个判题容器均已正常退出并回收")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart-test-project", required=True, metavar="PROJECT", help="仅用于本机独立测试的Compose项目名")
    run(parser.parse_args().restart_test_project)
