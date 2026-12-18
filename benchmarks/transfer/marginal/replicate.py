"""Second cohort. Marginalize over unobserved outcomes, then spend a fixed budget by predicted impact."""

import csv
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from policy import Interview, Pool, acquire, fit_items, scores
from run import digest, load_y


def stage(pool, items, observed, a=None, b=None):
    """Input columns after the cutoff or outside the selected prefix are never accessed."""
    state = Interview(pool, items)
    order = np.argsort(state.ease, axis=1, kind="stable")
    for i in range(4):
        if i >= observed and (i < 2 or (a if i == 2 else b) is None):
            break
        index = order[:, i]
        value = (
            pool.labels[state.users, index]
            if i < observed
            else np.full(len(index), a if i == 2 else b)
        )
        state.query(state.users, index, value)
    ranked = np.take_along_axis(state.ease, order[:, :4], axis=1)
    return np.column_stack([state.features(), ranked]), order


def possibilities(train, y, cohort, items):
    x2, ti = stage(train, items, 2)
    x3, _ = stage(train, items, 3)
    x4, _ = stage(train, items, 4)
    u = np.arange(len(ti))
    x, order = stage(cohort, items, 2)
    # Estimate response likelihoods strictly from training accounts.
    qa = scores(x2, train.labels[u, ti[:, 2]], x)
    ab_probs = []
    output = []
    for a in (0, 1):
        path, _ = stage(cohort, items, 2, a)
        qb = scores(x3, train.labels[u, ti[:, 3]], path)
        for b in (0, 1):
            branch, _ = stage(cohort, items, 2, a, b)
            ab_probs.append((qa if a else 1 - qa) * (qb if b else 1 - qb))
            output.append(scores(x4, y, branch))
    weight = np.column_stack(ab_probs)
    branches = np.column_stack(output)
    p2 = np.sum(weight * branches, axis=1)
    expected = np.sum(weight * (branches - p2[:, None]) ** 2, axis=1)
    return expected, order, weight, branches


def allocate(cohort, choose):
    credit = 0
    budget = np.full(len(choose), 2)
    for row in np.argsort(cohort.dates[:, -1], kind="stable"):
        if choose[row] and credit:
            budget[row] = 4
            credit -= 1
        else:
            credit += 1
    assert budget.mean() <= 3
    return budget


def marginalize(cohort, order, weights, branches, cost):
    weights = weights.copy()
    for step, branch in [(2, [0, 0, 1, 1]), (3, [0, 1, 0, 1])]:
        rows = np.flatnonzero(cost > step)
        value = cohort.labels[rows, order[rows, step]]
        keep = np.isnan(value[:, None]) | (value[:, None] == np.asarray(branch))
        weights[rows] *= keep
    return np.sum(weights * branches, axis=1) / weights.sum(axis=1)


def run(root, mode):
    files = [
        *Path(__file__).parent.glob("*.py"),
        *Path(__file__).parents[1].glob("*.py"),
    ]
    code = {p.name: digest(p) for p in files}
    dev = mode == "develop"
    if not dev:
        plan = json.loads((root / "lock.json").read_text("utf8"))
        assert plan["code"] == code
        assert all(digest(root / n) == sha for n, sha in plan["inputs"].items())
    pool = Pool.load(root, "train")
    train_y = load_y(root, "train", pool)
    select = np.array([int(uid, 16) % 3 == 0 for uid in pool.uids])
    items = fit_items(pool.subset(select))
    train, y = pool.subset(~select), train_y[~select]
    target = Pool.load(root, "dev" if dev else "test")
    dest = root / ("development" if dev else "predictions")
    dest.mkdir(exist_ok=False)
    if dev:
        labels = load_y(root, "dev", target)
    candidates = {}
    started = time.perf_counter()
    train_value, *_ = possibilities(train, y, train, items)
    threshold = float(np.median(train_value))
    value, order, w, branches = possibilities(train, y, target, items)
    common = time.perf_counter() - started
    for key, choice in [
        ("value", allocate(target, value >= threshold)),
        (
            "random_cost",
            allocate(target, np.random.default_rng(1212).random(len(value)) < 0.5),
        ),
        *((f"integrated-{n}", np.full(len(value), n)) for n in (2, 3, 4)),
    ]:
        start = time.perf_counter()
        candidates[key] = (
            marginalize(target, order, w, branches, choice),
            choice,
            order,
            common + time.perf_counter() - start,
        )
    fixed = []
    for method, n in [
        ("hard", 4),
        ("hard", 3),
        ("fixed_info", 4),
        ("spread", 4),
        ("random", 4),
        ("recent", 4),
        ("adaptive", 4),
        ("recent", 0),
    ]:
        name = f"{method}-{n}"
        start = time.perf_counter()
        train_x, *_ = acquire(train, items, method, n)
        x, idx, k, _ = acquire(target, items, method, n)
        p = scores(train_x, y, x)
        candidates[name] = (p, k, idx, time.perf_counter() - start)
        if method != "adaptive" and n == 4:
            fixed.append(name)
    summary = {}
    for name, (p, cost, q, t) in candidates.items():
        assert t < 60 and cost.max() <= 4 and np.isfinite(p).all()
        rec = {
            "cost": float(cost.mean()),
            "seconds": t,
            "counts": np.bincount(cost).tolist(),
        }
        if dev:
            rec["brier"] = float(np.nanmean((p - labels) ** 2))
        summary[name] = rec
        with (dest / f"{name}.csv").open("x", encoding="utf8", newline="") as h:
            writer = csv.writer(h)
            writer.writerow(
                ["uid", "cutoff", "probability", "count", "indices", "results"]
            )
            for i, uid in enumerate(target.uids):
                selected = q[i, : cost[i]]
                observed = target.labels[i, selected]
                writer.writerow(
                    [
                        uid,
                        target.dates[i, -1],
                        p[i],
                        cost[i],
                        "|".join(map(str, selected + 1)),
                        "|".join(
                            str(int(v)) if np.isfinite(v) else "?" for v in observed
                        ),
                    ]
                )
        print(name, rec)
    (dest / "summary.json").write_text(json.dumps(summary, indent=2), "utf8")
    if dev:
        control = min([*fixed, "integrated-4"], key=lambda k: summary[k]["brier"])
        plan = {
            "primary": "value",
            "control": control,
            "code": code,
            "threshold": threshold,
            "arms": list(candidates),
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
        assert threshold == plan["threshold"] and list(candidates) == plan["arms"]
        assert (
            digest(root / "lock.json")
            == (root / "lock.sha256").read_text("utf8").strip()
        )
        with (dest / "manifest.json").open("x") as handle:
            json.dump(
                {
                    p.name: digest(p)
                    for p in dest.iterdir()
                    if p.name != "manifest.json"
                },
                handle,
                indent=2,
            )
        (root / "sealed.sha256").write_text(digest(dest / "manifest.json"), "utf8")


if __name__ == "__main__":
    assert sys.argv[1] in {"develop", "seal"}
    run(Path(sys.argv[2]), sys.argv[1])
