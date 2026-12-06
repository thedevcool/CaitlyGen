"""Background worker: one thread, one job at a time (keeps spend predictable)."""
from __future__ import annotations

import logging
import threading
import time
import traceback

from . import costs, db, notify
from .pipeline import steps

log = logging.getLogger("caitlygen.worker")


def explain(phase: str, e: Exception) -> str:
    """What went wrong, in plain words, followed by the technical detail (shown folded away)."""
    raw = str(e)
    low = raw.lower()
    if isinstance(e, costs.BudgetExceeded):
        friendly = raw
    elif isinstance(e, ValueError) and "'loc'" not in raw:
        friendly = raw  # our own checks already speak plainly (e.g. "the voice-over runs 52s; the limit is 45s")
    elif "timed out" in low or "timeout" in low or "temporarily" in low or "502" in raw or "503" in raw or "connection" in low:
        friendly = (f"{phase} stopped because a video service didn't answer in time. That's usually brief: tap "
                    "Render again in a minute. Finished parts are kept, so you won't pay for them twice.")
    elif "content" in low and ("policy" in low or "safety" in low or "flagged" in low):
        friendly = (f"{phase} stopped: a service refused a picture or line as against its content rules. "
                    "Try a different photo or reword the script.")
    else:
        friendly = (f"{phase} hit a snag with one of the video services. You weren't charged for the step that "
                    "failed. Tap Render again; if it keeps happening, ask Umi and share the details below.")
    return f"{friendly}\n\nDetails: {phase}: {raw[:800]}"


def _transient(e: Exception) -> bool:
    if isinstance(e, (costs.BudgetExceeded, ValueError)):
        return False
    low = str(e).lower()
    return not ("content" in low and ("policy" in low or "safety" in low))


def _run(job: dict, fn, phase: str) -> None:
    for attempt in range(2):
        try:
            fn(job if attempt == 0 else (db.get_job(job["id"]) or job))
            return
        except Exception as e:  # report every failure on the job page and by email
            log.error("Job %s failed in %s (attempt %d):\n%s", job["id"], phase, attempt + 1, traceback.format_exc())
            if attempt == 0 and phase == "Rendering" and _transient(e):
                # one quiet retry: finished pieces are cached, so nothing is paid for twice
                time.sleep(15)
                continue
            msg = explain(phase, e)
            db.update_job(job["id"], status="failed", error=msg)
            notify.send("CaitlyGen: a job failed",
                        f"{msg}\n\n{notify.job_link(job['id'])}\n\nCredit left: {costs.balance_text()}")
            return


def tick() -> bool:
    """Process one waiting job. Returns True if it did any work."""
    if job := db.claim_next("new", "scripting"):
        _run(job, steps.prepare, "Writing the script")
        return True
    if job := db.claim_next("queued", "rendering"):
        _run(job, steps.render, "Rendering")
        return True
    return False


def _loop(stop: threading.Event) -> None:
    while not stop.is_set():
        if not tick():
            stop.wait(2)


def start() -> threading.Event:
    # Jobs interrupted by a restart go back in line.
    for j in db.list_jobs(500):
        if j["status"] == "scripting":
            db.update_job(j["id"], status="new")
        elif j["status"] == "rendering":
            db.update_job(j["id"], status="queued")
    costs.ensure_wallet()
    stop = threading.Event()
    threading.Thread(target=_loop, args=(stop,), daemon=True, name="caitlygen-worker").start()
    return stop


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    start()
    while True:
        time.sleep(3600)
