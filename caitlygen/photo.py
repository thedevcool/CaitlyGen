"""Photo jobs for Umi AI: background removal and upscaling with free local models.

Kind to a small shared server: one job at a time, each in its own short-lived process (so its memory
is given back), started only when enough RAM is free and no video is being written or rendered.
Photos and results are kept 24 hours, then deleted; they are never sent anywhere else.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from io import BytesIO
from pathlib import Path

from . import db
from .config import settings

log = logging.getLogger("caitlygen.photo")

OPS = ("restore_faces", "upscale", "remove_background")  # applied in this order
NEED_MB = {"remove_background": 900, "upscale": 350}      # free RAM needed before a job starts
MIN_FREE_MB = int(os.getenv("CG_PHOTO_MIN_FREE_MB", "0"))  # override the above (0 = use them)
MAX_BYTES = 15 << 20
MAX_PIXELS = 24_000_000
KEEP_SECONDS = 24 * 3600
WAIT_FOR_ROOM = 15 * 60
SYNC_WAIT = 20
ROOT = Path(__file__).resolve().parent.parent

_q: "queue.Queue[str]" = queue.Queue()
_started = threading.Event()
_lock = threading.Lock()


class PhotoError(ValueError):
    pass


def photos_dir() -> Path:
    return settings.data_dir / "photos"


def models_dir() -> Path:
    return settings.data_dir / "models"


def _meta_path(job_id: str) -> Path:
    if not re.fullmatch(r"ph_[0-9a-f]{12}", job_id or ""):
        raise PhotoError("That isn't a photo job id from edit_photo.")
    return photos_dir() / job_id / "job.json"


def load(job_id: str) -> dict:
    p = _meta_path(job_id)
    if not p.exists():
        raise PhotoError("No such photo job (results are kept for 24 hours).")
    return json.loads(p.read_text())


def _save(meta: dict) -> None:
    p = _meta_path(meta["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(meta))
    tmp.replace(p)


def cleanup() -> None:
    root = photos_dir()
    if not root.exists():
        return
    for d in root.iterdir():
        try:
            if d.is_dir() and time.time() - d.stat().st_mtime > KEEP_SECONDS:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _free_mb() -> int:
    from .apprentice import free_ram_mb
    return free_ram_mb()


def _video_busy() -> bool:
    return any(j["status"] in ("scripting", "rendering") for j in db.list_jobs(30))


def _room_for(ops: list[str]) -> bool:
    if settings.mock:
        return True
    need = MIN_FREE_MB or max(NEED_MB.get(o, 0) for o in ops)
    return _free_mb() >= need and not _video_busy()


def _run(job_id: str) -> None:
    meta = load(job_id)
    d = photos_dir() / job_id
    waited = 0
    while not _room_for(meta["ops"]):
        if waited >= WAIT_FOR_ROOM:
            meta.update(status="failed", error="The server stayed busy (videos rendering or memory low). Try again later.")
            _save(meta)
            return
        time.sleep(10)
        waited += 10
    meta["status"] = "working"
    meta["started"] = time.time()
    _save(meta)
    spec = {"input": meta["input"], "output": str(d / f"result.{meta['ext']}"), "preview": str(d / "preview.png"),
            "ops": meta["ops"], "scale": meta["scale"], "background": meta["background"], "format": meta["format"],
            "models_dir": str(models_dir()), "mock": settings.mock}
    nice = ["nice", "-n", "15"] if shutil.which("nice") else []
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    try:
        p = subprocess.run([*nice, sys.executable, "-m", "caitlygen.photo_engine", json.dumps(spec)], cwd=str(ROOT),
                           capture_output=True, text=True, timeout=600, env=env)
        out = json.loads((p.stdout.strip().splitlines() or ["{}"])[-1])
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": "It took too long (over 10 minutes). Try a smaller photo or 2x."}
    except (ValueError, OSError) as e:
        out = {"ok": False, "error": f"The photo tool didn't run: {str(e)[:120]}"}
    if out.get("ok"):
        meta.update(status="done", finished=time.time(), **{k: out[k] for k in ("ops_applied", "width", "height", "bytes", "seconds")},
                    notes=meta.get("notes", []) + out.get("notes", []))
    else:
        log.warning("Photo job %s failed: %s", job_id, out.get("error") or p.stderr[-300:])
        meta.update(status="failed", error=out.get("error") or "The photo tool failed.")
    _save(meta)


def _loop() -> None:
    while True:
        job_id = _q.get()
        try:
            _run(job_id)
        except Exception:
            log.exception("Photo job %s crashed", job_id)
            try:
                meta = load(job_id)
                meta.update(status="failed", error="Something went wrong with this photo.")
                _save(meta)
            except Exception:
                pass
        cleanup()


def _ensure_worker() -> None:
    with _lock:
        if not _started.is_set():
            threading.Thread(target=_loop, daemon=True, name="caitlygen-photo").start()
            _started.set()


def submit(raw: bytes, ops: list[str], scale: int = 2, background: str = "transparent", fmt: str = "",
           face_strength: float = 0.5, idempotency_key: str = "") -> dict:
    """Validate and queue a photo job; wait up to SYNC_WAIT seconds for it."""
    if idempotency_key:
        known = db.get_kv(f"photo_idem:{idempotency_key[:120]}")
        if known:
            try:
                return wait(known, SYNC_WAIT)
            except PhotoError:
                pass
    ops = [o for o in OPS if o in set(ops or [])]
    unknown = set(ops or []) - set(OPS)
    if unknown or not ops:
        raise PhotoError('ops must include at least one of "remove_background", "upscale", "restore_faces".')
    if ops == ["restore_faces"]:
        raise PhotoError("Face restoration isn't available on this server yet (not enough memory). "
                         "Background removal and upscaling are.")
    if scale not in (2, 4):
        raise PhotoError("scale must be 2 or 4.")
    bg = (background or "transparent").strip().lower()
    if bg not in ("transparent", "white") and not re.fullmatch(r"#[0-9a-f]{6}", bg):
        raise PhotoError('background must be "transparent", "white" or a hex colour like "#f6f1e8".')
    transparent = "remove_background" in ops and bg == "transparent"
    fmt = (fmt or ("png" if transparent else "webp")).lower().replace("jpg", "jpeg")
    if fmt not in ("png", "webp", "jpeg"):
        raise PhotoError('format must be "png", "webp" or "jpeg".')
    if len(raw) > MAX_BYTES:
        raise PhotoError("That photo is too large (over 15 MB).")
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(BytesIO(raw)) as im:
            w, h, kind = im.width, im.height, (im.format or "").lower()
    except (UnidentifiedImageError, OSError):
        raise PhotoError("That file isn't a JPEG, PNG or WebP photo I can read.")
    if kind not in ("jpeg", "png", "webp", "mpo"):
        raise PhotoError(f"Photos must be JPEG, PNG or WebP (this one is {kind or 'unknown'}).")
    if w * h > MAX_PIXELS:
        raise PhotoError(f"That photo is {w * h / 1e6:.0f} megapixels; the limit is 24.")
    cleanup()
    job_id = "ph_" + uuid.uuid4().hex[:12]
    d = photos_dir() / job_id
    d.mkdir(parents=True, exist_ok=True)
    src = d / f"input.{'jpg' if kind in ('jpeg', 'mpo') else kind}"
    src.write_bytes(raw)
    notes = []
    if "restore_faces" in ops:
        ops = [o for o in ops if o != "restore_faces"]
        notes.append("Face restoration isn't available on this server yet (not enough memory), so it was skipped.")
    meta = {"id": job_id, "status": "queued", "created": time.time(), "ops": ops, "scale": scale, "background": bg,
            "format": fmt, "ext": "jpg" if fmt == "jpeg" else fmt, "face_strength": face_strength, "input": str(src),
            "source": {"width": w, "height": h}, "notes": notes}
    _save(meta)
    if idempotency_key:
        db.set_kv(f"photo_idem:{idempotency_key[:120]}", job_id)
    _ensure_worker()
    _q.put(job_id)
    return wait(job_id, SYNC_WAIT)


def wait(job_id: str, seconds: float) -> dict:
    end = time.time() + seconds
    meta = load(job_id)
    while meta["status"] in ("queued", "working") and time.time() < end:
        time.sleep(0.5)
        meta = load(job_id)
    return meta


def result_file(job_id: str) -> Path | None:
    try:
        meta = load(job_id)
    except PhotoError:
        return None
    f = photos_dir() / job_id / f"result.{meta['ext']}"
    return f if meta["status"] == "done" and f.exists() else None


def preview_bytes(job_id: str) -> bytes | None:
    f = photos_dir() / job_id / "preview.png"
    return f.read_bytes() if f.exists() else None


MIME = {"png": "image/png", "webp": "image/webp", "jpeg": "image/jpeg"}
