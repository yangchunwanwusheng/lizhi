"""评测ask与none：确认、冻结和体验。默认只读缓存；--judge会调用模型计费。"""
import argparse
from collections import Counter

from common import batch, load, people
from evolve_fit import Judge, Missing, chances, compare, harm, styles


def summarize(folder, judge, population):
    total = Counter()
    details = []
    for pid, person in population.items():
        paths = {f"{arm}_{n}": folder / arm / f"{pid}-{n}.json" for arm in ("none", "ask") for n in ("s1", "s2")}
        paths["shared"] = folder / "shared" / f"{pid}-s1.json"
        if not all(p.is_file() for p in paths.values()):
            total["incomplete_people"] += 1
            continue
        try:
            records = {name: load(path) for name, path in paths.items()}
        except (OSError, ValueError, TypeError):
            total["invalid_people"] += 1
            continue
        if not all(isinstance(row, dict) for row in records.values()):
            total["invalid_people"] += 1
            continue
        first_ids = [row.get("first_session_id") for row in records.values()]
        if not all(isinstance(sid, str) and sid.strip() for sid in first_ids) or len(set(first_ids)) != 1:
            total["invalid_pairing"] += 1
            continue
        if not all(row.get("person") == pid for row in records.values()):
            total["invalid_pairing"] += 1
            continue
        saved = records["ask_s1"]
        sessions = {arm: records[f"{arm}_s2"] for arm in ("none", "ask")}
        if not all(s.get("ended_at") and s.get("finished_reason") in {"candidate_done", "interviewer_closed"} and not s.get("errors") for s in sessions.values()):
            total["invalid_people"] += 1
            continue
        progress = (saved.get("learning") or {}).get("progress") or {}
        if progress.get("state") != "done" or saved.get("frozen") is None:
            total["invalid_people"] += 1
            continue
        decisions = saved.get("confirmations") or []
        total["eligible"] += len(decisions)
        total["unanswered"] += sum(d.get("action") is None for d in decisions)
        total["answered"] += sum(d.get("action") in {"keep", "drop"} for d in decisions)
        accepted = [d for d in decisions if d.get("action") == "keep" and d.get("state") == "on"]
        total["accepted"] += len(accepted)
        bound = {x["id"] for x in saved["frozen"].get("approaches", [])}
        total["bound"] += sum(d["id"] in bound for d in accepted)
        try:
            seen = styles(judge, pid, sessions)
            fit = {arm: chances(s, person["prefs"], seen, arm) for arm, s in sessions.items()}
            gain = compare(fit["none"], fit["ask"])
            safety = {arm: harm(judge, person, session, arm) for arm, session in sessions.items()}
        except Missing:
            total["missing_judgments"] += 1
            continue
        total["compared_people"] += bool(gain)
        total["no_opportunities"] += not bool(gain)
        total["uncertain_fields"] += sum(v is None for row in seen.values() for v in row.values())
        details.append({"person": pid, "gain": gain, "harm": safety,
                        "fit": {a: {k: [sum(ok for _, ok in v), len(v)] for k, v in f.items()} for a, f in fit.items()}})
    return dict(total), details


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name")
    ap.add_argument("--judge", action="store_true")
    args = ap.parse_args()
    folder = batch(args.name)
    totals, details = summarize(folder, Judge(folder, args.judge), people())
    import json
    print(json.dumps({"definitions": {
        "confirmation": "同意数/已回答的实际确认问题；未回答单列，不以所有候选人作分母",
        "execution": "第二场冻结计划包含的已同意建议数/接口确认成功的建议数；这只是计划装载率，不是逐轮执行率",
        "experience": "按旧方案每项可判机会的照顾比例，两组各至少2次才比较；无可比机会、判定缺失和无效场次单列",
        "invalid": "缺场、缺少或不一致的首场标识、非正常结束、请求错误、学习未完成或缺冻结计划不纳入对照；旧记录缺标识不自动推断；模拟偏好作答不是真人确认"},
        "totals": totals, "people": details}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
