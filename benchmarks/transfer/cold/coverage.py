"""When item difficulty evidence is absent, compare withholding all responses with a fixed policy."""

import csv
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate import evaluate, load, summarize
from policy import Pool, acquire, fit_items, scores
from run import digest, load_y


def predict(root, dev):
    files = Path(__file__).parents[1].glob("*.py")
    code = {p.name: digest(p) for p in files}
    full = Pool.load(root, "train")
    y = load_y(root, "train", full)
    ref = np.array([int(uid, 16) % 3 == 0 for uid in full.uids])
    items = fit_items(full.subset(ref))
    train = full.subset(~ref)
    target = Pool.load(root, "dev" if dev else "test")
    available = np.array([any(key in items for key in tasks) for tasks in target.tasks])
    fixed = ("recent", "hard", "spread", "random", "fixed_info")
    if dev:
        truth = load_y(root, "dev", target)
    else:
        assert (
            digest(root / "lock.json")
            == (root / "lock.sha256").read_text("utf8").strip()
        )
        plan = json.loads((root / "lock.json").read_text("utf8"))
        assert plan["code"] == code and plan["extra"] == digest(Path(__file__))
        assert all(digest(root / n) == sha for n, sha in plan["inputs"].items())
    folder = root / ("development" if dev else "predictions")
    folder.mkdir(exist_ok=False)
    summary = {}

    def arm(name, method, k, skip=False, prior=0.5):
        start = time.perf_counter()
        tx, *_ = acquire(train, items, method, k)
        use = available if skip else np.ones_like(available)
        selected = target.subset(use)
        probability = np.full(len(use), prior)
        cost = np.zeros(len(use), dtype=int)
        queries = np.full(target.labels.shape, -1, dtype=int)
        if use.any():
            x, indices, n, _ = acquire(selected, items, method, k)
            probability[use] = scores(tx, y[~ref], x)
            cost[use] = n
            queries[use] = indices
        elapsed = time.perf_counter() - start
        assert np.isfinite(probability).all() and cost.max() <= 4 and elapsed < 60
        summary[name] = {
            "cost": float(cost.mean()),
            "counts": np.bincount(cost).tolist(),
            "duration": elapsed,
        }
        if dev:
            summary[name]["brier"] = float(np.nanmean((probability - truth) ** 2))
        with (folder / f"{name}.csv").open("x", encoding="utf8", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(
                ["uid", "cutoff", "probability", "count", "indices", "results"]
            )
            for i, uid in enumerate(target.uids):
                chosen = queries[i, : cost[i]]
                obs = target.labels[i, chosen]
                out.writerow(
                    [
                        uid,
                        target.dates[i, -1],
                        probability[i],
                        cost[i],
                        "|".join(map(str, chosen + 1)),
                        "|".join(str(int(a)) if np.isfinite(a) else "?" for a in obs),
                    ]
                )

    for method in fixed:
        arm(method + "-4", method, 4)
    control = (
        min(summary, key=lambda k: summary[k]["brier"]) if dev else plan["control"]
    )
    winner = control[:-2]
    arm("abstain", winner, 4, True)
    arm("abstain_rate", winner, 4, True, float(np.nanmean(y[~ref])))
    arm("adaptive-4", "adaptive", 4)
    arm("hard-3", "hard", 3)
    if winner != "hard":
        arm("fixed-3", winner, 3)
    arm("fixed-2", winner, 2)
    arm("no_results", "recent", 0)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2), "utf8")
    if dev:
        plan = {
            "primary": "abstain",
            "control": control,
            "arms": list(summary),
            "extra": digest(Path(__file__)),
            "code": code,
            "inputs": {
                p.name: digest(p)
                for p in root.glob("*.csv")
                if not p.name.startswith("test-") or p.name == "test-pool.csv"
            },
        }
        with (root / "lock.json").open("x") as f:
            json.dump(plan, f, indent=2)
        (root / "lock.sha256").write_text(digest(root / "lock.json"), "utf8")
    else:
        assert list(summary) == plan["arms"]
        with (folder / "manifest.json").open("x") as handle:
            json.dump(
                {
                    p.name: digest(p)
                    for p in folder.iterdir()
                    if p.name != "manifest.json"
                },
                handle,
                indent=2,
            )
        (root / "sealed.sha256").write_text(digest(folder / "manifest.json"), "utf8")
    print(plan["control"], int((~available).sum()), "no coverage", summary["abstain"])


def assess(root):
    plan = json.loads((root / "lock.json").read_text("utf8"))
    assert plan["extra"] == digest(Path(__file__))
    evaluate(root)
    sets = {name: load(root / "predictions" / (name + ".csv")) for name in plan["arms"]}
    mask = np.array([r["count"] == "0" for r in sets["abstain"]])
    pairs = load(root / "paired.csv")
    users = np.array([r["uid"] for r in pairs])
    tasks = np.array([r["problem"] for r in pairs])
    y = np.array([float(r["y"]) for r in pairs])
    p = {
        name: np.array([float(r["probability"]) for r in rows])
        for name, rows in sets.items()
    }
    assert np.allclose(
        p["abstain"][~mask], p[plan["control"]][~mask], rtol=0, atol=1e-12
    )
    subset = summarize(
        {n: x[mask] for n, x in p.items()},
        y[mask],
        tasks[mask],
        users[mask],
        "abstain",
        plan["control"],
    )
    (root / "cold.json").write_text(json.dumps(subset, indent=2), "utf8")
    print("cold", {k: v for k, v in subset.items() if k != "arms"})


if __name__ == "__main__":
    assert sys.argv[1] in {"develop", "seal", "score"}
    if sys.argv[1] == "score":
        assess(Path(sys.argv[2]))
    else:
        predict(Path(sys.argv[2]), sys.argv[1] == "develop")
