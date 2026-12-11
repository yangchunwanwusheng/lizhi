"""Score all frozen decisions, including missing/invalid outputs. Emit per-case records."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def rows(path):
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()
    ]


def normal(text):
    return re.sub(r"[\s，。！？、：；,.!?：:'\"‘’“”]", "", text.lower())


def matches(text, condition):
    return bool(condition) and any(
        all(normal(v) in normal(text) for v in group.split("&"))
        for group in condition.split("|")
    )


# Post-hoc audit: did the question name the questionable sound or offer the intended term?
# Score separately from restoration and never feed these fragments to inference.
CONFUSIONS = {
    "A1012_S0009_0_G0019-23-term": ("无人机", "问题"),
    "A1012_S0009_0_G0020-22-term": ("自动听取", "自动停车", "自动泊车"),
    "A1012_S0009_0_G0020-65-term": (
        "地勤人员",
        "送餐机器人",
        "那个机器",
        "机器那个托盘",
    ),
    "A1102_S0004_0_G0024-26-term": ("影响", "音箱", "音响"),
    "A1102_S0005_0_G0024-27-term": ("即使", "机器人"),
    "A1102_S0009_0_G0024-30-term": ("孩子肺", "python"),
}


def responses(folder, stem, expected):
    records = {}
    for version in ("baselines", "b28", "new", "b29"):
        f = folder / f"{stem}-{version}.jsonl"
        if not f.exists():
            continue
        raw = rows(f)
        assert len(raw) == len({(r["id"], r["stage"], r["arm"]) for r in raw})
        retry = f.with_stem(f.stem + "-retry")
        for r in raw + (rows(retry) if retry.exists() else []):
            key = (r["id"], r["stage"], version + "." + r["arm"])
            if key in records:
                assert (
                    records[key]["input_sha"] == r["input_sha"]
                    and "failure" in records[key]
                )
            records[key] = r
    for stage, ids in expected.items():
        arms = {a for _, s, a in records if s == stage}
        hashes = {}
        for uid in ids:
            for a in arms:
                r = records[uid, stage, a]
                if uid in hashes:
                    assert hashes[uid] == r["input_sha"]
                hashes[uid] = r["input_sha"]
    return records


def score(root):
    out = []
    for dataset, folder in [("first", root), ("reserve", root / "reserve")]:
        gold = {r["id"]: r for r in rows(folder / "code-labels.jsonl")}
        for (uid, stage, arm), row in responses(
            folder, "code", {"before": gold, "after": gold}
        ).items():
            r = row.get("result", {})
            g = gold[uid]
            metric = g["action"] if stage == "before" else g["change"]
            pred = r.get(
                "next_action" if stage == "before" else "previous_change", "failure"
            )
            cited = stage == "before" or g["receipt"] in r.get("evidence_ids", [])
            out.append(
                {
                    "dataset": dataset,
                    "id": uid,
                    "arm": arm,
                    "metric": metric,
                    "ok": pred == metric and cited,
                    "pred": pred,
                    "cited": cited,
                }
            )
        clips = {
            c["id"]: c
            for c in json.loads((folder / "clips.json").read_text(encoding="utf8"))
            if c["split"] == "holdout" and c["kind"] != "overlap"
        }
        for acoustic in ("vosk", "sense", "deployed"):
            asr = {
                r["id"]: r["text"]
                for r in rows(
                    folder / ("asr.jsonl" if acoustic == "vosk" else "sense-asr.jsonl")
                )
            }
            if acoustic == "deployed":
                asr = {
                    r["id"]: r["stages"]["before"]["answer"]
                    for r in rows(root / "all-deployed-packets.jsonl")
                }
            runs = responses(
                folder if acoustic == "vosk" else root,
                "voice" if acoustic == "vosk" else "all-" + acoustic,
                {"before": clips},
            )
            for (uid, stage, arm), row in runs.items():
                if uid not in clips:
                    continue
                c = clips[uid]
                r = row.get("result", {})
                quote = r.get("retained_quote", "")
                q = r.get("next_step", "")
                out.append(
                    {
                        "dataset": dataset,
                        "id": uid,
                        "arm": arm,
                        "acoustic": acoustic,
                        "metric": c["kind"],
                        "heard": matches(asr[uid], c["correct"]),
                        "quote": quote,
                        "question": q,
                        "ok": matches(quote, c["correct"])
                        and not matches(quote, c["obsolete"]),
                        "queried_confusion": any(
                            t in normal(q) for t in CONFUSIONS.get(uid, ())
                        )
                        and any(t in q for t in ("请", "是否", "哪", "？")),
                        "term_in_next": matches(q, c["correct"]),
                        "action": r.get("next_action"),
                    }
                )
    (root / "decision-scores.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf8"
    )
    agg = {}
    for r in out:
        key = " / ".join(
            [r["dataset"], r.get("acoustic", "code"), r["arm"], r["metric"]]
        )
        stat = agg.setdefault(key, Counter())
        stat["n"] += 1
        stat["ok"] += int(r["ok"])
        if "heard" in r:
            stat["heard"] += int(r["heard"])
            stat["next"] += int(r["term_in_next"])
        if "pred" in r:
            stat["pred_" + r["pred"]] += 1
    (root / "scores.json").write_text(
        json.dumps(agg, ensure_ascii=False, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    score(p.parse_args().root)
