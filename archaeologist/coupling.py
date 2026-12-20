"""
coupling.py - CHANGE COMPANIONS: files that secretly change together.

If a.py and b.py were edited in the same commit 40 times, they are probably linked even if no import
connects them ("hidden dependency"). Before changing one, check its companions.
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict

from .gitlog import CODE_EXT, Commit


def build(commits: list[Commit], max_files: int = 30) -> dict:
    """Returns {"changes": Counter(file -> commits), "with": {file: Counter(other -> together)}}."""
    changes: Counter = Counter()
    with_: dict[str, Counter] = defaultdict(Counter)
    for c in commits:
        files = sorted({p for p, _, _ in c.files if os.path.splitext(p)[1].lower() in CODE_EXT})
        if len(files) < 1 or len(files) > max_files:
            continue
        for a in files:
            changes[a] += 1
            for b in files:
                if a != b:
                    with_[a][b] += 1
    return {"changes": changes, "with": with_}


def companions(index: dict, path: str, top: int = 8, min_together: int = 4, min_conf: float = 0.25) -> list[dict]:
    n = index["changes"].get(path, 0)
    if not n:
        return []
    rows = []
    for other, together in index["with"].get(path, {}).items():
        conf = together / n
        if together >= min_together and conf >= min_conf:
            rows.append({"file": other, "together": together, "confidence": round(conf, 2)})
    rows.sort(key=lambda r: (-r["confidence"], -r["together"]))
    return rows[:top]
