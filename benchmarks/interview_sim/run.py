"""让模拟候选人在一个已经启动的砺知上面完整场，记录存到out/<名>/。会调真实模型，会花钱。

    python benchmarks/interview_sim/run.py after                 六位各面一场
    python benchmarks/interview_sim/run.py after --only D5       只面一位

走的是页面用的同一组接口。实例怎么启动、要设哪几个环境变量，见README。中断了原样再跑，只补没面完的人。
"""

import argparse
import hashlib
import subprocess
import sys
import time
import urllib.error
import uuid

from candidate import Candidate
from common import APP_URL, CANDIDATE_MODEL, HERE, OUT, Clock, HttpFail, http, load, people, save, slim, used

SPEAK_QUESTION, SPEAK_ANSWER = 5.0, 4.0  # 每秒字数：念题、开口回答。用来换算本场过了多久
NETWORK = (HttpFail, urllib.error.URLError, OSError)


# —— 页面上“现在问的是哪一句”的同一套算法（frontend/src/product/model.ts、reviewTurns.ts）——
def current(session, turns):
    agenda = session["agenda"]
    stage = agenda["plan"]["stages"][agenda["index"]]
    mine = [t for t in turns if t.get("session_id") == session["session_id"] and not t.get("retracted")]
    relevant = [t for t in mine if t.get("stage_id") == stage["id"]]
    replaced = {t.get("correction_of") for t in relevant if t.get("correction_of")}
    carrier = next((t for t in reversed(relevant) if t.get("next_action") not in ("wait", "control") and t["turn_id"] not in replaced), None)
    entry = next((t for t in mine if t["turn_id"] == stage.get("entry_turn_id")), None) if stage.get("entry_turn_id") else None
    carrier = carrier or entry
    latest = relevant[-1] if relevant else None
    waiting = latest.get("followup_question") if latest and latest.get("next_action") == "wait" else None
    question = (carrier or {}).get("followup_question") or stage["opening"]
    qid = (carrier or {}).get("next_question_id") or (carrier or {}).get("question_id") or (carrier or {}).get("turn_id") or "opening:" + stage["id"]
    said = waiting or (mine[-1].get("followup_question") if mine else None) or question
    return stage, question, qid, said


class Api:
    def __init__(self, base, token):
        self.base, self.token, self.headers = base, token, {"Authorization": "Bearer " + token}

    def __call__(self, method, path, body=None, timeout=120):
        return http(method, self.base + path, body, self.headers, timeout)


def login(clock, base=APP_URL):
    """用体验身份登录，每人一个。凭证按真实时间核对，所以登录那一下先把时钟拨回来。"""
    offset = clock.offset
    clock.set(0)
    try:
        return Api(base, http("POST", base + "/api/auth/demo")["access_token"])
    finally:
        clock.set(offset)


def prepare_mission(api, person):
    mission = api("POST", "/api/proofpilot/missions", {"title": f"{person['company']} · {person['role']}"[:120], "role": person["role"][:40], "jd": person["jd"]})
    mid = mission["id"]
    projects = [{"name": p["name"], "contribution": p["contribution"], "stack": p["stack"], "result": p["result"], "quote": p["quote"]} for p in person["projects"]]
    dossier = {"role": person["role"], "company": person["company"], "jd": person["jd"], "company_context": person["company_context"],
               "education": person["education"], "skills": person["skills"], "projects": projects, "base_id": None}
    saved = api("PUT", f"/api/studio/dossiers/{mid}", dossier)
    return mid, saved["id"], dossier


def start_session(api, mid, dossier_id, dossier, minutes):
    # 与页面默认一致：完整面试、正式风格、中文；只把实战写代码换成口述（模拟候选人不会写代码）。
    profile = {"role": dossier["role"], "company": dossier["company"], "jd": dossier["jd"], "contribution": dossier["projects"][0]["contribution"],
               "goal": "", "experience": "campus", "difficulty": "adaptive", "track": "rounds", "interviewer": "panel", "style": "formal",
               "language": "zh", "use_history": False}
    request = {"profile": profile, "evidence_mode": "direct", "minutes": minutes, "dossier_id": dossier_id,
               "live": {"kind": "full", "round": "technical", "focus": "balanced", "practice": "oral"}}
    preview = api("POST", f"/api/studio/interview-plan/{mid}", request)
    state = api("GET", f"/api/studio/state/{mid}")
    probes = preview.get("probes") or {}
    plan = {**request, "stages": [{"id": s["id"], "minutes": s["minutes"]} for s in preview["stages"]],
            "revisit": [r["gap_id"] for r in probes.get("revisits", [])], "slip": bool((probes.get("slip") or {}).get("available"))}
    if "check" in probes:  # 有当场核对的版本，页面默认打开
        plan["check"] = bool(probes["check"].get("available"))
    session = api("POST", f"/api/studio/interview-session/{mid}", {
        "operation": "start", "duration_minutes": minutes, "expected_revision": (state.get("interview_session") or {}).get("revision", 0), "plan": plan}, timeout=200)
    return session, preview, plan


def begin(api, person, seed, minutes, mid, dossier_id, dossier):
    session, preview, plan = start_session(api, mid, dossier_id, dossier, minutes)
    return {"person": person["id"], "name": person["name"], "overall": person["overall"], "seed": seed, "session_id": session["session_id"],
            "mission_id": mid, "plan": plan, "stages": [{k: s.get(k) for k in ("id", "title", "minutes", "opening", "host")} for s in preview["stages"]],
            "turns": [], "errors": []}


def talk(api, clock, candidate, person, record, minutes, *, max_turns=70):
    """一问一答，直到候选人说没有问题了。结束场次是下一步的事。"""
    mid, sid, history = record["mission_id"], record["session_id"], []
    record["finished_reason"] = "turn_cap"
    for n in range(1, max_turns + 1):
        state = api("GET", f"/api/studio/state/{mid}")
        session = state["interview_session"]
        elapsed = session["elapsed_seconds"]
        if n == 2 and record["turns"] and elapsed < record["turns"][0]["virtual_seconds"] * 0.8:
            raise SystemExit("虚拟时钟没有接到砺知上：第一轮说完了，面试里的时间没有走。启动砺知时要设SIM_CLOCK和PYTHONPATH，见README。")
        if elapsed > minutes * 60 * 1.3:
            record["finished_reason"] = "over_time"
            break
        stage, question, qid, said = current(session, state["counterfactual_turns"])
        if not history or history[-1] != ("面试官", said):
            history.append(("面试官", said))
        reply = candidate.reply(stage=stage["id"], question=question, question_id=qid, history=history, interviewer_said=said)
        virtual = len(said) / SPEAK_QUESTION + reply["pause"] + len(reply["say"]) / SPEAK_ANSWER
        clock.advance(virtual)
        history.append(("我", reply["say"]))
        body = {"session_id": sid, "expected_revision": session["revision"], "answer": reply["say"], "client_submission_id": uuid.uuid4().hex, "interaction_mode": "text"}
        item = {"n": n, "stage_id": stage["id"], "question": question, "question_id": qid, "interviewer_said": said, "candidate": reply,
                "virtual_seconds": round(virtual, 1), "elapsed_before": elapsed, "response": None}
        record["turns"].append(item)
        for attempt in (1, 2):  # 失败后和真人一样再点一次发送
            began = time.perf_counter()
            try:
                item["response"] = api("POST", f"/api/studio/interview-session/{mid}/answer", body, timeout=90)
                item.update(latency_ms=round((time.perf_counter() - began) * 1000), attempts=attempt)
                break
            except NETWORK as error:
                record["errors"].append({"n": n, "status": getattr(error, "status", None), "error": str(error)[:400]})
                if getattr(error, "status", None) == 409:
                    break
        if item["response"] is None:
            if len(record["errors"]) >= 6:
                record["finished_reason"] = "too_many_errors"
                break
            continue
        print(f"  {person['id']} 第{n}轮 {stage['id']} {reply['act']} {item['latency_ms']}毫秒，面试过了{elapsed // 60}分", flush=True)
        if reply["act"] == "done" or item["response"].get("next_action") == "finish":
            record["finished_reason"] = "candidate_done" if reply["act"] == "done" else "interviewer_closed"
            break


def close(api, record, *, review=True):
    """结束场次，要的话生成复盘。"""
    mid, sid = record["mission_id"], record["session_id"]
    session = api("GET", f"/api/studio/state/{mid}")["interview_session"]
    record["closed"] = api("POST", f"/api/studio/interview-session/{mid}", {"operation": "finish", "session_id": sid, "expected_revision": session["revision"]}, timeout=200)
    record["final_turns"] = [t for t in api("GET", f"/api/studio/state/{mid}")["counterfactual_turns"] if t.get("session_id") == sid]
    if review:
        try:
            record["review"] = api("POST", f"/api/studio/report/{mid}/sessions/{sid}/feedback", timeout=300)
        except NETWORK as error:
            record["errors"].append({"n": "review", "error": str(error)[:400]})
    return record


def about(args):
    """这一批是怎么跑的。接着跑时必须全都一样，不然几场拼不成一批。"""
    sha = {f: hashlib.sha256((HERE / f).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16] for f in ("candidate.py", "run.py", "people.json", "vclock/sitecustomize.py")}
    commit = subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"commit": commit, "files": sha, "candidate_model": CANDIDATE_MODEL, "seed": args.seed, "minutes": args.minutes, "review": not args.no_review}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--only", default="", help="逗号分隔的编号")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--no-review", action="store_true", help="不生成复盘，省一点钱，复盘那一项就没有数")
    args = ap.parse_args()
    who, folder, meta = people(), OUT / args.name, about(args)
    todo = [p for p in (args.only.split(",") if args.only else who) if not (folder / f"{p}.json").exists()]
    if (folder / "meta.json").exists() and load(folder / "meta.json") != meta:
        raise SystemExit("这个名字下已有别的条件跑出来的结果，换一个名字。")
    save(folder / "meta.json", meta)
    clock, failed = Clock(), []
    for pid in todo:
        try:
            api = login(clock)
            record = begin(api, who[pid], args.seed, args.minutes, *prepare_mission(api, who[pid]))
            talk(api, clock, Candidate(who[pid], args.seed), who[pid], record, args.minutes)
            save(folder / f"{pid}.json", slim(close(api, record, review=not args.no_review)))
        except NETWORK as error:
            failed.append(pid)
            print(f"{pid}没面完：{str(error)[:200]}。先面下一位", flush=True)
            continue
        print(f"{pid}面完，{len(record['turns'])}轮，{record['closed']['elapsed_seconds'] / 60:.1f}分钟，出错{len(record['errors'])}次", flush=True)
    print(f"候选人这一侧调模型{used['calls']}次，输入{used['input_tokens']}、输出{used['output_tokens']}词元。面试官那一侧的用量在每轮记录的usage里。")
    if failed:
        sys.exit(f"没面完的：{'、'.join(failed)}。原样再跑一次只补他们。")


if __name__ == "__main__":
    main()
