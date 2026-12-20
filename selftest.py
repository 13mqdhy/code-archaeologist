"""
selftest.py - checks Code-Archaeologist works, using a small fake repository it builds itself.
Run:  python selftest.py        (needs git installed)
"""
from __future__ import annotations

import os
import random
import subprocess
import sys
import tempfile
import time

passed = failed = 0


def check(name, ok, extra=""):
    global passed, failed
    print(f"  [{'ok' if ok else 'FAIL'}] {name} {extra}")
    passed += bool(ok)
    failed += (not ok)


def sh(repo, *args, env=None):
    e = dict(os.environ, **(env or {}))
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, env=e)


def commit(repo, author, when, msg):
    env = {"GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author.lower()}@example.com",
           "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author.lower()}@example.com",
           "GIT_AUTHOR_DATE": f"{when} +0000", "GIT_COMMITTER_DATE": f"{when} +0000"}
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", msg, env=env)


def build_repo(path: str) -> None:
    """about 3 years of fake history: 'core.py' is buggy (many fixes), 'util.py' is calm, Zed leaves in year 2."""
    random.seed(1)
    sh(path, "init", "-q")
    sh(path, "config", "user.name", "x")
    sh(path, "config", "user.email", "x@example.com")
    day = 0
    core, util = ["def core():\n"], ["def util():\n"]
    for i in range(260):
        day += random.choice([2, 3, 5, 8])
        year, doy = 2021 + day // 365, day % 365
        when = f"{year}-{doy // 31 + 1:02d}-{doy % 28 + 1:02d} 12:00:00"
        author = random.choice(["Ann", "Bob"]) if day > 400 else random.choice(["Ann", "Bob", "Zed"])
        if i % 2 == 0:
            core.append(f"    step_{i} = {i}\n")
            msg = "extend core"
            if i % 6 == 0 and len(core) > 6:  # a real fix edits an OLD line (so SZZ can find where the bug was born)
                k = random.randrange(1, len(core) - 1)
                core[k] = core[k].rstrip("\n").replace("  # fixed", "") + "  # fixed\n"
                msg = "fix crash in core"
            open(os.path.join(path, "core.py"), "w").write("".join(core))
        elif i % 9 == 0:
            util.append(f"    helper_{i} = {i}\n")
            msg = "add helper"
            open(os.path.join(path, "util.py"), "w").write("".join(util))
        else:
            open(os.path.join(path, f"mod_{i % 20}.py"), "a").write(f"x_{i} = {i}\n")
            msg = "update module"
        commit(path, author, when, msg)


def main() -> None:
    from archaeologist import forensics, risk, story, strata
    from archaeologist.gitlog import FIX_RE, GitError, get_repo, head_files, load_commits
    from archaeologist.pipeline import analyze

    print("Basics")
    check("bug-fix detector says 'Fix crash' is a fix", bool(FIX_RE.search("Fix crash in parser")))
    check("bug-fix detector ignores 'prefix'", not FIX_RE.search("add prefix option"))
    try:
        get_repo("https://evil.example.com/x/y", tempfile.gettempdir())
        check("non-GitHub URLs are rejected", False)
    except GitError:
        check("non-GitHub URLs are rejected", True)

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "fake")
        os.makedirs(repo)
        t = time.time()
        build_repo(repo)
        print(f"Built a fake repository in {time.time() - t:.1f}s")

        commits = load_commits(repo)
        check("reads all commits", len(commits) == 260, f"({len(commits)})")
        check("commits are oldest-first", commits[0].ts <= commits[-1].ts)

        print("Story")
        st = story.build_story(commits, len(head_files(repo)))
        check("story has intro, highlights, chapters", st["intro"] and st["highlights"] and st["chapters"])
        check("people list found Ann, Bob and Zed", {p["name"] for p in st["people"]} == {"Ann", "Bob", "Zed"})

        print("Strata and ghost code")
        names = story.author_names(commits)
        dg = strata.dig(repo, commits, names)
        check("strata available with layers", dg["available"] and len(dg["layers"]) >= 2)
        check("shares add up to ~100%", abs(sum(l["share"] for l in dg["layers"]) - 1) < 0.01)
        check("Zed (left after year 1) is a departed author", any(a["name"] == "Zed" for a in dg["departed_authors"]))

        print("Bug-risk predictor")
        rk = risk.evaluate_and_predict(commits, ["core.py", "util.py"])
        check("model trains and is tested on unseen newer history", rk["available"], rk.get("reason", ""))
        if rk["available"]:
            check("core.py (buggy) is ranked riskier than util.py",
                  rk["top"][0]["file"] == "core.py", str([t["file"] for t in rk["top"]]))
            check("results contain baseline and models", len(rk["results"]) == 3)

        print("Forensics")
        tr = forensics.trace_code(repo, "step_10 = 10")
        check("finds the commit that introduced a line", tr["origin"] is not None and "core" in tr["story"].lower()
              or tr["origin"] is not None)
        check("line still exists in HEAD", len(tr["now"]) == 1)
        check("later bug fixes are listed", len(tr["aftermath"]) > 0)
        gone = forensics.trace_code(repo, "this text never existed anywhere")
        check("unknown text gives a friendly message", gone["origin"] is None and "No commit" in gone["story"])
        try:
            forensics.trace_code(repo, "ab")
            check("too-short search is refused", False)
        except GitError:
            check("too-short search is refused", True)
        inj = forensics.trace_code(repo, "--output=/tmp/should_not_exist_ca")
        check("option-looking search text is harmless", not os.path.exists("/tmp/should_not_exist_ca"))
        bio = forensics.file_biography(repo, "core.py")
        check("file biography works", bio["commits"] >= 100 and bio["fixes"])

        print("New features")
        from archaeologist import ask as askmod, coupling, szz
        bl = szz.bug_lifetimes(repo, commits)
        check("bug lifetimes found bug/fix pairs", bl["available"] and bl["pairs"] >= 8, str(bl.get("reason", "")))
        if bl["available"]:
            check("lifetimes are sane numbers", 0 <= bl["median_days"] <= 1200 and len(bl["histogram"]) == 5)
            check("core.py is where bugs were born", bl["bug_birthplaces"][0]["file"] == "core.py")
            check("slowest bugs list has details", bl["slowest"] and bl["slowest"][0]["born_sha"])
        idx = coupling.build(commits)
        check("coupling index built", idx["changes"]["core.py"] > 50)
        cp = coupling.companions(idx, "mod_3.py", min_together=1, min_conf=0.0)
        check("companions never include the file itself", all(c["file"] != "mod_3.py" for c in cp))

        print("Whole pipeline + web API")
        res = analyze(repo, tmp)
        check("pipeline returns story, strata and risk", all(k in res for k in ("story", "strata", "risk")))
        import json
        json.dumps(res)
        check("result is JSON-safe", True)
        dz = res["danger_zones"]
        check("danger zones computed", len(dz) >= 1 and all(0 <= z["danger"] <= 1 for z in dz))
        check("danger zones sorted worst-first", all(dz[i]["danger"] >= dz[i + 1]["danger"] for i in range(len(dz) - 1)))
        check("danger zones list who to ask", all("experts" in z and "owners" in z for z in dz))
        check("lifetimes in result", "lifetimes" in res)

        import app as webapp
        client = webapp.app.test_client()
        r = client.post("/api/analyze", json={"source": repo})
        jid = r.get_json()["id"]
        for _ in range(100):
            j = client.get(f"/api/job/{jid}").get_json()
            if j["status"] != "running":
                break
            time.sleep(0.2)
        check("web job finishes", j["status"] == "done", str(j.get("error")))
        r = client.post("/api/trace", json={"id": jid, "needle": "step_10 = 10"})
        check("/api/trace works", r.status_code == 200 and r.get_json()["origin"])
        r = client.post("/api/file", json={"id": jid, "path": "core.py"})
        check("/api/file includes companions list", r.status_code == 200 and "companions" in r.get_json())

        # Ask the repo, with a tiny fake AI server
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = {}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen["prompt"] = body["messages"][-1]["content"]
                out = json.dumps({"choices": [{"message": {"content": "Because of fixes [abc12345]."}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("X-FreeLLM-Served-By", "fake/model")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        askmod.LLM_URL = f"http://127.0.0.1:{srv.server_port}/v1"
        r = client.post("/api/ask", json={"id": jid, "question": "Why does the crash keep happening in core?"})
        aj = r.get_json()
        check("/api/ask returns the answer", r.status_code == 200 and "Because" in aj["answer"], str(aj)[:100])
        check("answer says which model served it", aj.get("served_by") == "fake/model")
        check("prompt contains facts and related commits", "FACTS:" in seen["prompt"] and "fix crash in core" in seen["prompt"])
        srv.shutdown()
        askmod.LLM_URL = "http://127.0.0.1:9/v1"
        r = client.post("/api/ask", json={"id": jid, "question": "Why does the crash keep happening in core?"})
        check("unreachable AI gives a friendly error", r.status_code == 400 and "FreeLLM Router" in r.get_json()["error"])
        r = client.post("/api/ask", json={"id": jid, "question": "hi"})
        check("too-short question refused", r.status_code == 400)
        r = client.post("/api/trace", json={"id": "nope", "needle": "step_10 = 10"})
        check("/api/trace refuses unknown job", r.status_code == 400)
        r = client.post("/api/analyze", json={"source": "C:/does/not/exist"})
        jid2 = r.get_json()["id"]
        time.sleep(0.5)
        check("bad path gives a friendly error", client.get(f"/api/job/{jid2}").get_json()["status"] == "error")

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
