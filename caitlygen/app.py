"""CaitlyGen web app: upload -> script review -> render -> email."""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import secrets
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import costs, db, worker
from .config import settings
from .pipeline import media
from .pipeline.steps import job_dir

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
MAX_UPLOAD_MB = 300
MAX_PRODUCTS = 6

_basic = HTTPBasic(auto_error=False)


def auth(creds: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    """Optional password (CG_PASSWORD). Set it before exposing CaitlyGen to the internet."""
    password = os.getenv("CG_PASSWORD")
    if not password:
        return
    if creds is None or not secrets.compare_digest(creds.password.encode(), password.encode()):
        raise HTTPException(401, "Password required", headers={"WWW-Authenticate": "Basic"})


@asynccontextmanager
async def lifespan(_: FastAPI):
    costs.ensure_wallet()
    stop = worker.start() if os.getenv("CG_NO_WORKER") != "1" else None
    yield
    if stop:
        stop.set()


app = FastAPI(title="CaitlyGen", lifespan=lifespan, dependencies=[Depends(auth)])
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


@app.exception_handler(StarletteHTTPException)
async def friendly_errors(request: Request, exc: StarletteHTTPException):
    """Show errors as a page in the browser, JSON to scripts."""
    if "text/html" in request.headers.get("accept", "") and exc.status_code != 401:
        return TEMPLATES.TemplateResponse(request, "error.html", {
            "message": exc.detail, "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock,
        }, status_code=exc.status_code)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


def _save(upload: UploadFile, dest: Path) -> Path:
    suffix = Path(upload.filename or "").suffix.lower()[:8] or ".bin"
    out = dest.with_suffix(suffix)
    size = 0
    with out.open("wb") as f:
        while chunk := upload.file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                raise HTTPException(413, f"{upload.filename} is over {MAX_UPLOAD_MB} MB.")
            f.write(chunk)
    try:
        media.probe(out)
    except media.MediaError:
        raise HTTPException(400, f"{upload.filename} is not a readable image, video or audio file.")
    return out


def _has_file(f: UploadFile | None) -> bool:
    return f is not None and bool(f.filename)


@app.get("/")
def index(request: Request):
    return TEMPLATES.TemplateResponse(request, "index.html", {
        "jobs": db.list_jobs(30),
        "remaining": costs.balance(),
        "credit": costs.credit(),
        "mock": settings.mock,
    })


@app.get("/wallet")
def wallet(request: Request):
    return TEMPLATES.TemplateResponse(request, "wallet.html", {
        "remaining": costs.balance(), "credit": costs.credit(), "spent": db.total_spent(),
        "topups": db.credit_history(), "charges": db.spend_history(), "mock": settings.mock,
    })


@app.post("/wallet")
def wallet_update(action: str = Form(...), usd: float = Form(...), note: str = Form("")):
    if not 0 <= usd <= 10_000:
        raise HTTPException(400, "Enter an amount between 0 and 10000.")
    if action == "topup":
        if usd <= 0:
            raise HTTPException(400, "Top-up must be more than $0.")
        db.add_credit(usd, note.strip()[:120] or "Top-up")
    elif action == "set":
        # Match the real balance on fal.ai + Anthropic: book the difference.
        diff = round(usd - costs.balance(), 4)
        if diff:
            db.add_credit(diff, "Balance corrected to match providers")
    else:
        raise HTTPException(400, "Unknown action.")
    return RedirectResponse("/wallet", status_code=303)


@app.post("/jobs")
def create_job(
    avatar: UploadFile = File(...),
    products: list[UploadFile] = File(default=[]),
    narration: UploadFile | None = File(default=None),
    voice_sample: UploadFile | None = File(default=None),
    brief: str = Form(""),
    target_seconds: int = Form(30),
    captions: bool = Form(False),
    auto_approve: bool = Form(False),
):
    products = [p for p in products if _has_file(p)][:MAX_PRODUCTS]
    if not brief.strip() and not _has_file(narration):
        raise HTTPException(400, "Type a brief or record a voice note describing what you want.")
    target_seconds = max(10, min(target_seconds, settings.max_video_seconds))

    job_id = db.create_job("photo", brief, {}, status="uploading")
    d = job_dir(job_id) / "in"
    d.mkdir(exist_ok=True)
    try:
        av = _save(avatar, d / "avatar")
        mode = "video" if media.is_video(av) else "photo"
        poster = av
        if mode == "video":
            poster = job_dir(job_id) / "presenter.jpg"
            media.run(["-ss", "0.5", "-i", str(av), "-frames:v", "1", "-vf", "scale=720:-2", str(poster)])
        data = {
            "poster": str(poster),
            "avatar": str(av),
            "products": [str(_save(p, d / f"product{i}")) for i, p in enumerate(products)],
            "target_seconds": target_seconds,
            "captions": captions,
            "auto_approve": auto_approve,
        }
        if _has_file(narration):
            data["narration"] = str(media.to_wav(_save(narration, d / "narration_src"), d / "narration.wav"))
        if _has_file(voice_sample):
            data["voice_ref"] = str(media.to_wav(_save(voice_sample, d / "voice_src"), d / "voice_ref.wav"))
    except HTTPException:
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
        db.update_job(job_id, status="failed", error="Upload rejected")
        raise
    db.update_job(job_id, mode=mode, data=data, status="new")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


def _job_or_404(job_id: str) -> dict:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404, "No such job")
    return job


@app.get("/jobs/{job_id}")
def job_page(request: Request, job_id: str):
    job = _job_or_404(job_id)
    est = costs.estimate_render(job["data"]["script"], job["mode"]) if job["data"].get("script") else None
    return TEMPLATES.TemplateResponse(request, "job.html", {
        "job": job, "estimate": est, "remaining": costs.balance(), "credit": costs.credit(),
        "n_products": len(job["data"].get("products", [])), "mock": settings.mock,
        "prices": dataclasses.asdict(settings.prices),
    })


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = _job_or_404(job_id)
    return JSONResponse({"status": job["status"], "stage": job.get("stage", ""), "error": job["error"],
                         "spent_usd": job["spent_usd"]})


@app.post("/jobs/{job_id}/script")
def save_script(job_id: str, script_json: str = Form(...), action: str = Form("approve")):
    job = _job_or_404(job_id)
    if job["status"] not in ("review", "failed", "done"):
        raise HTTPException(409, "This job is busy.")
    try:
        script = json.loads(script_json)
        segs = []
        for s in script["segments"]:
            visual = "product" if s.get("visual") == "product" else "avatar"
            segs.append({"visual": visual, "product_index": int(s.get("product_index") or 0),
                         "say": str(s.get("say", "")).strip()[:600]})
        script["segments"] = [s for s in segs if s["say"]]
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Could not read the edited script.")
    if not script["segments"]:
        raise HTTPException(400, "The script needs at least one line.")
    n = len(job["data"].get("products", []))
    for s in script["segments"]:
        if s["visual"] == "product" and not 0 <= s["product_index"] < n:
            s["visual"], s["product_index"] = "avatar", 0
    data = job["data"]
    data["script"] = {**data.get("script", {}), **script}
    est = costs.estimate_render(data["script"], job["mode"])
    status = "queued" if action == "approve" else "review"
    db.update_job(job_id, data=data, estimate_usd=est["total"], status=status, error="")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/rewrite")
def rewrite(job_id: str, brief: str = Form("")):
    job = _job_or_404(job_id)
    if job["status"] in ("scripting", "rendering", "queued"):
        raise HTTPException(409, "This job is busy.")
    db.update_job(job_id, brief=brief or job["brief"], status="new", error="")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.get("/media/{job_id}/{kind}")
def job_media(job_id: str, kind: str):
    """Poster (finished thumbnail or presenter frame) and product photos, for the studio UI."""
    job = _job_or_404(job_id)
    data, d = job["data"], job_dir(job_id)
    path: Path | None = None
    if kind == "poster":
        for candidate in (d / "thumb.jpg", data.get("poster"), None if job["mode"] == "video" else data.get("avatar")):
            if candidate and Path(candidate).exists():
                path = Path(candidate)
                break
    elif kind.startswith("product") and kind[7:].isdigit():
        products = data.get("products", [])
        i = int(kind[7:])
        if i < len(products):
            path = Path(products[i])
    if path is None or not path.exists():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@app.get("/files/{job_id}/{name}")
def job_file(job_id: str, name: str, download: bool = False):
    _job_or_404(job_id)
    if name not in ("final.mp4", "thumb.jpg"):
        raise HTTPException(404)
    path = job_dir(job_id) / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, filename=f"caitlygen-{job_id}.mp4" if download else None)
