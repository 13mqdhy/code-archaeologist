# Code-Archaeologist

Dig into any Git repository: **its story, the layers of its code, the ghosts, and the bugs waiting to happen.**

Paste a GitHub link (or a local folder) and get:

| Tab | What it shows |
|---|---|
| **Story** | Auto-written history: chapters, highlights, activity chart, the people |
| **Strata** | The living code as layers of soil, by the year each line was last written (from `git blame`) |
| **Bug risk** | ML predicts which files will need a bug fix in the next 90 days, tested honestly on unseen newer history |
| **Forensics** | Trace a line of code to the commit that introduced it; see the fixes that followed; file biographies |
| **Fossils & ghosts** | Oldest surviving lines; code owned by people who left over a year ago |

## Run (Windows)
Needs Python and Git installed. Easiest: double-click `setup.bat` once, then `start.bat` every time.

Or by hand:
```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python selftest.py
python app.py
```
Open http://127.0.0.1:5001 (it opens by itself).

## How the bug-risk model works
For each past date T (every 30 days), every file is described by numbers (changes, authors, past fixes, days since last change...). The label is "did this file get a bug-fix commit in the next 90 days?". The model trains on the older dates and is tested on newer dates it never saw, against a simple baseline (recently changed files). The model is chosen on a validation slice, not on the test set. If it does not beat the baseline, the app says so and uses the baseline.

## Limits
- A "bug fix" is a commit whose message says fix/bug/crash/etc. - a proxy, not ground truth.
- Renames appear as delete + add. Only the latest 6,000 commits are read. Blame covers up to 500 code files.
- Public GitHub repos or local folders only.

## New in this version

- **Bug lifetimes** - how long bugs hid before being fixed (simplified SZZ using `git blame`).
- **Danger zones** - files that are likely to break AND owned by people who left, with "who to ask".
- **Change companions** - files that secretly change together (shown in a file's biography).
- **Ask the repo** - plain-English questions answered by a free AI. Needs the FreeLLM Router running
  (default `http://127.0.0.1:8787/v1`; change with the `ARCH_LLM_URL` environment variable).
- New dashboard: overview, sortable/filterable tables, dark/light theme, search history,
  JSON export, print to PDF, keyboard keys (`/` search, `1`-`8` tabs).
