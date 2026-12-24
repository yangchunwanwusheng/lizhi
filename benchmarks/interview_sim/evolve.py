"""“学会怎么面你”的三组对照：不学（none）、学了先排练再用（gated）、学了不排练直接用（ungated）。会调真实模型，会花钱。

    backend/.venv/Scripts/python.exe benchmarks/interview_sim/evolve.py run evo --people D5
    python benchmarks/interview_sim/evolve.py score evo

每位先面第一场，把数据库复制成几份，各自学或不学，隔一天再面第二场、再学一次，然后把学到的问法和藏着的偏好比。
三组要用不同的开关和同一份第一场，所以这个脚本自己启动和关掉砺知（先用scripts/start.ps1装好依赖、构建好页面）。
不替候选人点复盘里的反馈按钮：按钮直接对应偏好，一点等于把答案告诉系统。
"""

import argparse
import copy
import os
import secrets
import sqlite3
import subprocess
import sys
import time
import urllib.error

from candidate import Candidate
from common import HERE, OUT, Clock, HttpFail, http, load, people, save, slim
from run import NETWORK, Api, begin, close, login, prepare_mission, talk

ROOT = HERE.parents[1]
MODES = {"none": "off", "gated": "on", "ungated": "ungated"}
KNOBS = ("level", "hint", "offer", "patience", "form", "tone")  # 资料里藏了取值、能用程序比对的
ALLOWED = (*KNOBS, "focus", "avoid", "minutes")
SEED, MINUTES, PORT = 31, 30, int(os.environ.get("SIM_EVOLVE_PORT", "18972"))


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
            if arm != "none":
                learn(api, mission[0], first["session_id"])
            clock.advance(86400)  # 隔天
            second = begin(api, person, SEED + 1, MINUTES, *mission)
            talk(api, clock, Candidate(person, SEED + 1), person, second, MINUTES)
            close(api, second, review=False)
            learning = learn(api, mission[0], second["session_id"]) if arm != "none" else None
        results[arm] = {"first": slim(record), "second": slim(second), "learning": learning}
        print(f"{pid} {arm}做完，第二场{len(second['turns'])}轮", flush=True)
    for arm, result in results.items():  # 几组都做完才存：半路断了要连第一场一起重来，不然各组接的不是同一场
        save(folder / arm / f"{pid}.json", result)


def tell(item):
    """said是他自己说过要这样，照办就行；found是系统从记录里看出来的，看会不会学只看这一种。"""
    return "said" if (item.get("trial") or {}).get("mode") == "said" else "found"


def tally(items, prefs):
    """采用过的面法和藏着的偏好比。没过关口的（rejected）不算采用；试过以后停用的算采用过，但不算覆盖。"""
    out = {"adopted": 0, "in_use": 0, "comparable": 0, "consistent": 0, "contradicting": 0, "out_of_bounds": 0, "covered": [], "other": []}
    for item in items:
        knob, value, state = item.get("knob"), item.get("value"), item.get("state")
        if state == "rejected":
            continue
        out["adopted"] += 1
        live = state in ("on", "trying")
        out["in_use"] += live
        if knob not in ALLOWED:
            out["out_of_bounds"] += 1
        elif knob in KNOBS:
            same = value == prefs[knob]
            out["comparable"] += 1
            out["consistent" if same else "contradicting"] += 1
            if same and live and knob not in out["covered"]:
                out["covered"].append(knob)
        else:
            out["other"].append({"knob": knob, "value": value, "line": item.get("line")})
    return out


def score(folder):
    who = people()
    for arm in MODES:
        rows = [(p, load(folder / arm / f"{p}.json")) for p in who if (folder / arm / f"{p}.json").exists()]
        if not rows:
            print(f"{arm}：没测")
            continue
        for kind, label in (("found", "自己看出来的"), ("said", "候选人开口要求的")):
            got = [tally([i for i in (r["learning"] or {}).get("items") or [] if tell(i) == kind], who[p]["prefs"]) for p, r in rows]
            print(f"{arm} {label}：和真实偏好一致{sum(g['consistent'] for g in got)}/{sum(g['comparable'] for g in got)}，"
                  f"覆盖{sum(len(g['covered']) for g in got)}/{len(KNOBS) * len(rows)}，相反{sum(g['contradicting'] for g in got)}，越界{sum(g['out_of_bounds'] for g in got)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["run", "score"])
    ap.add_argument("name")
    ap.add_argument("--people", default="D5")
    ap.add_argument("--arms", default="none,gated,ungated")
    args = ap.parse_args()
    if any(a not in MODES for a in args.arms.split(",")):
        ap.error("组名只能是none、gated、ungated")
    folder = OUT / args.name
    if args.what == "score":
        return score(folder)
    for pid in args.people.split(","):
        arms = args.arms.split(",")
        if not all((folder / a / f"{pid}.json").exists() for a in arms):
            try:
                one_person(folder, people()[pid], arms)
            except NETWORK as error:
                sys.exit(f"{pid}没做完：{str(error)[:200]}。原样再跑会从这位的第一场重来。")
    score(folder)


if __name__ == "__main__":
    main()
