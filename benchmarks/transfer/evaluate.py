"""Evaluate a locked manifest, with paired uncertainty by account and target problem."""

import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    with path.open(encoding="utf8") as handle:
        return list(csv.DictReader(handle))


def interval(delta, clusters):
    _, ids = np.unique(clusters, return_inverse=True)
    n = int(ids.max()) + 1
    sums = np.bincount(ids, weights=delta)
    sizes = np.bincount(ids)
    rng = np.random.default_rng(1212)
    boot = []
    for _ in range(100):
        drawn = rng.integers(0, n, size=(100, n))
        boot.extend(sums[drawn].sum(1) / sizes[drawn].sum(1))
    return np.quantile(boot, [0.025, 0.975]).tolist()


def summarize(p, y, tasks, uids, primary, control):
    good = np.isfinite(y)
    n = int(good.sum())
    if n == 0:
        return {"scored": 0}
    stats = {}
    for name, v in p.items():
        loss = (v[good] - y[good]) ** 2
        missing = v[~good]
        bins = np.minimum(9, (v[good] * 10).astype(int))
        reliability = []
        for i in np.unique(bins):
            mask = bins == i
            reliability.append(
                [
                    int(i),
                    int(mask.sum()),
                    float(v[good][mask].mean()),
                    float(y[good][mask].mean()),
                ]
            )
        stats[name] = {
            "brier": float(loss.mean()),
            "mean": float(v[good].mean()),
            "bins": reliability,
            "lo": float(
                (
                    loss.sum()
                    + np.minimum(missing, 1 - missing).dot(
                        np.minimum(missing, 1 - missing)
                    )
                )
                / len(y)
            ),
            "hi": float(
                (
                    loss.sum()
                    + np.maximum(missing, 1 - missing).dot(
                        np.maximum(missing, 1 - missing)
                    )
                )
                / len(y)
            ),
        }
    delta = (p[primary][good] - y[good]) ** 2 - (p[control][good] - y[good]) ** 2
    return {
        "total": len(y),
        "scored": n,
        "accepted": int(y[good].sum()),
        "problems": len(set(tasks[good])),
        "difference": float(delta.mean()),
        "user_ci": interval(delta, uids[good]),
        "problem_ci": interval(delta, tasks[good]),
        "arms": stats,
    }


def evaluate(root):
    plan = json.loads((root / "lock.json").read_text("utf8"))
    assert (
        digest(root / "lock.json") == (root / "lock.sha256").read_text("utf8").strip()
    )
    files = list(Path(__file__).parent.glob("*.py"))
    if plan["primary"] == "value":
        files.extend((Path(__file__).parent / "marginal").glob("*.py"))
    assert plan["code"] == {p.name: digest(p) for p in files}
    pred = root / "predictions"
    assert (
        digest(pred / "manifest.json")
        == (root / "sealed.sha256").read_text("utf8").strip()
    )
    for name, sha in json.loads((pred / "manifest.json").read_text("utf8")).items():
        assert digest(pred / name) == sha
    uids = None
    p = {}
    for arm in plan["arms"]:
        records = load(pred / f"{arm}.csv")
        ids = np.array([r["uid"] for r in records])
        if uids is None:
            uids = ids
            cut = np.array([int(r["cutoff"]) for r in records])
        assert len(set(ids)) == len(uids) and (uids == ids).all()
        assert all(
            len(set(r["indices"].split("|")) - {""}) == int(r["count"]) for r in records
        )
        p[arm] = np.array([float(r["probability"]) for r in records])
    # Read outcomes only after verifying ALL frozen predictions.
    train_uids = set()
    known = set()
    for suffix in ("pool", "target"):
        table = load(root / f"train-{suffix}.csv")
        known.update(r["p_id"] for r in table)
        train_uids.update(r["uid"] for r in table)
    assert not set(uids) & train_uids
    assert not set(uids) & {r["uid"] for r in load(root / "dev-pool.csv")}
    result = {}
    for suffix in ("target", "week"):
        labels = {r["uid"]: r for r in load(root / f"test-{suffix}.csv")}
        vals = np.array(
            [
                float(labels[u]["y"]) if u in labels and labels[u]["y"] else np.nan
                for u in uids
            ]
        )
        tasks = np.array([labels[u]["p_id"] if u in labels else "" for u in uids])
        assert all(
            int(labels[u]["t"]) > t
            for u, t in zip(uids, cut, strict=True)
            if u in labels
        )
        if suffix == "week":
            assert all(
                7 * 86400 <= int(labels[u]["t"]) - t < 14 * 86400
                for u, t in zip(uids, cut, strict=True)
                if u in labels
            )
        result[suffix] = summarize(
            p, vals, tasks, uids, plan["primary"], plan["control"]
        )
        if suffix == "target":
            mask = np.array([s not in known for s in tasks])
            result["new_problem"] = summarize(
                {k: x[mask] for k, x in p.items()},
                vals[mask],
                tasks[mask],
                uids[mask],
                plan["primary"],
                plan["control"],
            )
            result["same_budget"] = summarize(
                p, vals, tasks, uids, plan["primary"], "hard-3"
            )
            if plan["primary"] == "value":
                for control in ("integrated-3", "integrated-4", "random_cost"):
                    result[control] = summarize(
                        p, vals, tasks, uids, plan["primary"], control
                    )
            result["adaptive_four"] = summarize(
                p, vals, tasks, uids, "adaptive-4", plan["control"]
            )
            with (root / "paired.csv").open("x", encoding="utf8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["uid", "problem", "y", "primary", "control", "delta_loss"])
                for u, t, y, a, b in zip(
                    uids,
                    tasks,
                    vals,
                    p[plan["primary"]],
                    p[plan["control"]],
                    strict=True,
                ):
                    w.writerow([u, t, y, a, b, (a - y) ** 2 - (b - y) ** 2])
    with (root / "outcomes.json").open("x", encoding="utf8") as handle:
        json.dump(result, handle, indent=2)
    for k, record in result.items():
        print(k, {a: value for a, value in record.items() if a != "arms"})
    for name in p:
        print(
            name,
            *(round(result[k]["arms"][name]["brier"], 6) for k in ("target", "week")),
        )


if __name__ == "__main__":
    evaluate(Path(sys.argv[1]))
