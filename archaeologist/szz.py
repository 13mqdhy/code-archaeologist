"""
szz.py - BUG LIFETIMES: how long did bugs hide in the code before someone fixed them?

This uses a simplified version of the SZZ algorithm from software-engineering research:
  1. Take a bug-fix commit.
  2. Look at the lines it changed or deleted (the lines that were wrong).
  3. Use `git blame` on the commit BEFORE the fix to find who/when wrote those lines.
  4. The commit that wrote them is the "bug-introducing commit" (a candidate: it is an estimate).
  5. Bug lifetime = date of the fix - date the wrong lines were written.

Everything is estimated from commit messages and blame, so treat it as an indicator, not a proof.
"""
from __future__ import annotations

import os
import re
import statistics
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .gitlog import CODE_EXT, Commit, GitError, git

DAY = 86400
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
SHA_LINE = re.compile(r"^([0-9a-f]{40}) \d+ \d+")
BUCKETS = [("under a week", 7), ("1 to 4 weeks", 28), ("1 to 6 months", 183), ("6 to 12 months", 365),
           ("over a year", 10 ** 9)]


def changed_ranges(repo: str, fix: Commit) -> dict[str, list[tuple[int, int]]]:
    """Old-file line ranges that the fix changed or removed, per code file."""
    paths = [p for p, _, _ in fix.files if os.path.splitext(p)[1].lower() in CODE_EXT]
    if not paths:
        return {}
    out = git(repo, "diff", "-U0", "--no-renames", f"{fix.sha}^", fix.sha, "--", *paths, timeout=60)
    ranges: dict[str, list[tuple[int, int]]] = {}
    path, total = None, 0
    for ln in out.splitlines():
        if ln.startswith("+++ "):
            path = ln[6:] if ln.startswith("+++ b/") else None
        elif ln.startswith("@@") and path:
            m = HUNK_RE.match(ln)
            if not m:
                continue
            start, count = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
            if count > 0 and total < 300:
                ranges.setdefault(path, []).append((start, start + count - 1))
                total += count
    return ranges


def blame_lines(repo: str, rev: str, path: str, spans: list[tuple[int, int]]) -> dict[str, dict]:
    """Which commits wrote those lines? Returns {sha: {ts, summary, lines}} (blank/comment lines ignored)."""
    args = ["blame", "--line-porcelain", "-w", rev]
    for a, b in spans[:20]:
        args += ["-L", f"{a},{b}"]
    out = git(repo, *args, "--", path, timeout=60)
    found: dict[str, dict] = {}
    cur = None
    for ln in out.split("\n"):
        m = SHA_LINE.match(ln)
        if m:
            cur = found.setdefault(m.group(1), {"ts": 0, "summary": "", "lines": 0, "_seen": False})
            cur["_cur"] = True
            sha = m.group(1)
            last = sha
        elif ln.startswith("author-time ") and cur is not None:
            cur["ts"] = int(ln[12:])
        elif ln.startswith("summary ") and cur is not None:
            cur["summary"] = ln[8:]
        elif ln.startswith("\t"):
            text = ln[1:].strip()
            if text and not text.startswith(("#", "//", "*", "/*", "<!--")):
                found[last]["lines"] += 1
    return {s: {k: v for k, v in d.items() if not k.startswith("_")} for s, d in found.items() if d["lines"] > 0}


def bug_lifetimes(repo: str, commits: list[Commit], max_fixes: int = 150, log=lambda m: None) -> dict:
    by_sha = {c.sha: c for c in commits}
    fixes = [c for c in commits if c.is_fix and 0 < len(c.files) <= 15 and c.churn <= 400]
    fixes = fixes[-max_fixes:]
    if len(fixes) < 8:
        return {"available": False,
                "reason": f"Only {len(fixes)} small bug-fix commits found; this analysis needs at least 8."}
    log(f"Tracing {len(fixes)} bug fixes back to where each bug was born (git blame)...")

    def work(fix: Commit):
        try:
            ranges = changed_ranges(repo, fix)
            intros: dict[str, dict] = {}
            for path, spans in list(ranges.items())[:5]:
                try:
                    for sha, info in blame_lines(repo, f"{fix.sha}^", path, spans).items():
                        if sha != fix.sha and info["ts"] and info["ts"] <= fix.ts:
                            intros.setdefault(sha, {**info, "file": path})
                except GitError:
                    continue
            return fix, intros
        except GitError:
            return fix, {}

    pairs = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for fix, intros in pool.map(work, fixes):
            for sha, info in intros.items():
                pairs.append({"fix": fix, "intro": sha, "info": info,
                              "days": max(0.0, (fix.ts - info["ts"]) / DAY)})
    if len(pairs) < 8:
        return {"available": False, "reason": "Could not trace enough fixes back to the code that caused them."}

    days = sorted(p["days"] for p in pairs)
    hist = []
    prev = 0
    for name, limit in BUCKETS:
        n = sum(1 for d_ in days if prev <= d_ < limit) if limit < 10 ** 9 else sum(1 for d_ in days if d_ >= prev)
        hist.append({"label": name, "count": n, "share": round(n / len(days), 3)})
        prev = limit

    def fmt(ts):
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d %b %Y")

    slowest = []
    for p in sorted(pairs, key=lambda x: -x["days"])[:6]:
        slowest.append({"days": int(p["days"]), "file": p["info"]["file"], "fixed_on": fmt(p["fix"].ts),
                        "fix_message": p["fix"].subject[:100], "fix_sha": p["fix"].sha[:8],
                        "born_in": p["info"]["summary"][:100], "born_sha": p["intro"][:8],
                        "born_on": fmt(p["info"]["ts"])})

    # Does the size of a change make it more likely to be fixed later? (indicative only)
    blamed = {p["intro"] for p in pairs}
    t_lo = min(p["info"]["ts"] for p in pairs)
    t_hi = max(p["fix"].ts for p in pairs)
    pool_commits = [c for c in commits if not c.is_fix and t_lo <= c.ts <= t_hi and c.files]

    def size_bucket(c):
        return "small (up to 20 lines)" if c.churn <= 20 else "medium (21-150 lines)" if c.churn <= 150 \
            else "large (over 150 lines)"
    tot, hit = Counter(), Counter()
    for c in pool_commits:
        b = size_bucket(c)
        tot[b] += 1
        hit[b] += int(c.sha in blamed)
    size_effect = [{"bucket": b, "commits": tot[b], "later_fixed_share": round(hit[b] / tot[b], 3)}
                   for b in ("small (up to 20 lines)", "medium (21-150 lines)", "large (over 150 lines)")
                   if tot[b] >= 10]

    per_file = Counter(p["info"]["file"] for p in pairs)
    return {"available": True, "fixes_analyzed": len(fixes), "pairs": len(pairs),
            "median_days": round(statistics.median(days), 1), "mean_days": round(statistics.mean(days), 1),
            "p90_days": round(days[int(0.9 * (len(days) - 1))], 1),
            "within_week_share": round(sum(1 for d_ in days if d_ < 7) / len(days), 3),
            "over_year_share": round(sum(1 for d_ in days if d_ >= 365) / len(days), 3),
            "histogram": hist, "slowest": slowest, "size_effect": size_effect,
            "bug_birthplaces": [{"file": f, "bugs": n} for f, n in per_file.most_common(8)],
            "note": "Estimated with a simplified SZZ method (git blame on the lines each fix changed)."}
