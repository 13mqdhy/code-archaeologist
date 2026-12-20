"""
strata.py - the "dig site": who wrote the code that is alive TODAY, and when?

We run `git blame` on the current files. Blame says, for every line, which commit last wrote it.
- Strata: how many living lines were last written in each year (layers of soil, oldest at the bottom).
- Fossils: the oldest surviving lines.
- Ghost code: living lines whose author has not committed for a year (knowledge that walked out the door).
"""
from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .gitlog import CODE_EXT, Commit, GitError, git, head_files

SHA_RE = re.compile(r"^[0-9a-f]{40} \d+ \d+")
YEAR = 365 * 86400


def blame_file(repo: str, path: str):
    """Returns a list of (author_email, author_time, text) for every line of the file at HEAD."""
    out = git(repo, "blame", "--line-porcelain", "-w", "HEAD", "--", path, timeout=120)
    rows, email, ts = [], "", 0
    for ln in out.split("\n"):
        if ln.startswith("\t"):
            rows.append((email, ts, ln[1:]))
        elif ln.startswith("author-mail "):
            email = ln[12:].strip("<>").lower()
        elif ln.startswith("author-time "):
            ts = int(ln[12:])
    return rows


def dig(repo: str, commits: list[Commit], names: dict[str, str], max_files: int = 500, log=lambda m: None) -> dict:
    files = [f for f in head_files(repo) if os.path.splitext(f)[1].lower() in CODE_EXT]
    total_files = len(files)
    if len(files) > max_files:
        activity = Counter(p for c in commits for p, _, _ in c.files)
        files = sorted(files, key=lambda f: -activity.get(f, 0))[:max_files]
    log(f"Digging through {len(files)} files (git blame)...")

    last_commit = {}
    for c in commits:
        last_commit[c.email] = c.ts
    now = commits[-1].ts
    gone_before = now - YEAR

    per_file, fossils = [], []
    by_year: dict[int, int] = Counter()
    by_year_author: dict[int, Counter] = defaultdict(Counter)
    author_lines: Counter = Counter()
    done = 0

    def work(path):
        try:
            return path, blame_file(repo, path)
        except GitError:
            return path, []

    with ThreadPoolExecutor(max_workers=6) as pool:
        for path, rows in pool.map(work, files):
            done += 1
            if done % 100 == 0:
                log(f"  ...{done}/{len(files)} files")
            if not rows:
                continue
            ghost = 0
            ages = []
            owner_lines: Counter = Counter()
            for email, ts, text in rows:
                owner_lines[email] += 1
                year = datetime.fromtimestamp(ts, tz=timezone.utc).year
                by_year[year] += 1
                by_year_author[year][email] += 1
                author_lines[email] += 1
                ages.append(ts)
                if last_commit.get(email, now) < gone_before:
                    ghost += 1
                if len(text.strip()) >= 25 and not text.strip().startswith(("#", "//", "*", "/*", "import", "from")):
                    fossils.append((ts, path, email, text.strip()[:120]))
            ages.sort()
            owners = [{"name": names.get(e, e), "share": round(n / len(rows), 3),
                       "active": last_commit.get(e, now) >= gone_before} for e, n in owner_lines.most_common(4)]
            active_owners = sum(1 for e in owner_lines if last_commit.get(e, now) >= gone_before
                                and owner_lines[e] / len(rows) >= 0.1)
            per_file.append({"file": path, "lines": len(rows), "ghost_lines": ghost,
                             "owners": owners, "active_owners": active_owners,
                             "ghost_share": round(ghost / len(rows), 3),
                             "median_age_years": round((now - ages[len(ages) // 2]) / YEAR, 1)})

    total_lines = sum(by_year.values())
    if total_lines == 0:
        return {"available": False, "reason": "No readable code files found at HEAD."}
    fossils.sort()
    ghost_total = sum(f["ghost_lines"] for f in per_file)
    layers = []
    for year in sorted(by_year):
        top = by_year_author[year].most_common(3)
        layers.append({"year": year, "lines": by_year[year], "share": round(by_year[year] / total_lines, 4),
                       "top_authors": [{"name": names.get(e, e), "lines": n} for e, n in top]})
    departed = []
    for email, n in author_lines.most_common():
        if last_commit.get(email, now) < gone_before:
            departed.append({"name": names.get(email, email), "lines_alive": n,
                             "last_commit": datetime.fromtimestamp(last_commit[email], tz=timezone.utc).strftime("%d %b %Y")})
    return {
        "available": True, "files_dug": len(per_file), "files_total": total_files, "total_lines": total_lines,
        "layers": layers,
        "ghost_share": round(ghost_total / total_lines, 3),
        "departed_authors": departed[:10],
        "ghost_files": sorted([f for f in per_file if f["lines"] >= 30], key=lambda f: -f["ghost_share"])[:10],
        "oldest_files": sorted([f for f in per_file if f["lines"] >= 30], key=lambda f: -f["median_age_years"])[:10],
        "fossils": [{"date": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d %b %Y"), "file": path,
                     "author": names.get(email, email), "text": text} for ts, path, email, text in fossils[:12]],
        "per_file": {f["file"]: f for f in per_file},
    }
