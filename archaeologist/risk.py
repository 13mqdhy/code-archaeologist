"""
risk.py - the AI part: "which files will need a bug fix soon?"

We look at the repository as if it were a time machine:
    at a past date T, describe every file with numbers  (how often it changed, by how many people,
    how many bug fixes it already had, how long since it last changed, ...)
    then check what REALLY happened: did the file get a bug-fix commit in the next 90 days?
Doing this at many past dates gives thousands of examples. A model learns the pattern.

Honest test: we train on the OLD part of history and test on the NEWER part (never mixed),
and compare against a simple baseline ("files that changed a lot recently are risky").
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict

import numpy as np

from .gitlog import Commit

DAY = 86400
HORIZON = 90 * DAY
STEP = 30 * DAY
FEATURES = ["changes_total", "changes_90d", "changes_365d", "authors", "churn_total", "days_since_change",
            "age_days", "fixes_total", "fixes_180d", "avg_change_size"]
NICE = {"changes_total": "changed very often overall", "changes_90d": "changed a lot recently",
        "changes_365d": "busy this year", "authors": "touched by many people",
        "churn_total": "large amount of code churn", "days_since_change": "changed long ago",
        "age_days": "old file", "fixes_total": "many past bug fixes", "fixes_180d": "recent bug fixes",
        "avg_change_size": "big edits each time"}


class FileHistory:
    """Per-file arrays with cumulative sums so features at any date are fast to read."""

    def __init__(self, events):  # events: list of (ts, email, churn, is_fix), sorted by ts
        self.t = np.array([e[0] for e in events], dtype=np.float64)
        seen, uniq = set(), []
        for _, email, _, _ in events:
            seen.add(email)
            uniq.append(len(seen))
        self.uniq = np.array(uniq)
        self.cchurn = np.concatenate([[0], np.cumsum([e[2] for e in events])])
        self.cfix = np.concatenate([[0], np.cumsum([int(e[3]) for e in events])])

    def at(self, T: float):
        i = int(np.searchsorted(self.t, T, side="left"))  # changes strictly before T
        if i == 0:
            return None
        i90 = int(np.searchsorted(self.t, T - 90 * DAY, side="left"))
        i365 = int(np.searchsorted(self.t, T - 365 * DAY, side="left"))
        i180 = int(np.searchsorted(self.t, T - 180 * DAY, side="left"))
        churn = self.cchurn[i]
        return [i, i - i90, i - i365, self.uniq[i - 1], churn, (T - self.t[i - 1]) / DAY,
                (T - self.t[0]) / DAY, self.cfix[i], self.cfix[i] - self.cfix[i180], churn / i]

    def label(self, T: float) -> int:
        i = int(np.searchsorted(self.t, T, side="left"))
        j = int(np.searchsorted(self.t, T + HORIZON, side="right"))
        return int(j > i and self.cfix[j] - self.cfix[i] > 0)


def build_histories(commits: list[Commit]) -> dict[str, FileHistory]:
    ev = defaultdict(list)
    for c in commits:
        fix = c.is_fix
        for path, a, dl in c.files:
            ev[path].append((c.ts, c.email, a + dl, fix))
    return {p: FileHistory(sorted(e)) for p, e in ev.items()}


def precision_at_k(scores, labels, k=10) -> float:
    order = np.argsort(-scores)[:k]
    return float(np.mean(labels[order])) if len(order) else 0.0


def evaluate_and_predict(commits: list[Commit], current_files: list[str]) -> dict:
    n_fix = sum(c.is_fix for c in commits)
    span = commits[-1].ts - commits[0].ts
    if len(commits) < 150 or n_fix < 25 or span < 400 * DAY:
        return {"available": False,
                "reason": f"Not enough history for a fair test ({len(commits)} commits, {n_fix} look like "
                          f"fixes, {span // DAY} days). Needs about 150+ commits, 25+ fixes and over a year."}

    hist = build_histories(commits)
    t0, t_end = commits[0].ts + 180 * DAY, commits[-1].ts - HORIZON
    cutoffs = np.arange(t0, t_end, STEP)
    if len(cutoffs) < 8:
        return {"available": False, "reason": "History is too short to build enough past dates to learn from."}

    rows, labels, groups = [], [], []
    for gi, T in enumerate(cutoffs):
        for h in hist.values():
            f = h.at(T)
            if f is None:
                continue
            rows.append(f)
            labels.append(h.label(T))
            groups.append(gi)
    X, y, g = np.array(rows, dtype=np.float64), np.array(labels), np.array(groups)
    if y.sum() < 20 or y.sum() == len(y):
        return {"available": False, "reason": "Too few examples of files that later needed a fix."}

    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    split = int(len(cutoffs) * 0.7)
    gap = 3  # skip 3 cutoffs (90 days) so train labels never peek into the test period
    tr, te = g < split, g >= split + gap
    if tr.sum() < 150 or te.sum() < 50 or y[te].sum() < 5 or y[tr].sum() < 10:
        return {"available": False, "reason": "Not enough examples to split into a fair train and test set."}

    def models():
        return {"Random Forest": RandomForestClassifier(n_estimators=250, min_samples_leaf=5, n_jobs=-1,
                                                        class_weight="balanced_subsample", random_state=0),
                "Logistic Regression": make_pipeline(StandardScaler(),
                                                     LogisticRegression(max_iter=2000, class_weight="balanced"))}

    def p_at_10(scores):
        vals = []
        for gi in sorted(set(g[te].tolist())):
            m = (g == gi)
            if y[m].sum() > 0:
                vals.append(precision_at_k(scores[m], y[m], 10))
        return float(np.mean(vals)) if vals else 0.0

    baseline = X[te][:, FEATURES.index("changes_90d")] + 1e-3 * X[te][:, FEATURES.index("changes_total")]
    base_full = np.zeros(len(y))
    base_full[te] = baseline
    base_name = "Baseline: recently changed files"
    results = {base_name: {"auc": float(roc_auc_score(y[te], baseline)), "precision_at_10": p_at_10(base_full)}}

    # pick the model on a separate validation slice (end of the training period), NOT on the test set
    fit_to = int(split * 0.75)
    fit_m, val_m = g < fit_to, (g >= fit_to + gap) & (g < split)
    val_auc = {}
    if val_m.sum() >= 50 and 3 <= y[val_m].sum() < val_m.sum() and y[fit_m].sum() >= 5:
        for name, m in models().items():
            m.fit(X[fit_m], y[fit_m])
            val_auc[name] = float(roc_auc_score(y[val_m], m.predict_proba(X[val_m])[:, 1]))
    best = max(val_auc, key=val_auc.get) if val_auc else "Random Forest"

    for name, m in models().items():
        m.fit(X[tr], y[tr])
        sc = np.zeros(len(y))
        sc[te] = m.predict_proba(X[te])[:, 1]
        results[name] = {"auc": float(roc_auc_score(y[te], sc[te])), "precision_at_10": p_at_10(sc)}
    beats = results[best]["auc"] > results[base_name]["auc"]

    final = models()[best]
    final.fit(X, y)  # learn from all the labelled history, then look at today
    now = commits[-1].ts + 1
    cur = [(p, hist[p].at(now)) for p in current_files if p in hist]
    cur = [(p, f) for p, f in cur if f is not None]
    if not cur:
        return {"available": False, "reason": "No current files have history."}
    Xc = np.array([f for _, f in cur], dtype=np.float64)
    prob = final.predict_proba(Xc)[:, 1]
    med = np.median(Xc, axis=0)
    spread = Xc.std(axis=0) + 1e-9
    top = []
    for idx in np.argsort(-prob)[:25]:
        z = (Xc[idx] - med) / spread
        why = [NICE[FEATURES[j]] for j in np.argsort(-z)[:3] if z[j] > 0.5]
        top.append({"file": cur[idx][0], "risk": round(float(prob[idx]), 3), "why": why,
                    "changes": int(Xc[idx][0]), "authors": int(Xc[idx][3]), "fixes": int(Xc[idx][7])})
    risk_map = {cur[i][0]: float(prob[i]) for i in range(len(cur))}
    return {"available": True, "best_model": best, "results": {k: {m: round(v, 3) for m, v in r.items()}
                                                                for k, r in results.items()},
            "beats_baseline": bool(beats), "chosen_on": "validation slice",
            "train_examples": int(tr.sum()), "test_examples": int(te.sum()), "base_rate": round(float(y.mean()), 3),
            "horizon_days": 90, "top": top, "risk_map": risk_map,
            "note": ("Trained on older history, tested on newer history the model never saw. "
                     + ("The model beat the simple baseline." if beats else
                        "On this repository the model did NOT beat the simple baseline, so the ranking below "
                        "uses the simple rule instead - an honest result, not a failure."))}


def heuristic_top(commits: list[Commit], current_files: list[str]) -> list[dict]:
    """Fallback when the history is too short for machine learning: rank by recent changes and fixes."""
    hist = build_histories(commits)
    now = commits[-1].ts + 1
    rows = []
    for p in current_files:
        f = hist[p].at(now) if p in hist else None
        if f:
            rows.append((f[1] * 2 + f[8] * 3 + f[0] * 0.2, p, f))
    rows.sort(reverse=True)
    top_score = rows[0][0] if rows else 1
    return [{"file": p, "risk": round(s / top_score, 3), "why": ["changed and fixed often (rule of thumb)"],
             "changes": int(f[0]), "authors": int(f[3]), "fixes": int(f[7])} for s, p, f in rows[:25]]
