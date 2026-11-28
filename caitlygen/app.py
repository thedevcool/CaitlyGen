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

from . import costs, db, learning, worker
from .config import settings
from .pipeline import images, media
from .providers import fal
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
    images.resume_pending()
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
        "picked_me": request.query_params.get("me", ""),
        "picked_products": [i for i in request.query_params.get("products", "").split(",") if i][:MAX_PRODUCTS],
        "gallery": [i for i in db.list_images(60) if i["status"] == "done"],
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


def _gallery_file(image_id: str) -> Path:
    img = db.get_image(image_id.strip())
    if not img or img["status"] != "done" or not Path(img["path"]).exists():
        raise HTTPException(400, "A picked gallery image is missing or not finished yet.")
    return Path(img["path"])


@app.post("/jobs")
def create_job(
    avatar: UploadFile | None = File(default=None),
    avatar_image: str = Form(""),
    products: list[UploadFile] = File(default=[]),
    product_images: str = Form(""),
    narration: UploadFile | None = File(default=None),
    voice_sample: UploadFile | None = File(default=None),
    brief: str = Form(""),
    target_seconds: int = Form(30),
    captions: bool = Form(False),
    auto_approve: bool = Form(False),
    research: bool = Form(False),
    scenes: bool = Form(False),
):
    products = [p for p in products if _has_file(p)]
    picked = [i for i in product_images.split(",") if i.strip()]
    if len(products) + len(picked) > MAX_PRODUCTS:
        raise HTTPException(400, f"Use up to {MAX_PRODUCTS} product images.")
    if not _has_file(avatar) and not avatar_image.strip():
        raise HTTPException(400, "Add a video or photo of yourself, or pick a presenter from Images.")
    if not brief.strip() and not _has_file(narration):
        raise HTTPException(400, "Type a brief or record a voice note describing what you want.")
    target_seconds = max(10, min(target_seconds, settings.max_video_seconds))

    job_id = db.create_job("photo", brief, {}, status="uploading")
    d = job_dir(job_id) / "in"
    d.mkdir(exist_ok=True)
    try:
        if _has_file(avatar):
            av = _save(avatar, d / "avatar")
        else:
            src = _gallery_file(avatar_image)
            av = d / f"avatar{src.suffix}"
            shutil.copy(src, av)
        mode = "video" if media.is_video(av) else "photo"
        poster = av
        if mode == "video":
            poster = job_dir(job_id) / "presenter.jpg"
            media.run(["-ss", "0.5", "-i", str(av), "-frames:v", "1", "-vf", "scale=720:-2", str(poster)])
        product_paths: list[Path] = []
        for i, up in enumerate(products):
            saved = _save(up, d / f"product{i}")
            product_paths.append(saved)
            images.add_upload(saved)  # also keep it in the gallery for scenes and clean-ups
        for k, image_id in enumerate(picked):
            src = _gallery_file(image_id)
            dest = d / f"gallery{k}{src.suffix}"
            shutil.copy(src, dest)
            product_paths.append(dest)
        data = {
            "poster": str(poster),
            "avatar": str(av),
            "products": [str(x) for x in product_paths],
            "product_labels": ["real photo"] * len(products) + ["from your gallery"] * len(picked),
            "target_seconds": target_seconds,
            "captions": captions,
            "auto_approve": auto_approve,
            "research": research,
            "scenes": 2 if scenes and product_paths else 0,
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


# ------------------------------------------------------------------ image studio
@app.get("/images")
def images_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "images.html", {
        "images": db.list_images(), "presets": images.PRESETS, "prices": dataclasses.asdict(settings.prices),
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "images",
    })


@app.post("/images")
def images_create(
    kind: str = Form("free"),
    prompt: str = Form(""),
    quality: str = Form("best"),
    aspect: str = Form(""),
    count: int = Form(1),
    ref_ids: str = Form(""),
    ref_files: list[UploadFile] = File(default=[]),
):
    if kind not in images.PRESETS:
        raise HTTPException(400, "Unknown image type.")
    prompt = prompt.strip()[:800]
    refs = [str(_gallery_file(i)) for i in ref_ids.split(",") if i.strip()]
    for up in [f for f in ref_files if _has_file(f)]:
        refs.append(db.get_image(images.add_upload(_save(up, images.image_dir() / f"ref_{secrets.token_hex(4)}")))["path"])
    refs = refs[:4]
    if images.PRESETS[kind].get("needs_ref") and not refs:
        raise HTTPException(400, "Pick or upload a product photo for this one.")
    if not prompt:
        if kind in ("scene", "clean"):
            prompt = images.PRESETS[kind]["hint"]
        else:
            raise HTTPException(400, "Describe the image you want.")
    count = max(1, min(count, 4))
    opts = {"quality": "fast" if quality == "fast" else "best", "aspect": aspect if aspect in fal.ASPECTS else ""}
    for _ in range(count):
        images.submit(db.create_image(kind, prompt, refs, opts))
    return RedirectResponse("/images", status_code=303)


@app.get("/images/{image_id}.jpg")
def image_file(image_id: str):
    img = db.get_image(image_id)
    if not img or not img["path"] or not Path(img["path"]).exists():
        raise HTTPException(404)
    return FileResponse(img["path"], headers={"Cache-Control": "private, max-age=86400"})


@app.post("/images/{image_id}/delete")
def image_delete(image_id: str):
    img = db.get_image(image_id)
    if img:
        if img["path"]:
            Path(img["path"]).unlink(missing_ok=True)
        db.delete_image(image_id)
    return RedirectResponse("/images", status_code=303)


@app.get("/api/images")
def images_status(ids: str = ""):
    out = {}
    for i in ids.split(",")[:50]:
        if img := db.get_image(i):
            out[i] = {"status": img["status"], "error": img["error"]}
    return JSONResponse(out)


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
    if action == "approve" and data.get("draft_script"):
        # Learn from what you changed, then treat this version as the new baseline.
        evidence = learning.edit_evidence(data["draft_script"], data["script"])
        if evidence:
            learning.enqueue(job_id, "edit", evidence)
        data["draft_script"] = data["script"]
    db.update_job(job_id, data=data, estimate_usd=est["total"], status=status, error="")
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


def _count(v: str) -> int | None:
    v = v.strip().lower().replace(",", "")
    if not v:
        return None
    mult = 1000 if v.endswith("k") else 1_000_000 if v.endswith("m") else 1
    try:
        return max(0, int(float(v.rstrip("km")) * mult))
    except ValueError:
        raise HTTPException(400, "Use plain numbers for views, likes and sales (like 1200 or 1.2k).")


@app.post("/jobs/{job_id}/feedback")
def job_feedback(job_id: str, rating: int = Form(0), note: str = Form(""),
                 views: str = Form(""), likes: str = Form(""), sales: str = Form("")):
    """Your verdict and real-world numbers: the strongest signal CaitlyGen learns from."""
    job = _job_or_404(job_id)
    if job["status"] != "done":
        raise HTTPException(409, "Rate a video once it's finished.")
    data = job["data"]
    fb = data.setdefault("feedback", {})
    before = json.dumps(fb, sort_keys=True)
    if rating in (-1, 0, 1):
        fb["rating"] = rating or fb.get("rating", 0)
    if note.strip():
        fb["note"] = note.strip()[:500]
    metrics = {k: _count(v) for k, v in (("views", views), ("likes", likes), ("sales", sales))}
    fb["metrics"] = {**fb.get("metrics", {}), **{k: v for k, v in metrics.items() if v is not None}}
    db.update_job(job_id, data=data)
    if json.dumps(fb, sort_keys=True) != before:
        learning.enqueue(job_id, "feedback")
    return RedirectResponse(f"/jobs/{job_id}#feedback", status_code=303)


# ------------------------------------------------------------------ learning
@app.get("/learning")
def learning_page(request: Request):
    pb = learning.load()
    return TEMPLATES.TemplateResponse(request, "learning.html", {
        "pb": pb, "stats": learning.stats(), "examples": learning.best_examples(3), "score": learning.score,
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "learning",
        "price": settings.prices.learn_per_call,
    })


@app.post("/learning")
def learning_update(action: str = Form(...), lesson_id: str = Form(""), text: str = Form("")):
    if action == "add":
        learning.add_rule(text)
    elif action == "edit":
        learning.edit_lesson(lesson_id, text)
    elif action == "delete":
        learning.delete_lesson(lesson_id)
    elif action in ("on", "off"):
        learning.set_enabled(action == "on")
    elif action == "reset":
        learning.reset()
    else:
        raise HTTPException(400, "Unknown action.")
    return RedirectResponse("/learning", status_code=303)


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
