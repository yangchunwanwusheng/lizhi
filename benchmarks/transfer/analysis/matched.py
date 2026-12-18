"""Same scoring head for both actions. No test labels enter calibration or the skip policy."""

import csv
import json
import sys
from pathlib import Path

import numpy as np
from scipy.special import logit
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluate import interval, load
from policy import Pool


def run(root, control):
    train = Pool.load(root, "train")
    ref = np.array([int(k, 16) % 3 == 0 for k in train.uids])
    reference = set(train.tasks[ref][np.isfinite(train.labels[ref])])

    def features(split):
        pool = Pool.load(root, split)
        cold = np.array(
            [all(k not in reference for k in tasks) for tasks in pool.tasks]
        )
        return cold, pool.uids

    def outcomes(split, users):
        rows = load(root / (split + "-target.csv"))
        assert users.tolist() == [r["uid"] for r in rows]
        return np.array([float(r["y"]) if r["y"] else np.nan for r in rows]), np.array(
            [r["p_id"] for r in rows]
        )

    def observations(group, users, cold, *, skip):
        raw = load(root / group / (control + ".csv"))
        assert users.tolist() == [r["uid"] for r in raw]
        selected = []
        for row, blocked in zip(raw, cold, strict=True):
            if skip and blocked:
                continue
            assert int(row["count"]) == 4
            hits = row["results"].split("|")
            rate = (1 + hits.count("1")) / (2 + hits.count("1") + hits.count("0"))
            a = logit(float(row["probability"]))
            selected.append([a, blocked, a * blocked, rate, rate * blocked])
        return np.asarray(selected)

    cd, di = features("dev")
    ct, ti = features("test")
    x = observations("development", di, cd, skip=False)
    dy, _ = outcomes("dev", di)
    valid = np.isfinite(dy)
    calibrate = LogisticRegression(C=1, max_iter=500).fit(x[valid], dy[valid])
    default = calibrate.predict_proba(x[cd])[:, 1].mean()
    partial = np.full(len(ct), default)
    partial[~ct] = calibrate.predict_proba(
        observations("predictions", ti, ct, skip=True)
    )[:, 1]
    full = calibrate.predict_proba(observations("predictions", ti, ct, skip=False))[
        :, 1
    ]
    assert np.allclose(full[~ct], partial[~ct], atol=1e-12, rtol=0)
    # Evaluate only after computing the forecast for every person.
    y, problems = outcomes("test", ti)
    with (root / "posthoc-matched.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            ["uid", "cold", "queries", "skip_estimate", "all_estimate", "outcome"]
        )
        w.writerows(zip(ti, ct, 4 * (~ct), partial, full, y, strict=True))

    def compare(mask):
        d = (partial[mask] - y[mask]) ** 2 - (full[mask] - y[mask]) ** 2
        return {
            "n": int(mask.sum()),
            "query": float((~ct[mask]).mean() * 4),
            "brier_skip": float(np.mean((partial[mask] - y[mask]) ** 2)),
            "brier_full": float(np.mean((full[mask] - y[mask]) ** 2)),
            "delta": float(d.mean()),
            "user_ci": interval(d, ti[mask]),
            "problem_ci": interval(d, problems[mask]),
        }

    return {
        "default": float(default),
        "total": compare(np.isfinite(y)),
        "cold": compare(ct & np.isfinite(y)),
    }


if __name__ == "__main__":
    output = {}
    for name in ("Python", "Java", "C"):
        root = Path("prepared-" + name.lower())
        if not (root / "outcomes.json").exists():
            raise RuntimeError("Finish all three sealed evaluations first")
        control = json.loads((root / "lock.json").read_text("utf8"))["control"]
        output[name] = run(root, control)
        print(name, output[name]["total"])
    Path("posthoc-results.json").write_text(json.dumps(output, indent=2), "utf8")
