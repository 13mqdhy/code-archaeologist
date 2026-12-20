"""
gitlog.py - talks to git and turns the history into Python objects.

Everything is done with the normal `git` command on your laptop, so there is no GitHub rate limit
and no password. Commands are always run as a list (never through a shell), so repo names and
search text can not inject commands.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field

GITHUB_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
FIX_RE = re.compile(r"\b(fix(es|ed|ing)?|bug(s|fix)?|hotfix|patch(es|ed)?|crash(es)?|regression|"
                    r"fail(s|ed|ure)?|broken|error)\b", re.I)
IGNORED_DIRS = {"node_modules", "vendor", "dist", "build", ".git", "__pycache__", "third_party", "site-packages"}
IGNORED_END = (".lock", ".min.js", ".min.css", ".map", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".ico",
               ".pdf", ".woff", ".woff2", ".ttf", ".zip", "package-lock.json", "yarn.lock", "poetry.lock")
CODE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".go",
            ".rs", ".rb", ".php", ".kt", ".swift", ".scala", ".sh", ".sql", ".html", ".css", ".scss", ".vue",
            ".dart", ".lua", ".r", ".m"}


class GitError(RuntimeError):
    pass


@dataclass
class Commit:
    sha: str
    author: str
    email: str
    ts: int
    subject: str
    files: list = field(default_factory=list)  # (path, added, deleted)

    @property
    def is_fix(self) -> bool:
        return bool(FIX_RE.search(self.subject))

    @property
    def churn(self) -> int:
        return sum(a + d for _, a, d in self.files)


def git(repo: str, *args: str, timeout: int = 300) -> str:
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=false", "-C", repo, *args], capture_output=True,
                           timeout=timeout)
    except FileNotFoundError:
        raise GitError("git is not installed. Install Git for Windows from git-scm.com and restart.")
    except subprocess.TimeoutExpired:
        raise GitError("git took too long (this repo may be very large).")
    if p.returncode != 0:
        raise GitError(p.stderr.decode("utf-8", "replace").strip()[:500] or "git failed")
    return p.stdout.decode("utf-8", "replace")


def is_repo(path: str) -> bool:
    return os.path.isdir(path) and os.path.exists(os.path.join(path, ".git"))


def get_repo(source: str, repos_dir: str, log=lambda m: None) -> str:
    """Accepts a local folder or a https://github.com/owner/name URL. Returns the local path."""
    source = source.strip().strip('"')
    m = GITHUB_RE.match(source)
    if m:
        owner, name = m.group(1), m.group(2)
        dest = os.path.join(repos_dir, f"{owner}__{name}")
        os.makedirs(repos_dir, exist_ok=True)
        if is_repo(dest):
            log("Updating the saved copy of the repository...")
            try:
                git(dest, "pull", "--quiet", "--ff-only", timeout=600)
            except GitError:
                pass
        else:
            log(f"Cloning {owner}/{name} from GitHub (first time only, may take a minute)...")
            p = subprocess.run(["git", "-c", "protocol.ext.allow=never", "clone", "--quiet",
                                f"https://github.com/{owner}/{name}.git", dest],
                               capture_output=True, timeout=1800)
            if p.returncode != 0:
                raise GitError("Could not clone it. Is the URL right, and is the repo public? "
                               + p.stderr.decode("utf-8", "replace")[:200])
        return dest
    path = os.path.abspath(os.path.expanduser(source))
    if is_repo(path):
        return path
    raise GitError("Give me a GitHub link like https://github.com/owner/repo, or the path of a folder "
                   "that contains a .git folder.")


def keep_path(path: str) -> bool:
    low = path.lower()
    if low.endswith(IGNORED_END):
        return False
    return not any(part in IGNORED_DIRS for part in low.split("/"))


def load_commits(repo: str, max_commits: int = 6000) -> list[Commit]:
    """Oldest first. Merge commits are skipped. Renames show up as delete + add (simple and fast)."""
    fmt = "%x01%H%x02%an%x02%ae%x02%at%x02%s"
    out = git(repo, "log", "--no-merges", "--no-renames", "--numstat", f"--max-count={max_commits}",
              f"--format={fmt}", timeout=900)
    commits: list[Commit] = []
    for block in out.split("\x01")[1:]:
        head, _, rest = block.partition("\n")
        parts = head.split("\x02", 4)
        if len(parts) < 5:
            continue
        sha, name, email, at, subj = parts
        files = []
        for ln in rest.splitlines():
            bits = ln.split("\t", 2)
            if len(bits) != 3 or bits[0] == "-" or not keep_path(bits[2]):
                continue
            try:
                files.append((bits[2], int(bits[0]), int(bits[1])))
            except ValueError:
                continue
        commits.append(Commit(sha, name, email.lower(), int(at), subj.strip(), files))
    commits.reverse()
    return commits


def head_files(repo: str) -> list[str]:
    return [f for f in git(repo, "ls-files").splitlines() if keep_path(f)]


def top_dir(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "(root)"
