"""
forensics.py - bug forensics: find WHEN and WHO introduced a piece of code, and what happened to it.

1. Code origin: git's "pickaxe" (-S) finds every commit that added or removed that exact text.
   The first one is the origin of the code (the "patient zero" of a bug).
2. Where it lives now: git grep at HEAD.
3. Aftermath: later commits that touched the same files and look like bug fixes.
4. File biography: everything that ever happened to one file.
"""
from __future__ import annotations

from .gitlog import FIX_RE, GitError, git
from .story import d

SEP = "\x02"


def _parse(out: str) -> list[dict]:
    rows = []
    for ln in out.splitlines():
        parts = ln.split(SEP, 4)
        if len(parts) == 5:
            sha, name, email, ts, subj = parts
            rows.append({"sha": sha, "short": sha[:8], "author": name, "email": email.lower(), "ts": int(ts),
                         "date": d(int(ts)), "subject": subj, "is_fix": bool(FIX_RE.search(subj))})
    return rows


FMT = f"--format=%H{SEP}%an{SEP}%ae{SEP}%at{SEP}%s"


def trace_code(repo: str, needle: str, regex: bool = False) -> dict:
    needle = needle.strip("\n")
    if len(needle.strip()) < 3:
        raise GitError("Type at least 3 characters of code to search for.")
    flag = ("-G" if regex else "-S") + needle  # one argument, so the text can never be read as an option
    out = git(repo, "log", "--no-merges", "--reverse", flag, FMT, timeout=600)
    hits = _parse(out)
    where = []
    try:
        grep = git(repo, "grep", "-n", "-I", "-E" if regex else "-F", "-e", needle, "HEAD", "--")
        for ln in grep.splitlines()[:30]:
            ref_path, _, rest = ln.partition(":")  # "HEAD:path:line:text" -> after first colon
            path, _, rest2 = rest.partition(":")
            lineno, _, text = rest2.partition(":")
            where.append({"file": path, "line": lineno, "text": text.strip()[:160]})
    except GitError:
        pass  # git grep exits 1 when nothing matches

    files = set()
    for h in hits[:3]:
        files.update(git(repo, "show", "--name-only", "--format=", h["sha"]).split())
    aftermath = []
    if hits and files:
        first_ts = hits[0]["ts"]
        for f in sorted(files)[:8]:
            try:
                out = git(repo, "log", "--no-merges", "--follow", FMT, "--", f)
            except GitError:
                continue
            for r in _parse(out):
                if r["ts"] > first_ts and r["is_fix"]:
                    r["file"] = f
                    aftermath.append(r)
        seen, uniq = set(), []
        for r in sorted(aftermath, key=lambda r: r["ts"]):
            if r["sha"] not in seen:
                seen.add(r["sha"])
                uniq.append(r)
        aftermath = uniq[:15]

    story = "No commit ever added or removed that exact text. Check spelling and spacing, or try regex mode."
    if hits:
        o = hits[0]
        story = (f"This code first appeared in commit {o['short']} on {o['date']}, written by {o['author']}: "
                 f"\u201c{o['subject'][:100]}\u201d. ")
        story += (f"Its number of occurrences changed in {len(hits)} commit(s) in total. "
                  if len(hits) > 1 else "")
        story += (f"It is still in the code today ({len(where)} place(s))." if where
                  else "It no longer exists in the current code (it was removed).")
        if aftermath:
            story += f" Afterwards, {len(aftermath)} bug-fix commit(s) touched the same files."
    return {"story": story, "origin": hits[0] if hits else None, "changes": hits[:30], "now": where,
            "aftermath": aftermath}


def file_biography(repo: str, path: str, companions: list | None = None) -> dict:
    path = path.strip().replace("\\", "/")
    out = git(repo, "log", "--no-merges", "--follow", FMT, "--", path)
    rows = _parse(out)
    if not rows:
        raise GitError("That file has no history. Use the path exactly as shown in the hotspot table.")
    rows.reverse()
    authors: dict[str, int] = {}
    for r in rows:
        authors[r["author"]] = authors.get(r["author"], 0) + 1
    fixes = [r for r in rows if r["is_fix"]]
    return {"file": path, "created": rows[0], "last": rows[-1], "commits": len(rows),
            "authors": sorted(([k, v] for k, v in authors.items()), key=lambda kv: -kv[1])[:8],
            "fixes": fixes[-12:], "timeline": rows[-40:], "companions": companions or [],
            "story": f"{path} was created on {rows[0]['date']} by {rows[0]['author']} and has been changed "
                     f"{len(rows)} times by {len(authors)} people. {len(fixes)} of those changes look like bug "
                     f"fixes. The last change was on {rows[-1]['date']}."}
