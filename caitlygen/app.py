"""CaitlyGen web app: upload -> script review -> render -> email."""
from __future__ import annotations

import dataclasses

import anyio
import json
import re
import logging
import os
import secrets
import shutil
import time
import uuid
from urllib.parse import quote
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.routing import Route
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import apprentice, costs, db, learning, music, social, stock, umi, vault, worker
from .config import settings
from .pipeline import edit, images, media
from .providers import assistant, fal, llm
from .pipeline.steps import job_dir

log = logging.getLogger("caitlygen.app")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
TEMPLATES.env.globals.update(pots_text=lambda: costs.balance_text(), low_pots=lambda: costs.low_pots())
TEMPLATES.env.globals["gift"] = {"to": settings.gift_to.strip(), "from": settings.gift_from.strip(),
                                 "message": settings.gift_message.strip() or "I made you something. I hope it makes every launch a little easier and a lot more fun."}
MAX_UPLOAD_MB = 300
MAX_PRODUCTS = 6

_basic = HTTPBasic(auto_error=False)
AUTH_COOKIE = "cg_auth"
AUTH_DAYS = 180
OPEN_PATHS = ("/login", "/logout", "/manifest.webmanifest", "/sw.js", "/offline", "/privacy", "/terms", "/data-deletion")
OPEN_PREFIXES = ("/share/",)  # signed, expiring links for Umi AI (checked in the route)


def _auth_token(password: str) -> str:
    """Cookie value: an HMAC of the password, so changing CG_PASSWORD signs everyone out."""
    import hashlib
    import hmac

    return hmac.new(password.encode(), b"caitlygen-session-v1", hashlib.sha256).hexdigest()


def auth(request: Request, creds: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    """Optional password (CG_PASSWORD). Set it before exposing CaitlyGen to the internet.

    Browsers and the home-screen app sign in once on /login and stay signed in (cookie);
    scripts can still send the password with HTTP Basic auth.
    """
    password = os.getenv("CG_PASSWORD")
    if not password or request.url.path in OPEN_PATHS or request.url.path.startswith(OPEN_PREFIXES):
        return
    cookie = request.cookies.get(AUTH_COOKIE, "")
    if cookie and secrets.compare_digest(cookie, _auth_token(password)):
        return
    if creds is not None and secrets.compare_digest(creds.password.encode(), password.encode()):
        return
    raise HTTPException(401, "Please sign in.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    costs.ensure_wallet()
    images.resume_pending()
    stop = worker.start() if os.getenv("CG_NO_WORKER") != "1" else None
    async with MCP_SERVER.session_manager.run():  # the Umi AI connection (/mcp)
        yield
    if stop:
        stop.set()


MCP_SERVER, MCP_HANDLER = umi.build_mcp()
app = FastAPI(title="CaitlyGen", lifespan=lifespan, dependencies=[Depends(auth)])


@app.middleware("http")
async def log_slow_pages(request: Request, call_next):
    """Note any page that takes over a second, so slowness on a busy server can be found."""
    t0 = time.monotonic()
    response = await call_next(request)
    took = time.monotonic() - t0
    if took > 1.0 and request.method == "GET" and not request.url.path.startswith(("/files/", "/share/", "/static/", "/media/")):
        log.warning("Slow page: %s took %.1fs", request.url.path, took)
    return response


# /mcp has its own bearer-token check (Umi AI), separate from the password sign-in
app.router.routes.append(Route("/mcp", endpoint=MCP_HANDLER, methods=["GET", "POST", "DELETE"]))
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


@app.exception_handler(StarletteHTTPException)
async def friendly_errors(request: Request, exc: StarletteHTTPException):
    """Show errors as a page in the browser, JSON to scripts."""
    if exc.status_code == 401 and "text/html" in request.headers.get("accept", ""):
        nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?next={quote(nxt)}", status_code=303)
    if "text/html" in request.headers.get("accept", "") and exc.status_code != 401:
        return TEMPLATES.TemplateResponse(request, "error.html", {
            "message": exc.detail, "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock,
        }, status_code=exc.status_code)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


# ------------------------------------------------------------------ sign-in and the installable app
STATIC = Path(__file__).parent / "static"


def _safe_next(nxt: str) -> str:
    return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"


@app.get("/login")
def login_page(request: Request, next: str = "/", error: str = ""):
    if not os.getenv("CG_PASSWORD"):
        return RedirectResponse(_safe_next(next), status_code=303)
    return TEMPLATES.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": error})


@app.post("/login")
def login(request: Request, password: str = Form(""), next: str = Form("/")):
    real = os.getenv("CG_PASSWORD") or ""
    if not real or not secrets.compare_digest(password.encode(), real.encode()):
        time.sleep(0.6)  # slow down guessing
        return RedirectResponse(f"/login?error=1&next={quote(_safe_next(next))}", status_code=303)
    resp = RedirectResponse(_safe_next(next), status_code=303)
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(AUTH_COOKIE, _auth_token(real), max_age=AUTH_DAYS * 86400, httponly=True, samesite="lax", secure=https)
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(AUTH_COOKIE)
    return resp


@app.get("/api/ready")
def ready():
    """What the opening screen checks before it shows the app: is everything running?

    Each check is 'ok', 'warn' (works, but something isn't set up) or 'bad' (a part that videos need
    isn't running). Fast and free: no paid calls, nothing leaves the server.
    """
    import threading

    checks = []

    def add(key: str, label: str, level: str, note: str = "") -> None:
        checks.append({"key": key, "label": label, "level": level, "note": note})

    add("studio", "Studio", "ok")
    if os.getenv("CG_NO_WORKER") == "1":
        add("engine", "Video engine", "ok", "runs as its own process")
    elif any(t.name == "caitlygen-worker" and t.is_alive() for t in threading.enumerate()):
        add("engine", "Video engine", "ok")
    else:
        add("engine", "Video engine", "bad", "isn't running; restart CaitlyGen")
    if shutil.which("ffmpeg"):
        add("tools", "Editing tools", "ok")
    else:
        add("tools", "Editing tools", "bad", "ffmpeg is missing on the server")
    try:
        db.list_jobs(1)
        writable = os.access(settings.data_dir, os.W_OK)
        free_gb = shutil.disk_usage(settings.data_dir).free / 1e9
        if not writable:
            add("library", "Your library", "bad", "can't save files")
        elif free_gb < 1:
            add("library", "Your library", "warn", f"only {free_gb:.1f} GB disk left")
        else:
            add("library", "Your library", "ok")
    except Exception as e:  # noqa: BLE001 - any storage problem is reported, not raised
        log.warning("Readiness: storage check failed: %s", e)
        add("library", "Your library", "bad", "can't open the database")
    keys = settings.mock
    add("writer", "Script writer", "ok" if keys or os.getenv("ANTHROPIC_API_KEY") else "warn",
        "" if keys or os.getenv("ANTHROPIC_API_KEY") else "add the Anthropic key")
    add("voice", "Voice & lips", "ok" if keys or os.getenv("FAL_KEY") else "warn",
        "" if keys or os.getenv("FAL_KEY") else "add the fal.ai key")
    low = [p for p in costs.summary() if p["tracked"] and p["remaining"] < 0.5]
    unset = [p for p in costs.summary() if not p["tracked"]]
    if low:
        add("credit", "Credit", "warn", " and ".join(f"only ${p['remaining']:.2f} {p['label']} left" for p in low))
    elif unset and not settings.mock:
        add("credit", "Credit", "warn", f"set your {unset[0]['label']} balance")
    else:
        add("credit", "Credit", "ok", costs.balance_text())
    return {"ready": not any(c["level"] == "bad" for c in checks), "checks": checks}


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    # served from the root so it can look after every page of the app
    return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/offline")
def offline_page():
    return FileResponse(STATIC / "offline.html", media_type="text/html", headers={"Cache-Control": "no-cache"})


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
    draft = None
    if request.query_params.get("draft"):
        d = db.get_job(request.query_params["draft"])
        draft = d if d and d["status"] == "draft" else None
    umi_inbox = [] if draft else [j for j in db.list_jobs(60) if j["status"] == "draft" and j["data"].get("from_umi_ai")][:5]
    picked = [i for i in request.query_params.get("products", "").split(",") if i]
    picked_stock = _stock_picks(request.query_params.get("stock", ""))
    if draft:
        picked = draft["data"].get("draft_products", []) + picked
    return TEMPLATES.TemplateResponse(request, "index.html", {
        "jobs": db.list_jobs(30),
        "projects": db.list_projects(),
        "current_project": (draft or {}).get("project_id") or request.query_params.get("project", ""),
        "draft": draft, "umi_inbox": umi_inbox,
        "picked_me": request.query_params.get("me", ""),
        "picked_products": picked[:MAX_PRODUCTS],
        "picked_stock": [{"id": a["id"], "use": use, "kind": a["kind"], "title": a["title"]} for a, use in picked_stock],
        "gallery": [i for i in db.list_images(60) if i["status"] == "done"],
        "remaining": costs.balance(),
        "credit": costs.credit(),
        "mock": settings.mock,
    })


@app.get("/wallet")
def wallet(request: Request):
    return TEMPLATES.TemplateResponse(request, "wallet.html", {
        "remaining": costs.balance(), "credit": costs.credit(), "spent": db.total_spent(), "pots": costs.summary(),
        "topups": db.credit_history(), "charges": db.spend_history(), "mock": settings.mock, "active": "wallet", "saved": apprentice.total_saved(),
    })


@app.post("/wallet")
def wallet_update(action: str = Form(...), usd: float = Form(...), note: str = Form(""), pot: str = Form("fal")):
    if pot not in costs.POTS:
        raise HTTPException(400, "Unknown credit pot.")
    if not 0 <= usd <= 10_000:
        raise HTTPException(400, "Enter an amount between 0 and 10000.")
    name = costs.POTS[pot]
    if action == "topup":
        if usd <= 0:
            raise HTTPException(400, "Top-up must be more than $0.")
        db.add_credit(usd, note.strip()[:120] or f"{name} top-up", pot)
    elif action == "set":
        # Match the real balance on that provider's dashboard: book the difference.
        diff = round(usd - costs.pot_balance(pot), 4)
        if diff or not costs.tracked(pot):
            db.add_credit(diff, f"{name} balance set to match the dashboard", pot)
    else:
        raise HTTPException(400, "Unknown action.")
    return RedirectResponse("/wallet", status_code=303)


def _stock_picks(raw: str) -> list[tuple[dict, str]]:
    """'id:use,id:use' from the free library -> saved assets with how to use them (product or shot)."""
    out = []
    for part in (raw or "").split(","):
        aid, _, use = part.strip().partition(":")
        a = db.get_stock(aid) if aid else None
        if a and Path(a["path"]).exists():
            use = "product" if use == "product" and a["kind"] == "photo" else "shot"
            out.append((a, use))
    return out[:12]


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
    stock_items: str = Form(""),
    narration: UploadFile | None = File(default=None),
    voice_sample: UploadFile | None = File(default=None),
    brief: str = Form(""),
    target_seconds: int = Form(30),
    captions: bool = Form(False),
    auto_approve: bool = Form(False),
    research: bool = Form(False),
    scenes: bool = Form(False),
    project: str = Form(""),
    new_project: str = Form(""),
    draft_id: str = Form(""),
):
    products = [p for p in products if _has_file(p)]
    picked = [i for i in product_images.split(",") if i.strip()]
    from_stock = _stock_picks(stock_items)
    if len(products) + len(picked) + sum(1 for _, u in from_stock if u == "product") > MAX_PRODUCTS:
        raise HTTPException(400, f"Use up to {MAX_PRODUCTS} product images.")
    if not _has_file(avatar) and not avatar_image.strip():
        raise HTTPException(400, "Add a video or photo of yourself, or pick a presenter from Images.")
    if not brief.strip() and not _has_file(narration):
        raise HTTPException(400, "Type a brief or record a voice note describing what you want.")
    target_seconds = max(10, min(target_seconds, settings.max_video_seconds))

    keep: dict = {}
    draft = db.get_job(draft_id) if draft_id else None
    if draft and draft["status"] == "draft":  # a draft from Umi AI: finish it under the same id
        job_id = draft_id
        keep = {k: v for k, v in draft["data"].items()
                if k in ("title", "notes", "from_umi_ai", "source_ref", "reference_urls", "plan", "draft_products")}
        db.update_job(job_id, status="uploading", brief=brief)
    else:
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
        stock_labels = []
        for k, (asset, use) in enumerate(from_stock):  # free-library photos and clips (copied: the job keeps its own)
            src = Path(asset["path"])
            dest = d / f"stock{k}{src.suffix}"
            shutil.copy(src, dest)
            product_paths.append(dest)
            stock_labels.append(stock.label(asset, use))
        data = {
            **keep,
            "poster": str(poster),
            "avatar": str(av),
            "products": [str(x) for x in product_paths],
            "product_labels": ["real photo"] * len(products) + ["from your gallery"] * len(picked) + stock_labels,
            "stock_credits": [a["credit"] for a, _ in from_stock if a.get("credit_needed")],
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
        if keep:  # a draft stays a draft: she can try again
            db.update_job(job_id, status="draft")
            raise
        shutil.rmtree(job_dir(job_id), ignore_errors=True)
        db.update_job(job_id, status="failed", error="Upload rejected")
        raise
    pid = _pick_project(project, new_project) or ((draft or {}).get("project_id", "") if keep else "")
    db.update_job(job_id, mode=mode, data=data, status="new", project_id=pid)
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


def _pick_project(project_id: str, new_name: str) -> str:
    if new_name.strip():
        existing = db.find_project(new_name)
        return existing["id"] if existing else db.create_project(new_name)
    return project_id if project_id and db.get_project(project_id) else ""


# ------------------------------------------------------------------ image studio
# ------------------------------------------------------------------ free library (Pexels, Pixabay, Openverse)
@app.get("/stock")
def stock_page(request: Request, q: str = "", kind: str = "photo", embed: bool = False, job: str = ""):
    """Search free photos and videos. embed=1: opened as a picker from Studio or a video page."""
    target = db.get_job(job) if job else None
    return TEMPLATES.TemplateResponse(request, "stock.html", {
        "active": "images", "q": q[:120], "kind": "video" if kind == "video" else "photo", "embed": embed,
        "job": target, "sources": stock.status(), "saved": db.list_stock(60), "browse": stock.BROWSE,
        "in_progress": [j for j in db.list_jobs(20) if j["status"] in ("review", "done", "failed")][:6],
        "mock": settings.mock, "remaining": costs.balance(), "credit": costs.credit(),
    })


@app.get("/api/stock/search")
def stock_search(q: str = "", kind: str = "photo", source: str = "all", page: int = 1, portrait: bool = True):
    return JSONResponse(stock.search(q, kind, source, page, portrait))


@app.get("/api/stock/suggest")
def stock_suggest(q: str = "", mode: str = "people"):
    return JSONResponse(stock.suggest(q, mode=mode))


@app.post("/api/stock/save")
def stock_save(ref: str = Form(...)):
    """Download one item to the server, ready for the editor (a video can take ~20 seconds)."""
    try:
        a = stock.save(ref)
    except stock.StockError as e:
        raise HTTPException(400, str(e))
    return JSONResponse(_stock_public(a))


@app.post("/api/stock/look")
def stock_look(ref: str = Form(...)):
    """A prompt for a NEW, made-up presenter in the style of a stock shot (about $0.01 on Anthropic, when available).
    The stranger in the shot is never used as the presenter: nobody real is made to speak her ad."""
    price = settings.prices.look_per_call
    try:
        costs.check(price, "Describing the look", "anthropic")
        prompt = stock.look_prompt(ref)
        if not prompt.startswith("a person like in a stock shot"):
            costs.charge("image:look", "assistant", price)
    except costs.BudgetExceeded:  # no Anthropic credit: a plain starting point she can edit
        prompt = "a friendly person in their late 20s, casual outfit, warm smile, bright room"
    except stock.StockError as e:
        raise HTTPException(400, str(e))
    return JSONResponse({"prompt": prompt, "price": settings.prices.image_best})


@app.get("/api/stock/preview")
def stock_preview(ref: str):
    """A short MP4 preview of a WebM/OGV clip (Wikimedia), so it plays on iPhone too."""
    try:
        path = stock.preview_file(ref)
    except stock.StockError as e:
        raise HTTPException(400, str(e))
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/stock/link")
def stock_link(url: str = Form(...)):
    """A link copied from a free site (Pexels/Pixabay page, or any photo/video file address)."""
    try:
        a = stock.add_link(url)
    except stock.StockError as e:
        raise HTTPException(400, str(e))
    return JSONResponse(_stock_public(a))


@app.post("/api/stock/upload")
def stock_upload(file: UploadFile = File(...), title: str = Form(""), credit: str = Form("")):
    """A photo or video she downloaded from a free site, added from her phone."""
    if not _has_file(file):
        raise HTTPException(400, "Choose a photo or video.")
    tmp_dir = settings.data_dir / "stock" / "incoming"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = _save(file, tmp_dir / uuid.uuid4().hex)
    try:
        a = stock.add_upload(tmp, title.strip() or Path(file.filename or "").stem.replace("-", " ")[:80], credit.strip())
    except stock.StockError as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)
    return JSONResponse(_stock_public(a))


def _stock_public(a: dict) -> dict:
    return {k: a.get(k) for k in ("id", "ref", "kind", "title", "author", "author_url", "page_url", "license",
                                  "license_url", "credit", "credit_needed", "seconds", "source")}


@app.get("/stock/file/{asset_id}")
def stock_file(asset_id: str, poster: bool = False, download: bool = False):
    a = db.get_stock(asset_id)
    if not a:
        raise HTTPException(404)
    path = Path(a["poster"] if poster else a["path"])
    if not path.exists():
        raise HTTPException(404)
    name = re.sub(r"[^A-Za-z0-9]+", "-", a["title"] or a["kind"]).strip("-")[:50] or a["kind"]
    return FileResponse(path, filename=f"{name}{path.suffix}" if download else None,
                        headers={"Cache-Control": "private, max-age=86400"})


@app.post("/stock/{asset_id}/delete")
def stock_delete(asset_id: str):
    stock.delete(asset_id)
    return JSONResponse({"ok": True})


@app.post("/jobs/{job_id}/stock")
def job_add_stock(job_id: str, asset_id: str = Form(...), use: str = Form("shot")):
    """Add a free-library photo or clip to a video in progress; it becomes one more shot to cut to."""
    job = _job_or_404(job_id)
    if job["status"] not in ("review", "done", "failed"):
        raise HTTPException(409, "Add shots once the script is written (not while it's being made).")
    a = db.get_stock(asset_id)
    if not a or not Path(a["path"]).exists():
        raise HTTPException(404, "That free-library item is gone.")
    use = "product" if use == "product" and a["kind"] == "photo" else "shot"
    data = job["data"]
    products = data.setdefault("products", [])
    if len(products) >= 16:
        raise HTTPException(400, "This video already has 16 photos and clips.")
    labels = data.setdefault("product_labels", ["real photo"] * len(products))
    labels += ["real photo"] * (len(products) - len(labels))
    src = Path(a["path"])
    dest = job_dir(job_id) / "in" / f"stock_{a['id']}{src.suffix}"
    dest.parent.mkdir(exist_ok=True)
    if str(dest) in products:
        i = products.index(str(dest))
        return JSONResponse({"index": i, "label": labels[i], "kind": a["kind"], "existing": True})
    shutil.copy(src, dest)
    products.append(str(dest))
    labels.append(stock.label(a, use))
    if a.get("credit_needed"):
        data.setdefault("stock_credits", []).append(a["credit"])
    db.update_job(job_id, data=data)
    return JSONResponse({"index": len(products) - 1, "label": labels[-1], "kind": a["kind"]})


@app.get("/images")
def images_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "images.html", {
        "images": db.list_images(), "presets": images.PRESETS, "prices": dataclasses.asdict(settings.prices),
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "images",
    })


@app.post("/images")
def images_create(
    request: Request,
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
    ids = []
    for _ in range(count):
        ids.append(db.create_image(kind, prompt, refs, opts))
        images.submit(ids[-1])
    if "application/json" in (request.headers.get("accept") or ""):  # from Umi's card in the chat
        return JSONResponse({"ids": ids})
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


# ------------------------------------------------------------------ socials
@app.get("/socials")
def socials_page(request: Request, msg: str = "", err: str = ""):
    return TEMPLATES.TemplateResponse(request, "socials.html", {
        "platforms": social.status(), "pages": social.page_choices(), "msg": msg[:200], "err": err[:300],
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "socials",
    })


@app.get("/social/{platform}/connect")
def social_connect(platform: str):
    try:
        return RedirectResponse(social.start_url(platform), status_code=303)
    except social.SocialError as e:
        return RedirectResponse(f"/socials?err={quote(str(e))}", status_code=303)


@app.get("/social/{platform}/callback")
def social_callback(platform: str, code: str = "", state: str = "", error: str = "", error_description: str = "",
                    error_reason: str = ""):
    if error:
        why = error_description or error_reason or error
        return RedirectResponse(f"/socials?err={quote('Sign-in was cancelled or refused: ' + why[:160])}", status_code=303)
    try:
        return RedirectResponse(f"/socials?msg={quote(social.finish(platform, code, state))}", status_code=303)
    except social.SocialError as e:
        return RedirectResponse(f"/socials?err={quote(str(e))}", status_code=303)


@app.post("/social/facebook/page")
def social_pick_page(page_id: str = Form(...)):
    try:
        return RedirectResponse(f"/socials?msg={quote(social.pick_page(page_id))}", status_code=303)
    except social.SocialError as e:
        return RedirectResponse(f"/socials?err={quote(str(e))}", status_code=303)


@app.post("/social/{platform}/disconnect")
def social_disconnect(platform: str):
    if platform in social.PLATFORMS:
        social.disconnect(platform)
    return RedirectResponse(f"/socials?msg={quote('Disconnected.')}", status_code=303)


@app.post("/jobs/{job_id}/captions")
async def job_captions(job_id: str, request: Request):
    """Claude writes the post for each chosen platform (~$0.03 from the Anthropic pot)."""
    job = _job_or_404(job_id)
    if job["status"] != "done":
        raise HTTPException(409, "Captions are written once the video is finished.")
    body = await request.json()
    allowed = list(social.PLATFORMS) + list(social.SHARE_ONLY)
    platforms = [p for p in allowed if p in (body.get("platforms") or [])]
    if not platforms:
        raise HTTPException(400, "Pick at least one platform.")
    d = job["data"]
    script = d.get("script") or {}
    price = settings.prices.captions_per_call

    def write():
        costs.check(price, "Writing the captions", "anthropic")
        pack = llm.social_captions(platforms, (script.get("title") or vault.title(job)), job["brief"],
                                   " ".join(x.get("say", "") for x in script.get("segments", [])), d.get("plan") or {},
                                   social.history())
        costs.charge(job_id, "captions", price)
        return pack
    try:
        pack = await anyio.to_thread.run_sync(write)
    except costs.BudgetExceeded as e:
        raise HTTPException(402, str(e))
    except Exception as e:  # noqa: BLE001 - shown to her in plain words
        log.warning("Captions for %s failed: %s", job_id, e)
        raise HTTPException(502, "The caption writer didn't answer just now. Try again in a moment.")
    fresh = db.get_job(job_id)
    data = fresh["data"]
    caps = data.setdefault("social", {}).setdefault("captions", {})
    out = {}
    for c in pack.posts:
        item = c.model_dump()
        item["text"] = social.compose(item)
        caps[c.platform] = item
        out[c.platform] = item
    db.update_job(job_id, data=data)
    return JSONResponse({"captions": out})


@app.post("/jobs/{job_id}/post")
async def job_post(job_id: str, request: Request):
    job = _job_or_404(job_id)
    if job["status"] != "done":
        raise HTTPException(409, "Post a video once it's finished.")
    body = await request.json()
    texts = {p: str(t)[:2200] for p, t in (body.get("texts") or {}).items() if p in social.PLATFORMS}
    if not texts:
        raise HTTPException(400, "Pick at least one connected platform.")
    missing = [social.PLATFORMS[p]["label"] for p in texts if p not in social.connected()]
    if missing:
        raise HTTPException(400, f"Connect {', '.join(missing)} on the Socials page first.")
    social.post(job_id, texts)
    return JSONResponse({"posts": (db.get_job(job_id)["data"].get("social") or {}).get("posts", {})})


@app.get("/api/jobs/{job_id}/social")
def job_social(job_id: str):
    job = _job_or_404(job_id)
    return JSONResponse((job["data"].get("social") or {}) | {"connected": social.connected()})


@app.get("/privacy")
def privacy_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "legal.html", {"kind": "privacy"})


@app.get("/terms")
def terms_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "legal.html", {"kind": "terms"})


@app.get("/data-deletion")
def data_deletion_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "legal.html", {"kind": "deletion"})


@app.get("/videos/{job_id}")
def video_link(job_id: str):
    """The stable link Umi AI hands out: a draft opens in the Studio, anything else on its page."""
    job = _job_or_404(job_id)
    # ?via=umi: opened from Umi AI's chat (on iPhone that's a Safari sheet, not the app: the page says so)
    return RedirectResponse(f"/?draft={job_id}&via=umi#composer" if job["status"] == "draft" else f"/jobs/{job_id}?via=umi",
                            status_code=303)


@app.get("/share/photo/{photo_id}/{name}")
def shared_photo(photo_id: str, name: str, exp: int = 0, sig: str = ""):
    """A photo edited for Umi AI (signed, expires after 24 hours)."""
    from . import photo
    if not umi.check_link(f"/share/photo/{photo_id}/{name}", exp, sig):
        raise HTTPException(403, "This link has expired or isn't valid. Ask for a fresh one.")
    f = photo.result_file(photo_id)
    if not f or f.name != name:
        raise HTTPException(404, "That photo has been cleared (results are kept for 24 hours).")
    return FileResponse(f, media_type=photo.MIME["jpeg" if f.suffix == ".jpg" else f.suffix[1:]],
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/share/{job_id}/{kind}/{n:int}")
def shared_file(job_id: str, kind: str, n: int, exp: int = 0, sig: str = ""):
    """Signed, expiring links handed to Umi AI (no sign-in needed, nothing else reachable)."""
    if kind not in ("video", "web", "poster") or not umi.check_link(f"/share/{job_id}/{kind}/{n}", exp, sig):
        raise HTTPException(403, "This link has expired or isn't valid. Ask for a fresh one.")
    f = umi.share_file(job_id, kind, n)
    if not f:
        raise HTTPException(404, "That version no longer exists.")
    media_type = "image/jpeg" if kind == "poster" else "video/mp4"
    return FileResponse(f, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@app.post("/umi/token")
def umi_rotate_token(request: Request):
    new = umi.rotate_token()
    return _learning(request, new_token=new)


@app.get("/jobs/{job_id}")
def job_page(request: Request, job_id: str):
    job = _job_or_404(job_id)
    if job["status"] == "draft":
        return RedirectResponse(f"/?draft={job_id}#composer", status_code=303)
    script = job["data"].get("script")
    n_prod = len(job["data"].get("products", []))
    ed = edit.normalize(job["data"].get("edit"), script, n_prod) if script else None
    est = edit.estimate(job, script, ed, job_dir(job_id)) if script else None
    return TEMPLATES.TemplateResponse(request, "job.html", {
        "job": job, "estimate": est, "remaining": costs.balance(), "credit": costs.credit(),
        "n_products": len(job["data"].get("products", [])), "mock": settings.mock,
        "prices": dataclasses.asdict(settings.prices), "ed": ed,
        "versions": vault.versions(job) if job["status"] in ("done", "review", "failed") else [],
        "scenes": vault.scenes(job), "scene_images": vault.scene_images(job),
        "project": db.get_project(job.get("project_id") or ""), "projects": db.list_projects(),
        "opts": {"caption_style": edit.CAPTION_STYLES, "caption_position": edit.POSITIONS,
                 "look": {k: v[0] for k, v in edit.LOOKS.items()}, "pace": {k: v[0] for k, v in edit.PACES.items()}},
        "music_name": _music_name(job["data"].get("music")),
        "library": music.library(), "moods": music.MOOD_LABELS,
        "fx": {"transition": {k: v[0] for k, v in edit.TRANSITIONS.items()}, "hold": edit.HOLDS,
               "sticker": edit.STICKERS, "sticker_pos": edit.STICKER_POS, "sfx": edit.SFX},
        "backgrounds": edit.BACKGROUNDS, "colours": edit.COLOURS,
        "umi_chat": umi.chat_url(job_id) if job["status"] == "done" else "",
        "socials": social.status() if job["status"] == "done" else [], "share_only": social.SHARE_ONLY,
        "caption_price": settings.prices.captions_per_call,
    })


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = _job_or_404(job_id)
    return JSONResponse({"status": job["status"], "stage": job.get("stage", ""), "error": job["error"],
                         "spent_usd": job["spent_usd"]})


def _clean_segments(raw: list, n_products: int) -> list[dict]:
    segs = []
    for s in raw:
        visual = "product" if s.get("visual") == "product" else "avatar"
        seg = edit.normalize_segment({**{k: s.get(k) for k in edit.SEGMENT_DEFAULTS if k in s},
                                      "visual": visual, "product_index": int(s.get("product_index") or 0),
                                      "say": str(s.get("say", "")).strip()[:600]})
        if seg["visual"] == "product" and not 0 <= seg["product_index"] < n_products:
            seg["visual"], seg["product_index"] = "avatar", 0
        if seg["say"]:
            segs.append(seg)
    return segs


def _store_plan(job: dict, segments: list[dict], edit_plan: dict | None, render: bool) -> dict:
    """Save script + edit; on render, learn from what changed and queue it."""
    data = job["data"]
    data["script"] = {**data.get("script", {}), "segments": segments}
    data["edit"] = edit.normalize(edit_plan if edit_plan is not None else data.get("edit"), data["script"],
                                  len(data.get("products", [])))
    est = edit.estimate(job, data["script"], data["edit"], job_dir(job["id"]))
    status = job["status"] if job["status"] in ("review", "done") else "review"
    if render:
        status = "queued"
        apprentice.on_script_approved(data)
        if data.get("draft_script"):
            evidence = learning.edit_evidence(data["draft_script"], data["script"])
            if evidence:
                learning.enqueue(job["id"], "edit", evidence)
            data["draft_script"] = data["script"]
    db.update_job(job["id"], data=data, estimate_usd=est["total"], status=status, error="")
    return est


@app.post("/jobs/{job_id}/script")
def save_script(job_id: str, script_json: str = Form(...), edit_json: str = Form(""), action: str = Form("approve")):
    job = _job_or_404(job_id)
    if job["status"] not in ("review", "failed", "done"):
        raise HTTPException(409, "This job is busy.")
    try:
        segs = _clean_segments(json.loads(script_json)["segments"], len(job["data"].get("products", [])))
        plan = json.loads(edit_json) if edit_json.strip() else None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400, "Could not read the edited script.")
    if not segs:
        raise HTTPException(400, "The script needs at least one line.")
    _store_plan(job, segs, plan, render=(action == "approve"))
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)


@app.post("/api/jobs/{job_id}/estimate")
async def live_estimate(job_id: str, request: Request):
    """Cost of rendering the plan on screen right now, counting what's already cached."""
    job = _job_or_404(job_id)
    try:
        body = await request.json()
        segs = _clean_segments(body.get("segments", []), len(job["data"].get("products", [])))
        plan = edit.normalize(body.get("edit"), job["data"].get("script"), len(job["data"].get("products", [])))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, "Bad plan.")
    return JSONResponse(edit.estimate(job, {"segments": segs}, plan, job_dir(job_id)))


@app.post("/jobs/{job_id}/director")
def director(job_id: str, message: str = Form(...)):
    """Plain-words editing: the director changes the script and edit, and can start the render."""
    job = _job_or_404(job_id)
    if job["status"] not in ("review", "failed", "done"):
        raise HTTPException(409, "The director can step in once the script is written and nothing is rendering.")
    message = message.strip()[:600]
    if not message:
        raise HTTPException(400, "Tell the director what you want.")
    data = job["data"]
    plan = edit.normalize(data.get("edit"), data.get("script"), len(data.get("products", [])))
    try:
        take, by = apprentice.direct(job_id, message, data.get("brief_used") or job["brief"], data["script"]["segments"],
                                     plan, data.get("product_labels") or [], learning.prompt_block(job_id)[0],
                                     data.get("director_log"))
    except costs.BudgetExceeded as e:
        raise HTTPException(402, str(e))
    except Exception as e:
        raise HTTPException(502, f"The director couldn't do that: {e}")
    segs = _clean_segments([s.model_dump() for s in take.segments], len(data.get("products", [])))
    if not segs:
        raise HTTPException(502, "The director returned an empty script; nothing was changed.")
    data.setdefault("director_log", []).append({"you": message, "director": take.reply, "at": time.time(), "by": by})
    data["director_log"] = data["director_log"][-20:]
    est = _store_plan(job, segs, take.edit.model_dump(), render=take.render_now)
    return JSONResponse({"reply": take.reply, "render": take.render_now, "estimate": est, "by": by})


# ------------------------------------------------------------------ apprentice (small local model)
@app.get("/apprentice")
def apprentice_page(request: Request):
    st = apprentice.state()
    skills = []
    for key, cfg in apprentice.SKILLS.items():
        sk = st[key]
        recent = sk["scores"][-10:]
        skills.append({"key": key, **{k: v for k, v in cfg.items() if k != "price"}, **sk,
                       "price": cfg["price"](), "agreement": round(sum(recent) / len(recent), 3) if recent else None,
                       "samples": len(sk["scores"])})
    return TEMPLATES.TemplateResponse(request, "apprentice.html", {
        "skills": skills, "events": st["events"][:10], "saved": apprentice.total_saved(), "status": apprentice.model_status(),
        "recommended": apprentice.recommended_model(), "model": apprentice.MODEL, "min_free": apprentice.MIN_FREE_MB,
        "examples": sum(len(apprentice._examples(k, 10000)) for k in apprentice.SKILLS),
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "learning",
    })


@app.post("/apprentice/{skill}")
def apprentice_update(skill: str, action: str = Form(...)):
    if skill not in apprentice.SKILLS:
        raise HTTPException(404)
    if action in ("on", "off"):
        apprentice.set_enabled(skill, action == "on")
    elif action == "reset":
        apprentice.reset(skill)
    return RedirectResponse("/apprentice", status_code=303)


@app.get("/apprentice/examples.jsonl")
def apprentice_export():
    return Response(apprentice.export_jsonl(), media_type="application/x-ndjson",
                    headers={"Content-Disposition": "attachment; filename=caitlygen-teacher-examples.jsonl"})


# ------------------------------------------------------------------ in-app guide (chatbot)
def _page_context(path: str) -> str:
    """What the user is looking at, built on the server from the page address."""
    path = (path or "/").split("?")[0][:200]
    lines = [f"Page: {path}", f"Credit left: {costs.balance_text()}"]
    parts = path.strip("/").split("/")
    if len(parts) >= 2 and parts[0] == "jobs" and (job := db.get_job(parts[1])):
        d = job["data"]
        lines += [f"Video: \"{vault.title(job)}\" ({'own video, lip-synced' if job['mode'] == 'video' else 'photo, animated'})",
                  f"Status: {job['status']}" + (f" (stage: {job['stage']})" if job.get("stage") else "")]
        if job["error"]:
            lines.append(f"Error shown: {job['error']}")
        if d.get("script"):
            lines.append(f"Script lines: {len(d['script'].get('segments', []))}; versions rendered: {len(d.get('versions', []))}")
        if d.get("research_error"):
            lines.append(f"Research was skipped: {d['research_error']}")
        if job["status"] in ("review", "failed", "done") and d.get("script"):
            est = edit.estimate(job, d["script"], edit.normalize(d.get("edit"), d["script"], len(d.get("products", []))),
                                job_dir(job["id"]))
            lines.append(f"Render cost right now: ${est['total']:.2f}")
    elif parts[0] == "projects" and len(parts) > 1:
        pr = db.get_project(parts[1])
        lines.append(f"Project: {pr['name'] if pr else 'Unsorted'}")
    return "\n".join(lines)


@app.post("/assistant/chat")
async def assistant_chat(request: Request):
    try:
        body = await request.json()
        history = body.get("messages") or []
        path = str(body.get("path") or "/")
    except (ValueError, AttributeError):
        raise HTTPException(400, "Bad request.")
    context = _page_context(path)

    def stream():
        for kind, chunk in assistant.chat(history, context):
            yield f"data: {json.dumps({'t': kind, 'd': chunk})}\n\n"
        yield "data: {\"t\": \"done\"}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ library: projects, versions, scenes
def _zip_response(path: Path, name: str) -> FileResponse:
    return FileResponse(path, media_type="application/zip", filename=name,
                        background=BackgroundTask(lambda: path.unlink(missing_ok=True)))


def _back(request: Request, fallback: str) -> RedirectResponse:
    nxt = request.query_params.get("next", "")
    return RedirectResponse(nxt if nxt.startswith("/") and not nxt.startswith("//") else fallback, status_code=303)


@app.get("/library")
def library_page(request: Request):
    projects = db.list_projects()
    covers = {}
    for pr in projects:
        jobs = db.jobs_in_project(pr["id"])
        covers[pr["id"]] = [j["id"] for j in jobs[:3]]
    unsorted = db.jobs_in_project("")
    return TEMPLATES.TemplateResponse(request, "library.html", {
        "projects": projects, "covers": covers, "unsorted": unsorted, "title": vault.title,
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "library",
    })


@app.post("/projects")
def project_create(name: str = Form(...)):
    pid = db.create_project(name)
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@app.get("/projects/{pid}")
def project_page(request: Request, pid: str):
    if pid == "unsorted":
        pr, jobs = {"id": "unsorted", "name": "Unsorted"}, db.jobs_in_project("")
    else:
        pr = db.get_project(pid)
        if not pr:
            raise HTTPException(404, "No such project")
        jobs = db.jobs_in_project(pid)
    items = [{"job": j, "title": vault.title(j), "versions": vault.versions(j), "scenes": vault.scenes(j),
              "scene_images": vault.scene_images(j)} for j in jobs]
    return TEMPLATES.TemplateResponse(request, "project.html", {
        "project": pr, "items": items, "projects": db.list_projects(),
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "library",
    })


@app.post("/projects/{pid}/rename")
def project_rename(pid: str, name: str = Form(...)):
    if db.get_project(pid):
        db.rename_project(pid, name)
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@app.post("/projects/{pid}/delete")
def project_delete(pid: str, with_videos: bool = Form(False)):
    if db.get_project(pid):
        vault.delete_project(pid, with_videos)
    return RedirectResponse("/library", status_code=303)


@app.get("/projects/{pid}/download.zip")
def project_zip(pid: str):
    pr = db.get_project(pid) if pid != "unsorted" else {"id": "", "name": "Unsorted"}
    if not pr:
        raise HTTPException(404)
    return _zip_response(vault.zip_project(pr["id"]), f"{vault._safe(pr['name'], 'project')}.zip")


@app.post("/jobs/{job_id}/move")
def job_move(request: Request, job_id: str, project: str = Form(""), new_project: str = Form("")):
    _job_or_404(job_id)
    db.update_job(job_id, project_id=_pick_project(project, new_project))
    return _back(request, f"/jobs/{job_id}")


@app.post("/jobs/{job_id}/delete")
def job_delete(job_id: str):
    job = _job_or_404(job_id)
    pid = job.get("project_id") or "unsorted"
    try:
        vault.delete_video(job)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return RedirectResponse(f"/projects/{pid}", status_code=303)


@app.get("/jobs/{job_id}/v/{n}.mp4")
def version_video(job_id: str, n: int, download: bool = False):
    job = _job_or_404(job_id)
    path = vault.version_file(job, n)
    if not path:
        raise HTTPException(404)
    return FileResponse(path, media_type="video/mp4",
                        filename=vault.download_name(job, f"v{n}.mp4") if download else None)


@app.get("/jobs/{job_id}/v/{n}.jpg")
def version_thumb(job_id: str, n: int):
    path = job_dir(_job_or_404(job_id)["id"]) / "versions" / f"v{n}.jpg"
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path)


@app.post("/jobs/{job_id}/v/{n}/delete")
def version_delete(request: Request, job_id: str, n: int):
    job = _job_or_404(job_id)
    if job["status"] in vault.BUSY:
        raise HTTPException(409, "Wait for the current render to finish.")
    vault.delete_version(job, n)
    return _back(request, f"/jobs/{job_id}")


@app.get("/jobs/{job_id}/scene/{i}.{ext}")
def scene_media(job_id: str, i: int, ext: str, download: bool = False):
    job = _job_or_404(job_id)
    if ext not in ("mp4", "jpg"):
        raise HTTPException(404)
    path = vault.scene_file(job, i, ext)
    if not path:
        raise HTTPException(404)
    return FileResponse(path, filename=vault.download_name(job, f"scene{i:02d}.{ext}") if download else None)


@app.post("/jobs/{job_id}/scene/{i}/delete")
def scene_delete(request: Request, job_id: str, i: int):
    vault.delete_scene(_job_or_404(job_id), i)
    return _back(request, f"/jobs/{job_id}")


@app.get("/jobs/{job_id}/download.zip")
def video_zip(job_id: str):
    job = _job_or_404(job_id)
    return _zip_response(vault.zip_video(job), vault.download_name(job, "with-scenes.zip"))


def _music_name(path: str | None) -> str:
    if not path:
        return ""
    track = next((t for t in music.library() if t["path"] == path), None)
    return track["name"] if track else Path(path).stem


@app.post("/jobs/{job_id}/music")
def job_music(job_id: str, music_file: UploadFile | None = File(default=None, alias="music"),
              track_id: str = Form(""), remove: bool = Form(False)):
    job = _job_or_404(job_id)
    data = job["data"]
    if remove:
        data.pop("music", None)
    elif track_id:
        track = music.get(track_id)
        if not track:
            raise HTTPException(404, "That track is no longer in your library.")
        data["music"] = track["path"]
    elif _has_file(music_file):
        saved = _save(music_file, job_dir(job_id) / "in" / f"music_{secrets.token_hex(3)}")
        if not media.has_audio(saved):
            raise HTTPException(400, "That file has no audio track.")
        name = "".join(c for c in Path(music_file.filename or "track").stem if c.isalnum() or c in " -_")[:40]
        data["music"] = music.add_file(saved, name or "My track")["path"]
    db.update_job(job_id, data=data)
    return RedirectResponse(f"/jobs/{job_id}#edit", status_code=303)


@app.post("/music/generate")
def music_generate(mood: str = Form("upbeat"), prompt: str = Form(""), seconds: int = Form(30), job_id: str = Form("")):
    try:
        track = music.generate(mood, prompt[:200], seconds)
    except costs.BudgetExceeded as e:
        raise HTTPException(402, str(e))
    except Exception as e:
        raise HTTPException(502, f"Couldn't make that track: {e}")
    if job_id and (job := db.get_job(job_id)):
        job["data"]["music"] = track["path"]
        db.update_job(job_id, data=job["data"])
    return JSONResponse(track)


@app.get("/music/{track_id}.m4a")
def music_file(track_id: str):
    track = music.get(track_id)
    if not track:
        raise HTTPException(404)
    return FileResponse(track["path"], media_type="audio/mp4")


@app.post("/music/{track_id}/delete")
def music_delete(track_id: str, job_id: str = Form("")):
    music.delete(track_id)
    return RedirectResponse(f"/jobs/{job_id}#edit" if job_id else "/", status_code=303)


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
        old = json.loads(before)
        if (fb.get("rating"), fb.get("note")) != (old.get("rating"), old.get("note")):
            db.add_event(job_id, "rated")
        if fb.get("metrics") != old.get("metrics"):
            db.add_event(job_id, "results_added")
    return RedirectResponse(f"/jobs/{job_id}#feedback", status_code=303)


# ------------------------------------------------------------------ learning
@app.get("/learning")
def learning_page(request: Request):
    return _learning(request)


def _learning(request: Request, new_token: str = ""):
    pb = learning.load()
    return TEMPLATES.TemplateResponse(request, "learning.html", {
        "pb": pb, "stats": learning.stats(), "examples": learning.best_examples(3), "score": learning.score,
        "remaining": costs.balance(), "credit": costs.credit(), "mock": settings.mock, "active": "learning",
        "price": settings.prices.learn_per_call, "umi": umi.status_card(), "new_token": new_token,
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
def job_media(job_id: str, kind: str, still: bool = False):
    """Poster (finished thumbnail or presenter frame) and product photos, for the studio UI."""
    job = _job_or_404(job_id)
    data, d = job["data"], job_dir(job_id)
    path: Path | None = None
    if kind == "poster":
        for candidate in (d / "thumb.jpg", data.get("poster"), None if job["mode"] == "video" else data.get("avatar")):
            if candidate and Path(candidate).exists():
                path = Path(candidate)
                break
    elif kind == "clip" and job["mode"] == "video" and data.get("avatar"):  # her own clip, to preview before rendering
        path = Path(data["avatar"])
    elif kind.startswith("product") and kind[7:].isdigit():
        products = data.get("products", [])
        i = int(kind[7:])
        if i < len(products):
            path = Path(products[i])
    if path is None or not path.exists():
        raise HTTPException(404)
    if still and kind.startswith("product") and path.suffix.lower() in (".mp4", ".mov", ".webm", ".m4v"):
        frame = path.with_name(path.stem + "_still.jpg")
        if not frame.exists():
            media.run(["-ss", "0.8", "-i", str(path), "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "5", str(frame)])
        path = frame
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
