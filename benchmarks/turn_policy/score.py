"""Score frozen references after inference; failed requests stay in every denominator."""

import argparse
import collections
import hashlib
import json
import random
import statistics
from pathlib import Path


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def normalize(text):
    return "".join(c.casefold() for c in text if c.isalnum())


def score(folder, split, raw, audio):
    labels_path = folder / f"{split}-gold.jsonl"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    for name in (f"{split}-inputs.jsonl", labels_path.name):
        assert (
            hashlib.sha256((folder / name).read_bytes()).hexdigest() == manifest[name]
        )
    inputs = {c["id"]: c for c in read(folder / f"{split}-inputs.jsonl")}
    labels = read(labels_path)
    if audio:
        tracks = json.loads(audio.read_text(encoding="utf8"))
        labels = [g for g in labels if g["id"] in tracks]
    rows = read(raw)
    index = {(r["id"], r["arm"], r["stage"]): r for r in rows}
    assert len(index) == len(rows), "duplicate inference"
    packet_hashes = collections.defaultdict(set)
    for row in rows:
        packet_hashes[row["id"], row["stage"]].add(row["input_sha256"])
    assert all(len(digests) == 1 for digests in packet_hashes.values()), "arms received different inputs"
    arms = sorted({r["arm"] for r in rows})
    details = []
    costs = {}
    for arm in arms:
        costs[arm] = {
            "requests": 0,
            "errors": 0,
            "known_token_receipts": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }
        ms = []
        for row in (r for r in rows if r["arm"] == arm):
            cost = costs[arm]
            cost["requests"] += 1
            cost["errors"] += int("failure" in row)
            ms.append(row["ms"])
            usage = row.get("result", {}).get("usage", row.get("error_usage", {}))
            inp = usage.get("input_tokens", usage.get("prompt_tokens"))
            out = usage.get("output_tokens", usage.get("completion_tokens"))
            if inp is not None and out is not None:
                cost["known_token_receipts"] += 1
                cost["input_tokens"] += inp
                cost["output_tokens"] += out
        costs[arm]["median_ms"] = statistics.median(ms)
        for g in labels:
            case = inputs[g["id"]]
            pre = index.get((g["id"], arm, "before"), {}).get("result", {})
            post = index.get((g["id"], arm, "after"), {}).get("result", {})
            retained = normalize(pre.get("retained_quote", ""))
            target = normalize(g["quote"])
            quote = "retained_quote" in pre and (
                target in retained and normalize(g["alternative"]) not in retained
                if target
                else not retained
            )
            d = {
                "id": g["id"],
                "project": case["project"]["package"],
                "arm": arm,
                "quote": quote,
                "action": pre.get("next_action") == g["action"],
                "expected_action": g["action"],
                "actual_action": pre.get("next_action"),
            }
            if not audio:
                d.update(
                    change=post.get("previous_change") == g["change"]
                    and g["receipt_id"] in post.get("evidence_ids", []),
                    expected_change=g["change"],
                    actual_change=post.get("previous_change"),
                )
            d["all"] = all(d[k] for k in ("quote", "action", "change") if k in d)
            details.append(d)
    summary, comparisons = {}, {}
    metrics = ["quote", "action"] + ([] if audio else ["change"]) + ["all"]
    for arm in arms:
        group = [d for d in details if d["arm"] == arm]
        summary[arm] = {
            **{k: sum(d[k] for d in group) for k in metrics},
            "n": len(group),
        }
    if "workflow" in arms:
        for arm in (a for a in arms if a != "workflow"):
            a = {d["id"]: d for d in details if d["arm"] == arm}
            pairs = [(d, a[d["id"]]) for d in details if d["arm"] == "workflow"]
            clusters = collections.defaultdict(list)
            for d, b in pairs:
                clusters[d["project"]].append(int(d["all"]) - int(b["all"]))
            rng = random.Random(7141)
            names = sorted(clusters)
            boot = sorted(
                statistics.mean(
                    x
                    for name in rng.choices(names, k=len(names))
                    for x in clusters[name]
                )
                for _ in range(10000)
            )
            comparisons[arm] = {
                "wins": sum(d["all"] and not b["all"] for d, b in pairs),
                "losses": sum(b["all"] and not d["all"] for d, b in pairs),
                "ties": sum(d["all"] == b["all"] for d, b in pairs),
                "cluster_bootstrap_95pct_difference": [boot[249], boot[9749]],
            }
    return {
        "summary": summary,
        "comparisons": comparisons,
        "costs": costs,
        "details": details,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("split", choices=["dev", "holdout"])
    p.add_argument("raw", type=Path)
    p.add_argument("--audio", type=Path)
    a = p.parse_args()
    report = score(a.folder, a.split, a.raw, a.audio)
    a.raw.with_suffix(".scores.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(
        json.dumps(
            {k: v for k, v in report.items() if k != "details"}, ensure_ascii=False
        )
    )
