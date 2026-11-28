"""Self-learning: CaitlyGen gets better at writing *your* scripts the more you use it.

It learns from two kinds of evidence:
  1. Your edits: the difference between the draft it wrote and the script you approved.
  2. Your results: a thumbs up or down, a note, and how the video did after posting.

These are distilled into a short playbook of lessons, which you can read, edit and switch
off on the Learning page. New scripts are written with the playbook plus your best-rated
past scripts as examples. Nothing is retrained: it is memory, applied every time.
"""
from __future__ import annotations

import logging
import math
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import costs, db
from .config import settings
from .providers import llm

log = logging.getLogger("caitlygen.learning")
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caitlygen-learning")  # one at a time: no races
KEY = "playbook"
MAX_LESSONS = 15
MAX_EVENTS = 40


# ------------------------------------------------------------------ storage
def load() -> dict:
    pb = db.get_kv(KEY) or {}
    pb.setdefault("enabled", True)
    pb.setdefault("lessons", [])
    pb.setdefault("events", [])
    return pb


def save(pb: dict) -> None:
    pb["events"] = pb["events"][:MAX_EVENTS]
    db.set_kv(KEY, pb)


def _lesson(text: str, source: str, evidence: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:8], "text": text.strip()[:200], "evidence": evidence.strip()[:120],
            "source": source, "created": time.time()}


def add_rule(text: str) -> None:
    pb = load()
    if text.strip():
        pb["lessons"].insert(0, _lesson(text, "you", "Added by you"))
    save(pb)


def edit_lesson(lesson_id: str, text: str) -> None:
    pb = load()
    for l in pb["lessons"]:
        if l["id"] == lesson_id:
            l["text"], l["source"] = text.strip()[:200], "you"  # your wording is never overwritten
    pb["lessons"] = [l for l in pb["lessons"] if l["text"]]
    save(pb)


def delete_lesson(lesson_id: str) -> None:
    pb = load()
    pb["lessons"] = [l for l in pb["lessons"] if l["id"] != lesson_id]
    save(pb)


def set_enabled(on: bool) -> None:
    pb = load()
    pb["enabled"] = on
    save(pb)


def reset() -> None:
    db.set_kv(KEY, {"enabled": True, "lessons": [], "events": []})


# ------------------------------------------------------------------ what the script writer sees
def score(job: dict) -> float:
    """How well a finished video went: your rating first, then real-world numbers."""
    fb = job["data"].get("feedback") or {}
    m = fb.get("metrics") or {}
    s = 2.0 * (fb.get("rating") or 0)
    s += 0.4 * math.log10(1 + max(0, m.get("views") or 0))
    s += 0.6 * math.log10(1 + max(0, m.get("likes") or 0))
    s += 1.5 * math.log10(1 + max(0, m.get("sales") or 0))
    return s


def best_examples(n: int = 2, exclude: str = "") -> list[dict]:
    done = [j for j in db.list_jobs(300) if j["status"] == "done" and j["id"] != exclude
            and j["data"].get("script") and (j["data"].get("feedback") or {}).get("rating", 0) >= 0]
    ranked = sorted((j for j in done if score(j) > 0), key=score, reverse=True)
    return ranked[:n]


def prompt_block(exclude_job: str = "") -> tuple[str, int]:
    """Text appended to the script brief, and how many lessons it carries."""
    pb = load()
    if not pb["enabled"]:
        return "", 0
    mine = [l["text"] for l in pb["lessons"] if l["source"] == "you"]
    learned = [l["text"] for l in pb["lessons"] if l["source"] != "you"]
    parts = []
    if mine:
        parts.append("The creator's own rules (always follow):\n" + "\n".join(f"- {t}" for t in mine))
    if learned:
        parts.append("What you have learned about this creator's taste from past edits and results "
                     "(follow unless the brief says otherwise):\n" + "\n".join(f"- {t}" for t in learned))
    examples = best_examples(exclude=exclude_job)
    if examples:
        lines = []
        for j in examples:
            say = " / ".join(s["say"] for s in j["data"]["script"]["segments"])
            lines.append(f'- "{j["data"]["script"].get("title", "")}": {say}')
        parts.append("Past scripts that did well for this creator. Match their voice and rhythm, not their content:\n"
                     + "\n".join(lines))
    return "\n\n".join(parts), len(mine) + len(learned)


# ------------------------------------------------------------------ evidence
def edit_evidence(draft: dict, final: dict) -> str:
    """Line-by-line difference between the AI draft and what you approved."""
    a = [(s["visual"], s["say"].strip()) for s in draft.get("segments", [])]
    b = [(s["visual"], s["say"].strip()) for s in final.get("segments", [])]
    if a == b:
        return ""
    out = ["The creator edited the AI draft before approving it."]
    before_says = {say for _, say in a}
    for i in range(max(len(a), len(b))):
        x = a[i] if i < len(a) else None
        y = b[i] if i < len(b) else None
        if x == y:
            continue
        if x and y:
            if x[1] != y[1]:
                out += [f"Line {i + 1}:", f"BEFORE: {x[1]}", f"AFTER: {y[1]}"]
            if x[0] != y[0]:
                out.append(f"Line {i + 1}: shot changed from {x[0]} to {y[0]}")
        elif x and x[1] not in {say for _, say in b}:
            out.append(f"REMOVED line: {x[1]}")
        elif y and y[1] not in before_says:
            out.append(f"ADDED line: {y[1]}")
    words_a = sum(len(s.split()) for _, s in a)
    words_b = sum(len(s.split()) for _, s in b)
    out.append(f"Length went from {words_a} to {words_b} words.")
    return "\n".join(out)


def feedback_evidence(job: dict) -> str:
    fb = job["data"].get("feedback") or {}
    m = fb.get("metrics") or {}
    script = job["data"].get("script") or {}
    rating = {1: "liked it", -1: "did not like it", 0: "gave no rating"}.get(fb.get("rating") or 0)
    lines = [f"Result for a finished video. The creator {rating}."]
    if fb.get("note"):
        lines.append(f"Their note: {fb['note']}")
    nums = ", ".join(f"{k}: {v}" for k, v in m.items() if v)
    if nums:
        lines.append(f"Performance after posting: {nums}.")
        others = [score(j) for j in db.list_jobs(200) if j["status"] == "done" and j["id"] != job["id"]
                  and (j["data"].get("feedback") or {}).get("metrics")]
        if others:
            better = sum(score(job) > s for s in others)
            lines.append(f"That beats {better} of {len(others)} other videos with numbers.")
    lines.append("The script was:")
    lines += [f"- [{s['visual']}] {s['say']}" for s in script.get("segments", [])]
    return "\n".join(lines)


# ------------------------------------------------------------------ the learning step
def _learn(job_id: str, kind: str, evidence: str = "") -> None:
    job = db.get_job(job_id)
    if not job:
        return
    if not evidence and kind != "edit":
        evidence = feedback_evidence(job)
    if not evidence:
        return
    pb = load()
    learned = [l for l in pb["lessons"] if l["source"] != "you"]
    mine = [l for l in pb["lessons"] if l["source"] == "you"]
    try:
        costs.check(settings.prices.learn_per_call, "Learning from this video")
        result = llm.learn(learned, [l["text"] for l in mine], evidence, MAX_LESSONS - len(mine))
        costs.charge(job_id, "learn", settings.prices.learn_per_call)
    except Exception as e:
        log.warning("Learning from %s (%s) skipped: %s", job_id, kind, e)
        return
    pb = load()  # re-read: you may have edited the playbook meanwhile
    mine = [l for l in pb["lessons"] if l["source"] == "you"]
    old = {l["text"]: l for l in pb["lessons"] if l["source"] != "you"}
    new_learned = [old.get(l.text) or _lesson(l.text, "learned", l.evidence) for l in result.lessons]
    pb["lessons"] = mine + new_learned
    pb["events"].insert(0, {"at": time.time(), "kind": kind, "job_id": job_id, "summary": result.summary})
    save(pb)
    fresh = db.get_job(job_id)
    if fresh:
        fresh["data"].setdefault("learned", []).append(kind)
        db.update_job(job_id, data=fresh["data"])


def enqueue(job_id: str, kind: str, evidence: str = "") -> None:
    _pool.submit(_learn, job_id, kind, evidence)


def wait_idle() -> None:
    """Block until queued learning has finished (used by tests)."""
    _pool.submit(lambda: None).result()


def stats() -> dict:
    pb = load()
    jobs = {e["job_id"] for e in pb["events"]}
    return {"lessons": len(pb["lessons"]), "videos": len(jobs), "events": len(pb["events"])}
