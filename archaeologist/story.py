"""
story.py - turns the commit history into a readable story: chapters, highlights and charts.
The writing is template-based (no AI service needed), but every sentence is built from real numbers.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .gitlog import Commit, top_dir

DAY = 86400


def d(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d %b %Y")


def ym(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m")


def plural(n: int, word: str) -> str:
    if word == "person":
        return f"{n:,} person" if n == 1 else f"{n:,} people"
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def author_names(commits: list[Commit]) -> dict[str, str]:
    """email -> most used display name."""
    names: dict[str, Counter] = defaultdict(Counter)
    for c in commits:
        names[c.email][c.author] += 1
    return {e: n.most_common(1)[0][0] for e, n in names.items()}


def monthly(commits: list[Commit]) -> list[dict]:
    rows: dict[str, dict] = {}
    for c in commits:
        r = rows.setdefault(ym(c.ts), {"month": ym(c.ts), "commits": 0, "added": 0, "deleted": 0, "fixes": 0})
        r["commits"] += 1
        r["fixes"] += int(c.is_fix)
        for _, a, dl in c.files:
            r["added"] += a
            r["deleted"] += dl
    if not rows:
        return []
    # fill empty months so quiet periods are visible as gaps
    first, last = min(rows), max(rows)
    y, m = int(first[:4]), int(first[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        key = f"{y:04d}-{m:02d}"
        out.append(rows.get(key, {"month": key, "commits": 0, "added": 0, "deleted": 0, "fixes": 0}))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def chapters(commits: list[Commit], names: dict[str, str]) -> list[dict]:
    """Split the history at quiet gaps (90+ days without commits); if there are none, split by year."""
    groups: list[list[Commit]] = [[commits[0]]]
    for prev, cur in zip(commits, commits[1:]):
        if cur.ts - prev.ts > 90 * DAY:
            groups.append([])
        groups[-1].append(cur)
    if len(groups) == 1:
        by_year: dict[str, list[Commit]] = defaultdict(list)
        for c in commits:
            by_year[ym(c.ts)[:4]].append(c)
        groups = [by_year[y] for y in sorted(by_year)]
        # merge tiny years into their neighbour so chapters stay meaningful
        merged: list[list[Commit]] = []
        for g in groups:
            if merged and len(g) < 8:
                merged[-1].extend(g)
            else:
                merged.append(list(g))
        groups = merged
    out = []
    for i, g in enumerate(groups):
        who = Counter(c.email for c in g)
        dirs = Counter(top_dir(p) for c in g for p, _, _ in c.files)
        fixes = sum(c.is_fix for c in g)
        top_email, top_n = who.most_common(1)[0]
        days = max(1, (g[-1].ts - g[0].ts) // DAY)
        dirs_txt = ", ".join(f"'{k}'" for k, _ in dirs.most_common(2))
        text = (f"{plural(len(g), 'commit')} by {plural(len(who), 'person')} over {plural(days, 'day')}. "
                f"{names[top_email]} led with {plural(top_n, 'commit')}"
                + (f"; most work happened in {dirs_txt}" if dirs_txt else "")
                + f". {round(100 * fixes / len(g))}% of the commits were fixes.")
        out.append({"index": i + 1, "start": d(g[0].ts), "end": d(g[-1].ts), "commits": len(g),
                    "authors": len(who), "fix_share": round(fixes / len(g), 3), "text": text})
    return out


def build_story(commits: list[Commit], head_count: int) -> dict:
    names = author_names(commits)
    first, last = commits[0], commits[-1]
    age_days = max(1, (last.ts - first.ts) // DAY)
    who = Counter(c.email for c in commits)
    month_rows = monthly(commits)
    fixes = sum(c.is_fix for c in commits)
    by_size = max(commits, key=lambda c: c.churn)
    gaps = sorted(((b.ts - a.ts, a, b) for a, b in zip(commits, commits[1:])), key=lambda x: -x[0])
    recent_cut = last.ts - 365 * DAY
    active_now = {c.email for c in commits if c.ts >= recent_cut}
    top_email, top_n = who.most_common(1)[0]
    busiest = max(month_rows, key=lambda r: r["commits"])

    highlights = [
        {"kind": "birth", "date": d(first.ts), "title": "The beginning",
         "text": f"{names[first.email]} made the first commit on {d(first.ts)}: \u201c{first.subject[:90]}\u201d."},
        {"kind": "peak", "date": busiest["month"], "title": "Busiest month",
         "text": f"{busiest['month']} was the busiest month with {plural(busiest['commits'], 'commit')} "
                 f"and {busiest['added']:,} lines added."},
        {"kind": "big", "date": d(by_size.ts), "title": "Biggest single change",
         "text": f"On {d(by_size.ts)} {names[by_size.email]} changed {by_size.churn:,} lines across "
                 f"{plural(len(by_size.files), 'file')}: \u201c{by_size.subject[:90]}\u201d."},
    ]
    if gaps and gaps[0][0] > 60 * DAY:
        g, a, b = gaps[0]
        highlights.append({"kind": "gap", "date": d(a.ts), "title": "The longest silence",
                           "text": f"Nothing happened for {g // DAY} days, from {d(a.ts)} to {d(b.ts)}, "
                                   f"then {names[b.email]} woke the project up again."})
    highlights.append({"kind": "people", "date": d(last.ts), "title": "The people",
                       "text": f"{plural(len(who), 'person')} have contributed. {names[top_email]} wrote "
                               f"{round(100 * top_n / len(commits))}% of the commits, and "
                               f"{len(active_now)} {'is' if len(active_now) == 1 else 'are'} still active "
                               f"in the last year."})
    highlights.append({"kind": "bugs", "date": d(last.ts), "title": "Bugs",
                       "text": f"{round(100 * fixes / len(commits))}% of all commits ({fixes:,}) look like "
                               f"bug fixes (their message says fix, bug, crash, ...)."})

    people = []
    for email, n in who.most_common(12):
        theirs = [c for c in commits if c.email == email]
        people.append({"name": names[email], "email": email, "commits": n,
                       "added": sum(a for c in theirs for _, a, _ in c.files),
                       "first": d(theirs[0].ts), "last": d(theirs[-1].ts),
                       "active": theirs[-1].ts >= recent_cut})

    intro = (f"This repository is {age_days / 365.25:.1f} years old ({d(first.ts)} to {d(last.ts)}). "
             f"In that time {plural(len(who), 'person')} made {plural(len(commits), 'commit')} that changed "
             f"files {plural(sum(len(c.files) for c in commits), 'time')}. Today it holds "
             f"{plural(head_count, 'file')}.")
    return {"intro": intro, "highlights": highlights, "chapters": chapters(commits, names),
            "people": people, "monthly": month_rows,
            "totals": {"commits": len(commits), "authors": len(who), "first": d(first.ts), "last": d(last.ts),
                       "age_years": round(age_days / 365.25, 1), "fix_share": round(fixes / len(commits), 3),
                       "median_commit_size": int(statistics.median(c.churn for c in commits))}}
