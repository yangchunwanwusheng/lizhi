"""“学会怎么面你”的三组对照：不学（none）、学了先排练再用（gated）、学了不排练直接用（ungated）。会调真实模型，会花钱。

    backend/.venv/Scripts/python.exe benchmarks/interview_sim/evolve.py evo --people D5
    python benchmarks/interview_sim/evolve_fit.py evo --judge --who

每位先面第一场，把数据库复制成几份，各自学或不学，隔一天再面第二场。第二场有没有更合他，由evolve_fit.py数。
三组要用不同的开关和同一份第一场，所以这个脚本自己启动和关掉砺知（先用scripts/start.ps1装好依赖、构建好页面）。
不替候选人点复盘里的反馈按钮：按钮直接对应偏好，一点等于把答案告诉系统。
"""

import argparse
import copy
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
import urllib.error

from candidate_evolve import Candidate
from common import HERE, OUT, Clock, HttpFail, http, people, save, slim
from run import NETWORK, Api, begin, close, login, prepare_mission, talk

ROOT = HERE.parents[1]
MODES = {"none": "off", "gated": "on", "ungated": "ungated"}
SEED, MINUTES, PORT = 101, 30, int(os.environ.get("SIM_EVOLVE_PORT", "18972"))


class Instance:
    """用某一份数据库、某一种学习开关启动砺知。"""

    def __init__(self, db, mode, clock, secret):
        self.base = f"http://127.0.0.1:{PORT}"
        env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}", "STUDIO_PORT": str(PORT), "STUDIO_WORKFLOW_PORT": str(PORT + 1),
               "STUDIO_COACH_MODE": mode, "SIM_CLOCK": str(clock.path), "PYTHONPATH": str(HERE / "vclock"), "JWT_SECRET_KEY": secret}
        self.proc = subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/studio.py")], cwd=ROOT, env=env)

    def __enter__(self):
        try:
            for _ in range(150):
                if self.proc.poll() is not None:
                    raise SystemExit("砺知没启动起来，原因在上面的输出里。")
                try:
                    if http("GET", self.base + "/api/system/ready", timeout=3).get("workflow_state") == "ready":
                        return self
                except (HttpFail, urllib.error.URLError, OSError, ValueError):
                    pass
                time.sleep(2)
            raise SystemExit("等了五分钟还没就绪。检查模型地址和密钥有没有配置。")
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *_):
        self.proc.terminate()
        self.proc.wait(timeout=30)
        time.sleep(2)  # 等工作流那个进程也退掉、端口放出来


def copy_db(src, dst):
    dst.unlink(missing_ok=True)
    a, b = sqlite3.connect(src), sqlite3.connect(dst)
    with b:
        a.backup(b)
    a.close()
    b.close()


def learn(api, mid, sid):
    api("POST", f"/api/approaches/sessions/{sid}/feedback", {}, timeout=60)
    progress = None
    for _ in range(90):
        progress = api("GET", f"/api/approaches/sessions/{sid}")
        if progress.get("state") in ("done", "failed", "none"):
            break
        time.sleep(2)
    return {"progress": progress, "items": api("GET", f"/api/approaches?mission_id={mid}").get("items")}


def one_person(folder, person, arms):
    pid, secret = person["id"], secrets.token_hex(32)
    work = folder / "work" / pid
    work.mkdir(parents=True, exist_ok=True)
    os.environ["SIM_CLOCK"] = str(work / "clock.txt")
    (work / "clock.txt").write_text("0", "ascii")
    clock, first_db = Clock(), work / "first.db"
    first_db.unlink(missing_ok=True)
    with Instance(first_db, MODES["none"], clock, secret) as inst:
        api = login(clock, inst.base)
        mission = prepare_mission(api, person)
        first = begin(api, person, SEED, MINUTES, *mission)
        talk(api, clock, Candidate(person, SEED), person, first, MINUTES)
        session = api("GET", f"/api/studio/state/{mission[0]}")["interview_session"]
        api("POST", f"/api/studio/interview-session/{mission[0]}", {"operation": "pause", "session_id": first["session_id"], "expected_revision": session["revision"]})
    paused_at, results = clock.offset, {}
    for arm in arms:
        copy_db(first_db, work / f"{arm}.db")
        clock.set(paused_at)
        with Instance(work / f"{arm}.db", MODES[arm], clock, secret) as inst:
            api = Api(inst.base, api.token)
            record = close(api, copy.deepcopy(first), review=False)
            learning = learn(api, mission[0], first["session_id"]) if arm != "none" else None
            ideas = ideas_of(work / f"{arm}.db", first["session_id"]) if learning else []
            clock.advance(86400)  # 隔天
            second = begin(api, person, SEED + 1, MINUTES, *mission)
            talk(api, clock, Candidate(person, SEED + 1), person, second, MINUTES)
            close(api, second, review=False)
        results[arm] = {"s1": {"person": pid, "learning": learning, "ideas": ideas}, "s2": {**slim_evolve(second), "ended_at": time.time()}}
        print(f"{pid} {arm}做完，第二场{len(second['turns'])}轮", flush=True)
    save(folder / "shared" / f"{pid}-s1.json", slim_evolve(record))
    for arm, result in results.items():  # 几组都做完才存：半路断了要连第一场一起重来，不然各组接的不是同一场
        for name, value in result.items():
            save(folder / arm / f"{pid}-{name}.json", value)


def ideas_of(db, sid):
    """教练提的每一条和最后的裁定。页面接口只给了一部分，从这台机器的库里读。"""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT log FROM proofpilot_approach_studies WHERE session_id=?", (sid,)).fetchone()
    finally:
        con.close()
    return [{**{k: i.get(k) for k in ("knob", "value", "line", "because", "why", "kept", "state")}, "ruling": {"why": (i.get("ruling") or {}).get("why")}}
            for i in (json.loads(row[0]).get("ideas") or [] if row else [])]


def slim_evolve(record):
    """在slim的基础上多留两样：这一句是不是模型当场想的，候选人这一轮照手册演了哪几条。"""
    small = slim(record)
    for kept, full in zip(small["turns"], record["turns"], strict=True):
        if wording := ((full.get("response") or {}).get("decision") or {}).get("wording"):
            kept["response"]["decision"]["wording"] = wording
        dice = full["candidate"].get("dice") or {}
        kept["candidate"]["dice"] = {k: dice[k] for k in ("seen", "shown", "if_stuck", "shift", "slow") if k in dice}
    return small


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--people", default="D5")
    ap.add_argument("--arms", default="none,gated,ungated")
    args = ap.parse_args()
    arms, folder = args.arms.split(","), OUT / args.name
    if any(a not in MODES for a in arms):
        ap.error("组名只能是none、gated、ungated")
    for pid in args.people.split(","):
        if not all((folder / a / f"{pid}-s2.json").exists() for a in arms):
            try:
                one_person(folder, people()[pid], arms)
            except NETWORK as error:
                sys.exit(f"{pid}没做完：{str(error)[:200]}。原样再跑会从这位的第一场重来。")


if __name__ == "__main__":
    main()
