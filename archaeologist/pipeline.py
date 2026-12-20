"""pipeline.py - runs the whole dig on one repository and returns one JSON-friendly result."""
from __future__ import annotations

import os
from collections import Counter

from . import coupling, risk, story, strata, szz

from .gitlog import CODE_EXT, GitError, get_repo, head_files, load_commits


def danger_zones(top, per_file, commits, names, now) -> list[dict]:
    """Risky AND poorly understood: risk x (how much of the file is owned by people who left)."""
    year = 365 * 86400
    recent: dict[str, Counter] = {}
    for c in commits:
        if c.ts >= now - year:
            for p, _, _ in c.files:
                recent.setdefault(p, Counter())[c.author] += 1
    rows = []
    for row in top[:25]:
        info = per_file.get(row["file"])
        if not info:
            continue
        ghost, active = info["ghost_share"], info.get("active_owners", 0)
        gap = 1.0 if active == 0 else max(ghost, 0.5) if active == 1 else ghost
        experts = [a for a, _ in recent.get(row["file"], Counter()).most_common(3)]
        rows.append({"file": row["file"], "risk": row["risk"], "knowledge_gap": round(gap, 2),
                     "danger": round(row["risk"] * (0.4 + 0.6 * gap), 3), "ghost_share": ghost,
                     "active_owners": active, "owners": info.get("owners", []), "experts": experts})
    rows.sort(key=lambda r: -r["danger"])
    return rows[:10]


def analyze(source: str, repos_dir: str, log=lambda m: None, max_commits: int = 6000, ctx: dict | None = None) -> dict:
    repo = get_repo(source, repos_dir, log)
    log("Reading the history (git log)...")
    commits = load_commits(repo, max_commits)
    if len(commits) < 5:
        raise GitError("This repository has fewer than 5 commits - there is no story to tell yet.")
    files = head_files(repo)
    names = story.author_names(commits)

    log("Writing the story...")
    st = story.build_story(commits, len(files))
    log("Digging the strata (who wrote the code that is alive today)...")
    dig = strata.dig(repo, commits, names, log=log)
    log("Training the bug-risk predictor on the repository's own past...")
    code_files = [f for f in files if os.path.splitext(f)[1].lower() in CODE_EXT]
    rk = risk.evaluate_and_predict(commits, code_files)
    if rk.get("available") and rk.get("beats_baseline"):
        top = rk["top"]
        rk["method"] = "machine learning"
    else:
        top = risk.heuristic_top(commits, code_files)
        rk["method"] = "rule of thumb"
    per_file = dig.get("per_file", {}) if dig.get("available") else {}
    for row in top:
        info = per_file.get(row["file"])
        row["ghost_share"] = info["ghost_share"] if info else None
    rk.pop("risk_map", None)
    dz = danger_zones(top, per_file, commits, names, commits[-1].ts) if per_file else []
    dig.pop("per_file", None)
    log("Measuring how long bugs lived before they were fixed...")
    try:
        lifetimes = szz.bug_lifetimes(repo, commits, log=log)
    except GitError as exc:
        lifetimes = {"available": False, "reason": str(exc)}
    if ctx is not None:
        ctx["coupling"] = coupling.build(commits)
    log("Done.")
    return {"repo": repo, "capped": len(commits) >= max_commits, "story": st, "strata": dig,
            "risk": {**rk, "top": top}, "danger_zones": dz, "lifetimes": lifetimes}
