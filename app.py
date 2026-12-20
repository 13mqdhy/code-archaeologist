"""
app.py - Code-Archaeologist web app.   Run:  python app.py   then open http://127.0.0.1:5001
"""
from __future__ import annotations

import os
import threading
import uuid

from flask import Flask, jsonify, request, send_from_directory

from archaeologist import ask as askmod, coupling, forensics
from archaeologist.gitlog import GitError
from archaeologist.pipeline import analyze

ROOT = os.path.dirname(os.path.abspath(__file__))
REPOS = os.path.join(ROOT, "repos")
JOBS: dict[str, dict] = {}

app = Flask(__name__, static_folder=None)


@app.get("/")
def index():
    return send_from_directory(os.path.join(ROOT, "web"), "index.html")


def run_job(job_id: str, source: str) -> None:
    job = JOBS[job_id]
    try:
        job["result"] = analyze(source, REPOS, log=lambda m: job["log"].append(m), ctx=job["ctx"])
        job["status"] = "done"
    except GitError as exc:
        job["status"], job["error"] = "error", str(exc)
    except Exception as exc:  # show a readable message instead of a blank screen
        job["status"], job["error"] = "error", f"Something went wrong: {exc}"


@app.post("/api/analyze")
def start():
    source = str((request.get_json(silent=True) or {}).get("source", "")).strip()
    if not source:
        return jsonify({"error": "Paste a GitHub link or a folder path."}), 400
    job_id = uuid.uuid4().hex[:10]
    JOBS[job_id] = {"status": "running", "log": ["Starting the dig..."], "result": None, "error": None, "ctx": {}}
    threading.Thread(target=run_job, args=(job_id, source), daemon=True).start()
    return jsonify({"id": job_id})


@app.get("/api/job/<job_id>")
def job(job_id):
    j = JOBS.get(job_id)
    if not j:
        return jsonify({"error": "unknown job"}), 404
    return jsonify({"status": j["status"], "log": j["log"][-8:], "error": j["error"],
                    "result": j["result"] if j["status"] == "done" else None})


def repo_of(job_id: str) -> str:
    j = JOBS.get(job_id)
    if not j or j["status"] != "done":
        raise GitError("Analyse a repository first.")
    return j["result"]["repo"]


@app.post("/api/trace")
def trace():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(forensics.trace_code(repo_of(body.get("id", "")), str(body.get("needle", "")),
                                            bool(body.get("regex"))))
    except GitError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/api/file")
def file_info():
    body = request.get_json(silent=True) or {}
    try:
        repo = repo_of(body.get("id", ""))
        path = str(body.get("path", "")).strip().replace("\\", "/")
        idx = JOBS[body["id"]]["ctx"].get("coupling")
        comp = coupling.companions(idx, path) if idx else []
        return jsonify(forensics.file_biography(repo, path, comp))
    except GitError as exc:
        return jsonify({"error": str(exc)}), 400


@app.post("/api/ask")
def ask_repo():
    body = request.get_json(silent=True) or {}
    try:
        repo = repo_of(body.get("id", ""))
        return jsonify(askmod.ask(repo, JOBS[body["id"]]["result"], str(body.get("question", ""))))
    except GitError as exc:
        return jsonify({"error": str(exc)}), 400


if __name__ == "__main__":
    import webbrowser
    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:5001")).start()
    app.run(host="127.0.0.1", port=5001, threaded=True)
