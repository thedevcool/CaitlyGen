"""Background worker: one thread, one job at a time (keeps spend predictable)."""
from __future__ import annotations

import logging
import threading
import time
import traceback

from . import costs, db, notify
from .pipeline import steps

log = logging.getLogger("caitlygen.worker")


def _run(job: dict, fn, phase: str) -> None:
    try:
        fn(job)
    except Exception as e:  # report every failure on the job page and by email
        log.error("Job %s failed in %s:\n%s", job["id"], phase, traceback.format_exc())
        db.update_job(job["id"], status="failed", error=f"{phase}: {e}")
        notify.send("CaitlyGen: a job failed",
                    f"{phase} failed: {e}\n{notify.job_link(job['id'])}\n\n"
                    f"Credit left: ${costs.balance():.2f}")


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
