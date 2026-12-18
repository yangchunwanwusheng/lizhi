"""Retrospective evidence acquisition. Candidate handles, targets and future tasks are never features."""

import csv
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.special import expit, logit
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

GRID = np.linspace(-4, 4, 33)
PRIOR = np.exp(-0.5 * (GRID / 1.15) ** 2)
PRIOR /= PRIOR.sum()


@dataclass
class Pool:
    uids: np.ndarray
    tasks: np.ndarray
    dates: np.ndarray
    labels: np.ndarray

    @classmethod
    def load(cls, root: Path, split: str):
        with (root / f"{split}-pool.csv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        uid = np.array([r["uid"] for r in rows]).reshape(-1, 12)
        tasks = np.array([r["p_id"] for r in rows]).reshape(-1, 12)
        dates = np.array([int(r["t"]) for r in rows]).reshape(-1, 12)
        labels = np.array([float(r["y"]) if r["y"] else np.nan for r in rows]).reshape(
            -1, 12
        )
        assert (uid == uid[:, :1]).all() and len(np.unique(uid)) == len(uid)
        assert all(len(set(row)) == 12 for row in tasks) and (np.diff(dates) > 0).all()
        assert (
            np.array([int(r["i"]) for r in rows]).reshape(-1, 12) == np.arange(1, 13)
        ).all()
        return cls(uid[:, 0], tasks, dates, labels)

    def subset(self, keep):
        return Pool(
            self.uids[keep], self.tasks[keep], self.dates[keep], self.labels[keep]
        )


def fit_items(pool):
    """Shrink task-level first-pass rates towards the frequency in disjoint reference accounts."""
    counts = {}
    for item, y in zip(pool.tasks.flat, pool.labels.flat, strict=True):
        if np.isfinite(y):
            totals = counts.setdefault(item, [0, 0])
            totals[0] += y
            totals[1] += 1
    base = np.nanmean(pool.labels)
    return {
        k: ((hits + base * 12) / (n + 12), n) for k, (hits, n) in counts.items()
    } | {"?": (base, 0)}


class Interview:
    """Vectorized policy state contains only timestamps, historical item priors, and acquired responses."""

    def __init__(self, pool, items):
        self.users = np.arange(len(pool.uids))
        info = np.array([items.get(k, items["?"]) for k in pool.tasks.flat]).reshape(
            -1, 12, 2
        )
        self.ease = info[:, :, 0]
        self.counts = info[:, :, 1]
        self.age = np.log1p((pool.dates[:, -1:] - pool.dates) / 3600)
        self.available = np.ones_like(self.ease, dtype=bool)
        self.responses = np.full_like(self.ease, np.nan)
        self.order = np.full_like(self.ease, -1, dtype=int)
        self.posterior = np.tile(PRIOR, (len(self.users), 1))
        self.pass_prob = expit(logit(self.ease)[:, :, None] + GRID)
        self.cost = np.zeros(len(self.users), dtype=int)

    def query(self, rows, choices, outcomes):
        if not self.available[rows, choices].all():
            raise ValueError("An item was selected twice")
        self.order[rows, self.cost[rows]] = choices
        self.cost[rows] += 1
        self.available[rows, choices] = False
        self.responses[rows, choices] = outcomes
        probs = self.pass_prob[rows, choices]
        likelihood = np.where(outcomes[:, None] == 1, probs, 1 - probs)
        updated = self.posterior[rows] * np.where(
            np.isfinite(outcomes[:, None]), likelihood, 1
        )
        self.posterior[rows] = updated / updated.sum(axis=1, keepdims=True)

    def value(self):
        # Expected decrease in variance of a separate item's success probability under conditional independence.
        target = expit(GRID + logit(self.ease.mean(axis=1, keepdims=True)))
        mu = (self.posterior * target).sum(axis=1)
        centered = self.posterior * (target - mu[:, None])
        mean = np.einsum("ijk,ik->ij", self.pass_prob, self.posterior)
        covariance = np.einsum("ijk,ik->ij", self.pass_prob, centered)
        return covariance**2 / (mean * (1 - mean))

    def features(self):
        seen = np.isfinite(self.responses)
        n = seen.sum(axis=1).clip(min=1)
        values = np.nan_to_num(self.responses)
        residual = (values - self.ease) * seen
        weights = np.arange(1, 13)
        mu = self.posterior @ GRID
        return np.column_stack(
            [
                self.ease.mean(axis=1),
                self.ease.std(axis=1),
                self.ease.min(axis=1),
                self.ease.max(axis=1),
                self.ease[:, -3:].mean(axis=1),
                self.ease[:, -1],
                (self.counts == 0).mean(axis=1),
                np.log1p(self.counts).mean(axis=1),
                self.age[:, 0],
                self.age.mean(axis=1),
                self.age[:, -2],
                self.age[:, -4],
                self.cost,
                seen.sum(axis=1),
                values.sum(axis=1) / n,
                residual.sum(axis=1) / n,
                (self.ease * seen).sum(axis=1) / n,
                residual @ weights / n,
                (residual * (self.ease > 0.65)).sum(axis=1) / n,
                mu,
                self.posterior @ GRID**2 - mu**2,
            ]
        )


def acquire(pool, items, method, limit, threshold=0.0):
    """The only response lookup in the selection loop occurs after the next item has been chosen."""
    start = time.perf_counter()
    run = Interview(pool, items)
    rng = np.random.default_rng(1212)
    if method == "random":
        rank = rng.random(run.available.shape)
    elif method == "spread":
        order = np.rint(np.linspace(0, 11, limit)).astype(int)
    elif method == "fixed_info":
        rank = run.value()
    elif method in ("hard", "hard_stop"):
        rank = -run.ease
    elif method == "recent":
        rank = np.broadcast_to(np.arange(12), run.available.shape)
    elif method not in ("adaptive", "recent_info"):
        raise ValueError("Unknown policy")
    active = run.users
    for step in range(limit):
        if method == "spread":
            choice = np.full(len(active), order[step], dtype=int)
        else:
            if method in ("adaptive", "recent_info"):
                rank = run.value()
                if method == "recent_info":
                    rank *= np.linspace(0.65, 1, 12)
            allowed = np.where(run.available, rank, -np.inf)
            if step >= 2 and method == "hard_stop":
                # A difficult success and an easy failure are asymmetric evidence.
                # Stop if posterior mass is sufficiently concentrated on one side of the reference skill.
                high = (
                    run.posterior[:, GRID > 0].sum(axis=1)
                    + 0.5 * run.posterior[:, GRID == 0].ravel()
                )
                active = active[np.maximum(high[active], 1 - high[active]) < threshold]
            elif step >= 2 and threshold:
                active = active[allowed[active].max(axis=1) >= threshold]
            choice = allowed[active].argmax(axis=1)
        run.query(active, choice, pool.labels[active, choice])
    features = run.features()
    return features, run.order, run.cost, time.perf_counter() - start


def scores(train_x, train_y, evaluation_x):
    ok = np.isfinite(train_y)
    model = make_pipeline(StandardScaler(), LogisticRegression(C=0.05, max_iter=1000))
    model.fit(train_x[ok], train_y[ok])
    return model.predict_proba(evaluation_x)[:, 1]
