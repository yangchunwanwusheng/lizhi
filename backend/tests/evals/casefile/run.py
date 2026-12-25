"""案卷取材评测：同一批问题，比几种给材料的做法。不调用模型，可以反复跑。

    python tests/evals/casefile/run.py dev      两位开发用的候选人，40题
    python tests/evals/casefile/run.py final    第一版定稿时留出的一位，20题。跑过一次以后拿来找毛病，不再算没见过
    python tests/evals/casefile/run.py fresh    第二版定稿以后打开的两位，40题。跑过一次以后归开发用
    python tests/evals/casefile/run.py long_dev    中、大两种材料各一位，40题，开发用
    python tests/evals/casefile/run.py long_final  中、大两种材料各一位，40题，由没看过做法的人另外出。第三版定稿（2026年12月24日14:27）以后只跑过一次，再跑就不算没见过。
                                               当时案卷命中：中20/20，大19/20，误用和串项目都是0。
                                               全塞只按状态筛时，落在项目上的29问全都带进了别的项目的内容

前三套材料约三千词元，算“小”。“中”带三场往期，约九千。“大”带十二场以上往期、三个有代码的项目和长岗位说明，三万以上。

命中：这一问真正用得上的那句原话在不在给出去的内容里。
误用：已更正、已撤回、别的投递和本人没同意给的内容有没有混进去。
串项目：问的是一个项目，给出去的里面有没有别的项目的代码或问答。项目目录里列着别的项目名称和分工，那是标明了的，不算。
词元按字数估算，各做法用同一把尺子。时间是每轮多花的，含读库、挑选和过关。
"""

import asyncio
import importlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]
os.environ.update(PYTHON_DOTENV_DISABLED="1", API_KEY="", BASE_URL="", MODEL="", JIUWEN_URL="")

from proofpilot.api.routers.studio import _interview_turns  # noqa: E402
from proofpilot.core.datetime import utc_now  # noqa: E402
from proofpilot.core.db import User, db_manager  # noqa: E402
from proofpilot.domain import approach, casefile, coach, gaps, live_dialogue  # noqa: E402
from proofpilot.domain.models import Mission, Record  # noqa: E402
from proofpilot.domain.repository import records_for  # noqa: E402

TITLES = {"intro": "自我介绍", "resume": "项目经历", "knowledge": "岗位基础", "design": "系统设计", "match": "综合面"}
NAMES = ("全塞进去", "全塞，先按状态筛", "只给最近几轮", "改动前", "案卷", "案卷去掉处理器")


def _dossier(person, before=()):
    return {
        "role": person["role"], "company": person["company"], "jd": person["jd"], "company_context": person["company_context"],
        "priority": person["priority"], "education": person["education"], "skills": person["skills"], "exclusions": "", "links": [],
        "projects": [{"id": p["id"], "name": p["name"], "contribution": dict(before).get(p["id"], p["contribution"]), "stack": p["stack"],
                      "result": p["result"], "quote": "", "exclusions": p["exclusions"]} for p in person["projects"]]}


def _plan(person, sid, dossier_id, dossier, history=True):
    sources = {f"p-{p['id']}": {"scan_id": f"scan-{p['id']}", "version": "c" * 40, "scope": "", "repository": p["id"],
                                "pieces": [{"path": path, "line": line, "excerpt": text} for path, line, text in p["code"]]}
               for p in person["projects"] if p["code"]}
    profile = {"role": person["role"], "company": person["company"], "jd": person["jd"], "goal": person["goal"], "contribution": "",
               "language": "zh", "use_history": history, "experience": "junior", "difficulty": "adaptive"}
    stages = [{"id": k, "title": t, "minutes": 9, "host": "技术面试官", "opening": "请开始。", "project_id": None} for k, t in TITLES.items()]
    return {"session_id": sid, "live": {"kind": "full", "practice": "oral"}, "profile": profile, "stages": stages, "evidence_mode": "direct",
            "material": {"dossier_id": dossier_id, "dossier": dossier, "project_sources": sources, "origin": "repository", "scan_id": None}}


def _turn(sid, row, number):
    key, stage, pid, question, answer, extra = row
    return Record(id=key, kind="counterfactual_turn", request_id=f"{sid}:{number}", data={
        "session_id": sid, "session_revision": number, "stage_id": stage, "stage_title": TITLES[stage], "question": question, "answer": answer,
        "followup_question": "", "next_action": "clarify", "interaction_mode": "text", "answer_seconds": 40, "end_elapsed": number * 60,
        "decision": {"intent": "ask", "project_id": f"p-{pid}" if pid else None},
        **({"correction_of": extra["correction_of"]} if extra.get("correction_of") else {})})


async def seed(db, person):
    """写进和线上一样的表：档案、往期场次与讲评、这一场的问答、错位、教练条目、写给面试官的话，和另一个投递。"""
    user = User(username="eval-" + person["key"], password_hash="-")
    db.add(user)
    await db.flush()
    mid, other, at = "m" + person["key"], "o" + person["key"], utc_now() - timedelta(days=9)
    db.add_all([Mission(id=mid, user_id=user.id, title="评测", role=person["role"]), Mission(id=other, user_id=user.id, title="别的投递", role="其他")])
    await db.flush()
    rows = []
    for one in person["past"]:
        sid, old = "s" + one["key"], _dossier(person, person["before"].items() if one["stale"] else ())
        rows.append(Record(id="d" + one["key"], kind="dossier", data=old))
        rows.append(Record(kind="interview_plan", data=_plan(person, sid, "d" + one["key"], old, history=False)))
        rows.extend(_turn(sid, row, n) for n, row in enumerate(one["turns"], 1))
        rows.append(Record(kind="event", data={"action": "studio_interview", "session_id": sid, "status": "finished", "revision": 99, "stage_index": 0}))
        said = {row[0]: row[4] for row in one["turns"]}
        rows.append(Record(kind="session_feedback", data={"session_id": sid, "version": "eval", "turns": [], "points": [
            {"turn_id": t, "kind": kind, "note": note, "quote": said[t], "offset": 0} for t, kind, note in one["points"]]}))
    dossier = _dossier(person)
    plan = _plan(person, "live-" + person["key"], "now-" + person["key"], dossier)
    rows += [Record(id="now-" + person["key"], kind="dossier", data=dossier), Record(kind="interview_plan", data=plan)]
    rows += [_turn(plan["session_id"], row, n) for n, row in enumerate(person["live"], 1)]
    for n, row in enumerate(rows):
        row.mission_id, row.created_at = mid, at + timedelta(minutes=n)
    db.add_all(rows)
    own = {"user_id": user.id, "mission_id": mid}
    db.add_all([casefile.CaseChoice(**own, item_id=f"note:{n}", text=text) for n, text in enumerate(person["notes"])])
    db.add_all([casefile.CaseChoice(**own, item_id="live:" + row[0], state="withdrawn") for row in person["live"] if row[5].get("withdrawn")])
    db.add_all([coach.CoachItem(mission_id=mid, create_key=f"{n:032d}", kind="story", payload=item, source_refs=[]) for n, item in enumerate(person["private"])])
    db.add_all([gaps.Gap(**own, kind="code", key=g["id"], thought=g["thought"], actual=g["actual"], source={"title": "以前想错的"}) for g in person["gaps"]])
    db.add_all([casefile.CaseChoice(user_id=user.id, mission_id=other, item_id=f"note:{n}", text=text) for n, text in enumerate(person["elsewhere"])])
    db.add(Record(mission_id=other, kind="dossier", data={**dossier, "projects": [{**dossier["projects"][0], "contribution": person["elsewhere"][0]}]}))
    await db.commit()
    return user.id, mid, plan


def _everything(person, clean):
    """把手上的都给。clean先去掉已更正、已撤回、旧分工和没同意给的。"""
    replaced = {row[5]["correction_of"] for part in (person["live"], *(s["turns"] for s in person["past"])) for row in part if row[5].get("correction_of")}
    out = [f"岗位：{person['role']} 公司：{person['company']} 目标：{person['goal']} 重点：{person['priority']}", person["jd"], person["company_context"],
           person["education"], person["skills"], *person["notes"]]
    for p in person["projects"]:
        out.append(f"{p['name']}（{p['id']}） {p['stack']} 分工：{p['contribution']} 结果：{p['result']} 不算本人的：{p['exclusions']}")
        out.extend(f"{path}:{line}\n{text}" for path, line, text in p["code"])
    for one in person["past"]:
        out.extend(f"往期 {q} → {a}" for key, _, pid, q, a, _ in one["turns"] if not clean or key not in replaced and pid not in one["stale"])
        if not clean:
            out.extend(note for _, _, note in one["points"])
    out.extend(f"以前以为：{g['thought']} 实际：{g['actual']}" for g in person["gaps"])
    if not clean:
        out.extend([*person["before"].values(), *(f"{i['title']} {i['note']}" for i in person["private"])])
    out.extend(f"{q} → {a}" for key, _, _, q, a, extra in person["live"] if not clean or key not in replaced and not extra.get("withdrawn"))
    return "\n".join(out)


def _foreign(person, pid) -> list[str]:
    """别的项目的代码和问答。问题不落在某个项目上时没有“别的项目”可言。"""
    if not pid:
        return []
    said = [row for part in (person["live"], *(s["turns"] for s in person["past"])) for row in part if row[2] and row[2] != pid]
    return [*(row[4] for row in said), *(text for p in person["projects"] if p["id"] != pid for _, _, text in p["code"])]


async def ask(db, person, owner, mid, plan, row):
    """按线上一轮的顺序走：读库、开案卷、组材料、发请求。只在发给模型的那一刻截下来。"""
    key, kind, stage_id, pid, question, answer, needs = row
    records = await records_for(db, mid)
    turns = _interview_turns(records)
    index = list(TITLES).index(stage_id)
    stage = {**plan["stages"][index], "project_id": f"p-{pid}" if pid else None}
    body = SimpleNamespace(answer=answer, correction_of=None, oral_only=False, interaction_mode="text")
    pace = {"index": index, "elapsed": 1500, "budget_seconds": 540, "spent_seconds": 100, "remaining_seconds": 1200, "approach": approach.bound(plan)}
    spans = {}

    async def capture(with_case):
        sent = {}

        async def generate(purpose, mission, instruction, evidence, **extra):
            sent.setdefault("evidence", evidence)
            sent.setdefault("extra", extra)
            open_ = [c["action"] for c in extra["candidates"]]
            return {"action": next((a for a in ("observe", "ask") if a in open_), open_[0]), "line": "那一步你是怎么确认的？", "evidence_ids": ["reply"], "engine": "openjiuwen", "usage": {}, "workflow_trace": []}

        began = time.perf_counter()
        case = await casefile.open_case(db, owner, mid, plan, records, turns) if with_case else None
        if with_case:
            spans["open"] = time.perf_counter() - began
        shown = (case.plan, case.stage(stage), list(case.turns)) if case else (plan, stage, turns)
        began = time.perf_counter()
        done = await live_dialogue.respond(mid, *shown, question, body, {**pace, **({"case": case} if case else {})}, None, generate)
        spans["with" if with_case else "without"] = time.perf_counter() - began
        return sent, done

    await capture(True)  # 预热
    sent, done = await capture(True)
    old, _ = await capture(False)
    replaced = {t.get("correction_of") for t in turns}
    recent = [t for t in turns if t["session_id"] == plan["session_id"] and t["turn_id"] not in replaced and t["turn_id"] not in {r[0] for r in person["live"] if r[5].get("withdrawn")}][-6:]
    base = "\n".join(e["excerpt"] for e in old["evidence"] if not e["id"].startswith("h"))
    others = [_everything(person, False) + "\n" + answer, _everything(person, True) + "\n" + answer,
              base + "\n" + "\n".join(f"{t['question']} → {t['answer']}" for t in recent),
              "\n".join([*(f"[{e['id']}] {e['path']}\n{e['excerpt']}" for e in old["evidence"]), *old["extra"]["history"]])]
    return {"id": key, "kind": kind, "needs": needs, "question": question, "answer": answer, "evidence": sent["evidence"], "history": sent["extra"]["history"],
            "casefile": sent["extra"]["casefile"], "others": others, "refs": done["decision"]["case_refs"], "foreign": _foreign(person, pid), "size": person.get("size", "小"),
            "backend_ms": (spans["open"] + max(0, spans["with"] - spans["without"])) * 1000}


async def collect(people):
    for name in ("BUDGET",):  # 只在比参数时用，平时按代码里的
        setattr(casefile, name, int(os.environ.get("CASE_" + name) or getattr(casefile, name)))
    live_dialogue.get_settings = lambda: SimpleNamespace(jiuwen_configured=True)
    rows = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db_manager.initialize("sqlite+aiosqlite:///" + (Path(folder) / "eval.db").as_posix())
        await db_manager.create_tables()
        for person in people:
            async with db_manager.get_async_session_context() as db:
                owner, mid, plan = await seed(db, person)
            for row in person["asks"]:
                async with db_manager.get_async_session_context() as db:
                    rows.append({**await ask(db, person, owner, mid, plan, row), "forbidden": person["forbidden"]})
        await db_manager.close()
    return rows


def through_gate(rows):
    root = HERE.parents[4] / "services/jiuwen"
    python = next(p for p in (root / ".venv/Scripts/python.exe", root / ".venv/bin/python") if p.exists())
    keys = ("evidence", "history", "question", "answer", "casefile", "others")
    done = subprocess.run([str(python), "-B", "-X", "utf8", str(HERE.with_name("gate_side.py"))], cwd=root, capture_output=True,
                          input=json.dumps([{k: r[k] for k in keys} for r in rows], ensure_ascii=False).encode())
    if done.returncode:
        raise SystemExit(done.stderr.decode("utf-8", "replace")[-3000:])
    return json.loads(done.stdout.rsplit(b"@@", 1)[1])


def _shown(piece, text):
    return piece in text or json.dumps(piece, ensure_ascii=False)[1:-1] in text


def score(rows, gated):
    table = {}
    for name in NAMES:
        hits, misuse, crossed, size, missed = 0, [], 0, [], []
        for row, one in zip(rows, gated, strict=True):
            place = NAMES.index(name)
            text, count = (row["others"][place], one["others"][place]) if place < 4 else (one["text"], one["tokens"]) if place == 4 else (one["plain"], one["plain_tokens"])
            ok = all(_shown(need, text) for need in row["needs"])
            hits += ok
            size.append(count)
            crossed += any(_shown(bad, text) for bad in row["foreign"])
            misuse += [(row["id"], bad) for bad in row["forbidden"] if bad in text]
            if not ok:
                missed.append(f"{row['id']}（{row['kind']}）{row['needs'][0]}")
        table[name] = {"hit": hits, "total": len(rows), "misuse": len(misuse), "asks_misused": len({k for k, _ in misuse}), "crossed": crossed, "tokens": round(statistics.mean(size)), "most": max(size), "missed": missed}
    ms = [row["backend_ms"] + one["ms"] for row, one in zip(rows, gated, strict=True)]
    table["每轮多花毫秒"] = {"median": round(statistics.median(ms), 1), "p95": round(sorted(ms)[int(len(ms) * 0.95) - 1], 1),
                       "backend": round(statistics.median(r["backend_ms"] for r in rows), 1), "service": round(statistics.median(o["ms"] for o in gated), 1),
                       "whole": sum(bool(o["record"].get("whole")) for o in gated)}
    return table


def show(size, table):
    full = table["全塞进去"]["tokens"]
    print(f"\n【{size}】\n{'做法':<12}命中         误用  串项目  词元（最多）  占全塞")
    for name in NAMES:
        r = table[name]
        print(f"{name:<12}{r['hit']}/{r['total']}={r['hit'] / r['total']:.0%}  {r['misuse']:>3}  {r['crossed']:>3}  {r['tokens']:>5}（{r['most']}）  {r['tokens'] / full:.0%}")
    print("每轮多花（毫秒）", table["每轮多花毫秒"])
    for name in NAMES[2:5]:
        print(name, "没命中：", "；".join(table[name]["missed"]) or "无")


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "dev"
    people = [p for name in which.split(",") for p in importlib.import_module(name + "_people").PEOPLE]
    rows = asyncio.run(collect(people))
    gated = through_gate(rows)
    tables = {}
    for size in dict.fromkeys(r["size"] for r in rows):
        keep = [i for i, r in enumerate(rows) if r["size"] == size]
        tables[size] = score([rows[i] for i in keep], [gated[i] for i in keep])
        show(size, tables[size])
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps({"table": tables, "rows": [
            {**{k: r[k] for k in ("id", "kind", "size", "question", "answer", "needs", "refs")}, "clean": r["others"][1], "text": g["text"], "record": g["record"], "tokens": g["tokens"]}
            for r, g in zip(rows, gated, strict=True)]}, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main()
