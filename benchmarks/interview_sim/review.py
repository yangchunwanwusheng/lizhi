"""用仓库里现在的复盘代码，把51道题重新走一遍，和事先写好的标准判断对。模型当时的输出是录好的，原样放回来，不调模型。

    uv --directory backend run --locked python ../benchmarks/interview_sim/review.py
"""

import asyncio
import json
import os
import re
import sys

from common import HERE, RECORDS, load

os.environ.setdefault("PYTHON_DOTENV_DISABLED", "1")
sys.path.insert(0, str(HERE.parents[1] / "backend"))

from fastapi import HTTPException  # noqa: E402
from proofpilot.domain.interview_timeline import answer_positions  # noqa: E402
from proofpilot.domain.reporting import gap_check, questions  # noqa: E402
from proofpilot.domain.reporting import interview_notes as notes  # noqa: E402

ONE, SECOND, AFTER = "这次只有", "上一稿", re.compile(r"\nc\d+是他答完这道题紧接着说的。$")


class Tape:
    """录下来的模型输出。按“问的是哪一道、是初评还是重核”找回当时那一份，没录到的按请求失败处理。"""

    def __init__(self, calls):
        self.calls, self.missing = calls, 0

    def same(self, call, claim, rows):
        value = call["value"]
        if value.get("check") is not None:
            return AFTER.sub("", call["claim"]) == AFTER.sub("", claim)
        if not value["turns"] or not call["claim"].startswith(ONE) or not claim.startswith(ONE) or (SECOND in call["claim"]) != (SECOND in claim):
            return False
        first = value["turns"][0]
        return first["quote"] in rows.get(str(first["at"]).split("s")[0].split("p")[0], {}).get("a", "")

    async def __call__(self, purpose, mission, claim, evidence, **_):
        rows = {r["ref"]: r for b in evidence if b["source_type"] == "self_declared" for r in json.loads(b["excerpt"])}
        call = next((c for c in self.calls if self.same(c, claim, rows)), None)
        if call is None:
            self.missing += 1
            raise HTTPException(502, "没录到这一次")
        ids = [b["id"] for b in evidence]
        value = json.loads(json.dumps({**{k: v for k, v in call["value"].items() if v is not None}, "evidence_ids": ids, "retrieval_used_ids": ids}))
        check = value.get("check")
        if check and "need" not in check:  # 录音早于这两个字段：need借lacks，by借它指的那一段，规则往哪边走只是近似
            check.update(need=check.pop("lacks"), by=check["quote"] if check["verdict"] != "stands" else "")
        return value


async def replay(session, keys, tape):
    """走产品里的同一串函数：并题、逐题讲评、重核缺口、去掉过期的。"""
    plan, turns = session["plan"], session["turns"]
    shown = notes.review_turns(turns)
    places = answer_positions(shown)
    rows = [{**t, "display_position": places[t["turn_id"]]} for t in notes.select_answers(shown, plan["session_id"])]
    before = dict(zip([r["turn_id"] for r in rows[1:]], rows, strict=False))
    hint, told = notes.review_hint(plan), notes._told(plan, rows)
    groups = questions.by_question(rows)
    chosen = [g for g in groups if keys & {r["turn_id"] for r in g}]
    marks, points, failures = [], [], []
    for group in chosen:
        try:
            part = await notes._feedback_one("m", plan, group, rows, notes._with_previous(hint, before.get(group[0]["turn_id"])), tape, None, told)
        except HTTPException as error:
            failures.append({"turns": [r["turn_id"] for r in group], "reason": str(error.detail)})
            continue
        marks += part["turns"]
        points += part["points"]
        failures += part["failures"]
    points, missed, _ = await gap_check.recheck("m", plan, marks, points, groups, rows, hint, tape)
    failures += [{"turns": [t], "reason": why, "check": True} for t, why in missed]
    value = {"session_id": plan["session_id"], "version": notes.FEEDBACK_VERSION, "turns": marks, "points": points, "failures": failures}
    return value, notes.current_feedback(value, shown)


def compare(who, gold, value, shown):
    """grade和标准（或标准里也可接受的）一致算对；没给评级的算“不计入”。最该补看页面上真正列出来的。"""
    grade = {i: t for t in value["turns"] for i in t.get("turn_ids") or [t["turn_id"]]}
    failed = {i for f in value["failures"] if not f.get("check") for i in f["turns"]}
    rows = []
    for g in (g for g in gold.values() if g["session"] == who and g["turn_id"] not in failed):
        mark = grade[g["turn_id"]]["grade"] if g["turn_id"] in grade else "void"
        rows.append({"session": who, "turn_id": g["turn_id"], "standard": g["best"], "got": mark, "ok": mark == g["best"] or mark in g["also"],
                     "note": (grade.get(g["turn_id"]) or {}).get("note", "")})
    listed = []
    for p in (p for p in shown["points"] if p["kind"] == "gap"):
        g = next((gold[i] for i in p.get("turn_ids") or [p["turn_id"]] if i in gold), None)
        listed.append({"session": who, "turn_id": p["turn_id"], "standard": g["gap"] if g else None, "note": p["note"]})
    return rows, listed


async def run(folder=RECORDS / "review"):
    gold = {g["turn_id"]: g for g in load(folder / "standard.json")}
    sessions, tape = load(folder / "sessions.json"), Tape(load(folder / "outputs.json"))
    rows, listed = [], []
    for who, session in sessions.items():
        found = compare(who, gold, *await replay(session, {g["turn_id"] for g in gold.values() if g["session"] == who}, tape))
        rows += found[0]
        listed += found[1]
    return {"total": len(gold), "rows": rows, "listed": listed, "missing": tape.missing}


def main():
    r = asyncio.run(run())
    clear = [x for x in r["rows"] if x["standard"] == "clear"]
    print(f"共{r['total']}道，评到{len(r['rows'])}道，和标准一致{sum(x['ok'] for x in r['rows'])}道")
    print(f"标准是讲清了的{len(clear)}道，被说成没答到或没答出{sum(x['got'] in ('missing', 'unsure') for x in clear)}道")
    print(f"“最该补”列出{len(r['listed'])}处，其中标准认为不成立{sum(x['standard'] == 'no' for x in r['listed'])}处、"
          f"成立{sum(x['standard'] == 'stands' for x in r['listed'])}处、两可{sum(x['standard'] == 'either' for x in r['listed'])}处")
    if r["missing"]:
        print(f"有{r['missing']}次请求没有录音，按失败处理")
    print("\n不一致的：")
    for x in r["rows"]:
        if not x["ok"]:
            print(f"  {x['session']} {x['turn_id'][:6]} 标准{x['standard']}，给的是{x['got']}：{x['note']}")


if __name__ == "__main__":
    main()
