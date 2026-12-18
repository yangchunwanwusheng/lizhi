"""Develop on the earlier cohort or seal predictions without reading the later target table."""

import csv
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
from policy import Pool, acquire, fit_items, scores


def load_y(root, split, pool):
    with (root / f"{split}-target.csv").open(encoding="utf8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(pool.uids)
    assert all(
        r["uid"] == u and r["p_id"] not in tasks and int(r["t"]) > d
        for r, u, d, tasks in zip(
            rows, pool.uids, pool.dates[:, -1], pool.tasks, strict=True
        )
    )
    return np.array([float(r["y"]) if r["y"] else np.nan for r in rows])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(root, mode):
    split = "dev" if mode == "develop" else "test"
    dest = root / ("development" if mode == "develop" else "predictions")
    dest.mkdir(exist_ok=False)
    methods = {"metadata": ("recent", 0, 0.0), "all12": ("recent", 12, 0.0)}
    for arm in (
        "recent",
        "random",
        "spread",
        "hard",
        "fixed_info",
        "adaptive",
        "recent_info",
    ):
        for k in (2, 3, 4):
            methods[f"{arm}-{k}"] = (arm, k, 0.0)
    for arm in ("adaptive", "recent_info"):
        for t in (0.003, 0.004, 0.005, 0.006, 0.007, 0.008, 0.009, 0.010, 0.012):
            methods[f"{arm}-stop{t:.3f}"] = (arm, 4, t)
    for limit in (3, 4):
        for level in (0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95):
            methods[f"hard_stop-{limit}-{level:.2f}"] = ("hard_stop", limit, level)
    full = Pool.load(root, "train")
    y = load_y(root, "train", full)
    calib = np.array([int(u, 16) % 3 == 0 for u in full.uids])
    items = fit_items(full.subset(calib))
    train = full.subset(~calib)
    target = Pool.load(root, split)
    assert not set(full.uids) & set(target.uids)
    if mode == "develop":
        actual = load_y(root, "dev", target)
    else:
        plan = json.loads((root / "lock.json").read_text("utf8"))
        assert (
            digest(root / "lock.json")
            == (root / "lock.sha256").read_text("utf8").strip()
        )
        assert plan["code"] == {
            p.name: digest(p) for p in Path(__file__).parent.glob("*.py")
        }
        assert all(digest(root / name) == sha for name, sha in plan["inputs"].items())
        methods = {name: methods[name] for name in plan["arms"]}
    print(
        "reference,model,cohort",
        calib.sum(),
        len(train.uids),
        len(target.uids),
        flush=True,
    )
    summary = {}
    for name, args in methods.items():
        tx, *_ = acquire(train, items, *args)
        x, order, cost, elapsed = acquire(target, items, *args)
        start = time.perf_counter()
        p = scores(tx, y[~calib], x)
        fit_predict = time.perf_counter() - start
        if mode == "seal" and elapsed + fit_predict > plan["upper_seconds_per_policy"]:
            raise TimeoutError(name)
        assert len(p) == len(target.uids) and np.isfinite(p).all()
        assert cost.max() <= (12 if name == "all12" else 4)
        record = {
            "cost": float(cost.mean()),
            "counts": np.bincount(cost).tolist(),
            "search_s": elapsed,
            "fit_predict_s": fit_predict,
        }
        if mode == "develop":
            record.update(brier=float(np.nanmean((p - actual) ** 2)))
        with (dest / f"{name}.csv").open("x", encoding="utf8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["uid", "cutoff", "probability", "count", "indices", "results"]
            )
            for uid, d, prob, n, index, results in zip(
                target.uids,
                target.dates[:, -1],
                p,
                cost,
                order,
                target.labels,
                strict=True,
            ):
                observed = "|".join(
                    str(int(v)) if np.isfinite(v) else "?" for v in results[index[:n]]
                )
                writer.writerow(
                    [uid, d, prob, n, "|".join(map(str, index[:n] + 1)), observed]
                )
        summary[name] = record
        print(
            name, round(record["cost"], 4), round(record.get("brier", 0), 6), flush=True
        )
    (dest / "summary.json").write_text(json.dumps(summary, indent=2), "utf8")
    with (dest / "manifest.json").open("x", encoding="utf8") as f:
        json.dump(
            {p.name: digest(p) for p in dest.iterdir() if p.name != "manifest.json"},
            f,
            indent=2,
        )
    if mode == "develop":
        fixed = [
            n
            for n in summary
            if n.endswith("-4") and not n.startswith(("adaptive", "recent_info"))
        ]
        early = [n for n, d in summary.items() if "stop" in n and 2 < d["cost"] <= 3]
        primary = min(early, key=lambda k: summary[k]["brier"])
        control = min(fixed, key=lambda k: summary[k]["brier"])
        arms = list(
            dict.fromkeys(
                [
                    primary,
                    control,
                    "metadata",
                    "recent-3",
                    "recent-4",
                    "hard-2",
                    "hard-3",
                    "spread-4",
                    "random-4",
                    "fixed_info-4",
                    "adaptive-4",
                    "adaptive-3",
                    "recent_info-4",
                    "all12",
                    "hard_stop-4-0.65",
                    "hard_stop-3-0.80",
                    "adaptive-stop0.004",
                ]
            )
        )
        plan = {
            "primary": primary,
            "control": control,
            "arms": arms,
            "upper_seconds_per_policy": 60,
            "code": {p.name: digest(p) for p in Path(__file__).parent.glob("*.py")},
            "inputs": {
                p.name: digest(p)
                for p in root.glob("*.csv")
                if not p.name.startswith("test-") or p.name == "test-pool.csv"
            },
        }
        with (root / "lock.json").open("x") as out:
            json.dump(plan, out, indent=2)
        (root / "lock.sha256").write_text(digest(root / "lock.json"), "utf8")
    else:
        (root / "sealed.sha256").write_text(digest(dest / "manifest.json"), "utf8")


if __name__ == "__main__":
    assert sys.argv[1] in {"develop", "seal"}
    run(Path(sys.argv[2]), sys.argv[1])
