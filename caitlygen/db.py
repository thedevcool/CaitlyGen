"""Tiny SQLite store for jobs and the spend ledger."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import settings

_lock = threading.Lock()
_DB = settings.data_dir / "caitlygen.sqlite3"

# Job lifecycle:
# new -> scripting -> review -> queued -> rendering -> done
#                                   any step can go -> failed
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    status TEXT NOT NULL,
    mode TEXT NOT NULL,            -- 'video' (digital twin) or 'photo'
    brief TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}', -- JSON: inputs, script, outputs
    error TEXT NOT NULL DEFAULT '',
    estimate_usd REAL NOT NULL DEFAULT 0,
    spent_usd REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS images (        -- the image studio gallery
    id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    status TEXT NOT NULL,          -- pending, done, failed
    kind TEXT NOT NULL,            -- presenter, scene, clean, free, upload
    prompt TEXT NOT NULL DEFAULT '',
    refs TEXT NOT NULL DEFAULT '[]',
    opts TEXT NOT NULL DEFAULT '{}',
    path TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credits (       -- money you prepaid (top-ups)
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    usd REAL NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    month TEXT NOT NULL,
    job_id TEXT NOT NULL,
    step TEXT NOT NULL,
    usd REAL NOT NULL
);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


with _conn() as _c:
    _c.executescript(SCHEMA)
    if "stage" not in {r[1] for r in _c.execute("PRAGMA table_info(jobs)")}:
        _c.execute("ALTER TABLE jobs ADD COLUMN stage TEXT NOT NULL DEFAULT ''")  # live progress label
    if "project_id" not in {r[1] for r in _c.execute("PRAGMA table_info(jobs)")}:
        _c.execute("ALTER TABLE jobs ADD COLUMN project_id TEXT NOT NULL DEFAULT ''")  # '' = Unsorted
    _c.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, created REAL NOT NULL, name TEXT NOT NULL)")
    # Free library: photos and videos saved from free sites (Pexels, Pixabay, Openverse), ready for the editor.
    _c.execute("CREATE TABLE IF NOT EXISTS stock (id TEXT PRIMARY KEY, created REAL NOT NULL, ref TEXT NOT NULL UNIQUE, "
               "kind TEXT NOT NULL, data TEXT NOT NULL)")
    # What happened to each video, in order: read by Umi AI (get_updates) and sent to its webhook.
    _c.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, "
               "video_id TEXT NOT NULL, type TEXT NOT NULL)")
    # Two pots of prepaid credit: 'fal' (voice, lips, images, music) and 'anthropic' (scripts, research,
    # Director, learning). Older installs had one shared pot: its top-ups become the fal.ai pot, and
    # past spending is sorted into the pot that paid for it.
    if "pot" not in {r[1] for r in _c.execute("PRAGMA table_info(credits)")}:
        _c.execute("ALTER TABLE credits ADD COLUMN pot TEXT NOT NULL DEFAULT 'fal'")
    if "pot" not in {r[1] for r in _c.execute("PRAGMA table_info(ledger)")}:
        _c.execute("ALTER TABLE ledger ADD COLUMN pot TEXT NOT NULL DEFAULT 'fal'")
        _c.execute("UPDATE ledger SET pot='anthropic' WHERE step IN ('script','research','learn','director')")


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    d["data"] = json.loads(d["data"])
    return d


def create_job(mode: str, brief: str, data: dict[str, Any], status: str = "new") -> str:
    job_id = uuid.uuid4().hex[:12]
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO jobs (id, created, status, mode, brief, data) VALUES (?,?,?,?,?,?)",
            (job_id, time.time(), status, mode, brief, json.dumps(data)),
        )
    return job_id


def get_job(job_id: str) -> dict[str, Any] | None:
    with _conn() as c:
        return _row(c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone())


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    return [_row(r) for r in rows]  # type: ignore[misc]


STATUS_EVENTS = {"review": "script_ready", "done": "rendered", "failed": "failed"}


def update_job(job_id: str, **fields: Any) -> None:
    if "data" in fields:
        fields["data"] = json.dumps(fields["data"])
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        before = c.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone() if "status" in fields else None
        c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
    status = fields.get("status")
    if (status in STATUS_EVENTS and before is not None and before["status"] != status
            and before["status"] != "uploading" and fields.get("error") != "Upload rejected"):
        add_event(job_id, STATUS_EVENTS[status])


# ------------------------------------------------------------------ events (for Umi AI)
event_hooks: list = []  # called with each new event (the webhook sender registers here)


def add_event(video_id: str, type_: str) -> dict[str, Any]:
    with _lock, _conn() as c:
        cur = c.execute("INSERT INTO events (at, video_id, type) VALUES (?,?,?)", (time.time(), video_id, type_))
        ev = {"id": int(cur.lastrowid), "at": time.time(), "video_id": video_id, "type": type_}
    for hook in list(event_hooks):
        try:
            hook(ev)
        except Exception:  # a hook must never break the caller
            pass
    return ev


def events_after(after_id: int, limit: int = 100) -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)).fetchall()
    return [dict(r) for r in rows]


def recent_events(limit: int = 50) -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in reversed(rows)]


def claim_next(status_from: str, status_to: str) -> dict[str, Any] | None:
    """Atomically move the oldest job in one status to another and return it."""
    with _lock, _conn() as c:
        r = c.execute(
            "SELECT id FROM jobs WHERE status=? ORDER BY created LIMIT 1", (status_from,)
        ).fetchone()
        if r is None:
            return None
        c.execute("UPDATE jobs SET status=? WHERE id=?", (status_to, r["id"]))
    return get_job(r["id"])


def record_spend(job_id: str, step: str, usd: float, pot: str = "fal") -> None:
    if usd <= 0:
        return
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO ledger (at, month, job_id, step, usd, pot) VALUES (?,?,?,?,?,?)",
            (time.time(), _month(), job_id, step, usd, pot),
        )
        c.execute("UPDATE jobs SET spent_usd = spent_usd + ? WHERE id=?", (usd, job_id))


def month_spend() -> float:
    with _conn() as c:
        r = c.execute("SELECT COALESCE(SUM(usd),0) s FROM ledger WHERE month=?", (_month(),)).fetchone()
    return float(r["s"])


def total_spent(pot: str | None = None) -> float:
    with _conn() as c:
        if pot is None:
            return float(c.execute("SELECT COALESCE(SUM(usd),0) s FROM ledger").fetchone()["s"])
        return float(c.execute("SELECT COALESCE(SUM(usd),0) s FROM ledger WHERE pot=?", (pot,)).fetchone()["s"])


def total_credit(pot: str | None = None) -> float:
    with _conn() as c:
        if pot is None:
            return float(c.execute("SELECT COALESCE(SUM(usd),0) s FROM credits").fetchone()["s"])
        return float(c.execute("SELECT COALESCE(SUM(usd),0) s FROM credits WHERE pot=?", (pot,)).fetchone()["s"])


def has_credits(pot: str | None = None) -> bool:
    with _conn() as c:
        if pot is None:
            return c.execute("SELECT 1 FROM credits LIMIT 1").fetchone() is not None
        return c.execute("SELECT 1 FROM credits WHERE pot=? LIMIT 1", (pot,)).fetchone() is not None


def add_credit(usd: float, note: str = "", pot: str = "fal") -> None:
    with _lock, _conn() as c:
        c.execute("INSERT INTO credits (at, usd, note, pot) VALUES (?,?,?,?)", (time.time(), usd, note, pot))


def credit_history(limit: int = 20) -> list[dict[str, Any]]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM credits ORDER BY at DESC LIMIT ?", (limit,))]


def spend_history(limit: int = 40) -> list[dict[str, Any]]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM ledger ORDER BY at DESC LIMIT ?", (limit,))]


# ------------------------------------------------------------------ image gallery
def _img(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    d["refs"], d["opts"] = json.loads(d["refs"]), json.loads(d["opts"])
    return d


def create_image(kind: str, prompt: str, refs: list[str], opts: dict[str, Any], status: str = "pending",
                 path: str = "") -> str:
    image_id = uuid.uuid4().hex[:12]
    with _lock, _conn() as c:
        c.execute("INSERT INTO images (id, created, status, kind, prompt, refs, opts, path) VALUES (?,?,?,?,?,?,?,?)",
                  (image_id, time.time(), status, kind, prompt, json.dumps(refs), json.dumps(opts), path))
    return image_id


def get_image(image_id: str) -> dict[str, Any] | None:
    with _conn() as c:
        return _img(c.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone())


def list_images(limit: int = 120, status: str | None = None) -> list[dict[str, Any]]:
    q, args = "SELECT * FROM images", []
    if status:
        q, args = q + " WHERE status=?", [status]
    with _conn() as c:
        rows = c.execute(q + " ORDER BY created DESC LIMIT ?", (*args, limit)).fetchall()
    return [_img(r) for r in rows]  # type: ignore[misc]


def update_image(image_id: str, **fields: Any) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        c.execute(f"UPDATE images SET {cols} WHERE id=?", (*fields.values(), image_id))


def delete_image(image_id: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM images WHERE id=?", (image_id,))


# ------------------------------------------------------------------ free library (stock photos and videos)
def add_stock(asset: dict[str, Any]) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO stock (id, created, ref, kind, data) VALUES (?,?,?,?,?)",
                  (asset["id"], asset["created"], asset["ref"], asset["kind"], json.dumps(asset)))


def _stock(r: sqlite3.Row | None) -> dict[str, Any] | None:
    return json.loads(r["data"]) if r else None


def get_stock(asset_id: str) -> dict[str, Any] | None:
    with _conn() as c:
        return _stock(c.execute("SELECT data FROM stock WHERE id=?", (asset_id,)).fetchone())


def get_stock_by_ref(ref: str) -> dict[str, Any] | None:
    with _conn() as c:
        return _stock(c.execute("SELECT data FROM stock WHERE ref=?", (ref,)).fetchone())


def list_stock(limit: int = 200, kind: str | None = None) -> list[dict[str, Any]]:
    q, args = "SELECT data FROM stock", []
    if kind:
        q, args = q + " WHERE kind=?", [kind]
    with _conn() as c:
        return [_stock(r) for r in c.execute(q + " ORDER BY created DESC LIMIT ?", (*args, limit)).fetchall()]  # type: ignore[misc]


def delete_stock(asset_id: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM stock WHERE id=?", (asset_id,))


# ------------------------------------------------------------------ small key/value store (learning playbook)
def get_kv(key: str, default: Any = None) -> Any:
    with _conn() as c:
        r = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_kv(key: str, value: Any) -> None:
    with _lock, _conn() as c:
        c.execute("INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))



# ------------------------------------------------------------------ projects
def create_project(name: str) -> str:
    pid = uuid.uuid4().hex[:10]
    with _lock, _conn() as c:
        c.execute("INSERT INTO projects (id, created, name) VALUES (?,?,?)", (pid, time.time(), name.strip()[:60] or "Untitled"))
    return pid


def get_project(pid: str) -> dict[str, Any] | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    return dict(r) if r else None


def find_project(name: str) -> dict[str, Any] | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM projects WHERE lower(name)=lower(?)", (name.strip(),)).fetchone()
    return dict(r) if r else None


def list_projects() -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("""SELECT p.*, COUNT(j.id) AS videos, MAX(j.created) AS last
                            FROM projects p LEFT JOIN jobs j ON j.project_id = p.id
                            GROUP BY p.id ORDER BY COALESCE(MAX(j.created), p.created) DESC""").fetchall()
    return [dict(r) for r in rows]


def rename_project(pid: str, name: str) -> None:
    with _lock, _conn() as c:
        c.execute("UPDATE projects SET name=? WHERE id=?", (name.strip()[:60] or "Untitled", pid))


def delete_project_row(pid: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM projects WHERE id=?", (pid,))


def jobs_in_project(pid: str) -> list[dict[str, Any]]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM jobs WHERE project_id=? AND status != 'uploading' ORDER BY created DESC",
                         (pid,)).fetchall()
    return [_row(r) for r in rows]  # type: ignore[misc]


def delete_job_row(job_id: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM jobs WHERE id=?", (job_id,))
