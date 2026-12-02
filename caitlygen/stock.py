"""Free library: search free photo and video sites, save what you pick, use it in videos.

Sources (all free for commercial use; keys are free too):
- Pexels   photos + videos   PEXELS_API_KEY   (pexels.com/api)
- Pixabay  photos + videos   PIXABAY_API_KEY  (pixabay.com/api/docs)
- Openverse photos (Creative Commons, incl. Wikimedia and Flickr), no key; some need a credit line.

What you pick is downloaded once to the server and stored ready for the editor (photos as JPEG,
videos as 9:16 clips up to 30s without sound), so a render never waits on the internet.
Stock people are never offered as the presenter: a real stranger must not appear to endorse a product.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import re
import socket
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import db
from .config import settings
from .pipeline import media

log = logging.getLogger("caitlygen.stock")

SOURCES = {
    "pexels": {"name": "Pexels", "kinds": ("photo", "video"), "home": "https://www.pexels.com", "env": "PEXELS_API_KEY",
               "get": "pexels.com/api"},
    "pixabay": {"name": "Pixabay", "kinds": ("photo", "video"), "home": "https://pixabay.com", "env": "PIXABAY_API_KEY",
                "get": "pixabay.com/api/docs"},
    "openverse": {"name": "Openverse", "kinds": ("photo",), "home": "https://openverse.org", "env": "", "get": ""},
}
MAX_PHOTO_BYTES = 30 * 1024 * 1024
MAX_VIDEO_BYTES = 250 * 1024 * 1024
MAX_CLIP_SECONDS = 30
TIMEOUT = httpx.Timeout(20, connect=8)
UA = {"User-Agent": "CaitlyGen/1 (personal video studio)"}


class StockError(Exception):
    """A problem worth showing as-is."""


def _key(source: str) -> str:
    env = SOURCES[source]["env"]
    return os.getenv(env, "").strip() if env else ""


def available(source: str) -> bool:
    return settings.mock or source == "openverse" or bool(_key(source))


def status() -> dict:
    """Which sources are ready, for the page."""
    return {s: {"name": v["name"], "kinds": list(v["kinds"]), "ready": available(s), "env": v["env"], "get": v["get"]}
            for s, v in SOURCES.items()}


# ------------------------------------------------------------------ search, per source
def _pexels(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    h = {"Authorization": _key("pexels"), **UA}
    params = {"query": q, "per_page": n, "page": page, **({"orientation": "portrait"} if portrait else {})}
    url = "https://api.pexels.com/videos/search" if kind == "video" else "https://api.pexels.com/v1/search"
    r = httpx.get(url, params=params, headers=h, timeout=TIMEOUT)
    _raise(r, "Pexels")
    out = []
    for it in r.json().get("videos" if kind == "video" else "photos", []):
        out.append(_pexels_item(it, kind))
    return out


def _pexels_item(it: dict, kind: str) -> dict:
    if kind == "video":
        files = [f for f in it.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")]
        small = min(files, key=lambda f: abs((f.get("height") or 0) * (f.get("width") or 0) - 540 * 960), default={})
        user = it.get("user") or {}
        return {"ref": f"pexels:video:{it['id']}", "source": "pexels", "kind": "video",
                "thumb": it.get("image", ""), "preview": small.get("link", ""), "w": it.get("width"), "h": it.get("height"),
                "duration": it.get("duration"), "title": _title_from_url(it.get("url", "")) or "Pexels video",
                "author": user.get("name", ""), "author_url": user.get("url", ""), "page_url": it.get("url", ""),
                "license": "Pexels License", "license_url": "https://www.pexels.com/license/", "credit_needed": False}
    src = it.get("src") or {}
    return {"ref": f"pexels:photo:{it['id']}", "source": "pexels", "kind": "photo",
            "thumb": src.get("medium") or src.get("small", ""), "preview": src.get("large") or src.get("medium", ""),
            "w": it.get("width"), "h": it.get("height"), "duration": None,
            "title": it.get("alt") or _title_from_url(it.get("url", "")) or "Pexels photo",
            "author": it.get("photographer", ""), "author_url": it.get("photographer_url", ""), "page_url": it.get("url", ""),
            "license": "Pexels License", "license_url": "https://www.pexels.com/license/", "credit_needed": False}


def _pixabay(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    params = {"key": _key("pixabay"), "q": q[:100], "per_page": max(3, n), "page": page, "safesearch": "true"}
    if portrait and kind == "photo":
        params["orientation"] = "vertical"
    if kind == "photo":
        params["image_type"] = "photo"
    url = "https://pixabay.com/api/videos/" if kind == "video" else "https://pixabay.com/api/"
    r = httpx.get(url, params=params, headers=UA, timeout=TIMEOUT)
    _raise(r, "Pixabay")
    return [_pixabay_item(it, kind) for it in r.json().get("hits", [])]


def _pixabay_item(it: dict, kind: str) -> dict:
    base = {"source": "pixabay", "author": it.get("user", ""),
            "author_url": f"https://pixabay.com/users/{it.get('user', '')}-{it.get('user_id', '')}/",
            "page_url": it.get("pageURL", ""), "title": (it.get("tags") or "Pixabay").split(",")[0].strip().capitalize(),
            "license": "Pixabay Content License", "license_url": "https://pixabay.com/service/license-summary/",
            "credit_needed": False}
    if kind == "video":
        v = it.get("videos") or {}
        small = v.get("small") or v.get("tiny") or {}
        thumb = small.get("thumbnail") or (v.get("medium") or {}).get("thumbnail") or ""
        big = v.get("medium") or v.get("large") or small
        return {**base, "ref": f"pixabay:video:{it['id']}", "kind": "video", "thumb": thumb, "preview": small.get("url", ""),
                "w": big.get("width"), "h": big.get("height"), "duration": it.get("duration")}
    return {**base, "ref": f"pixabay:photo:{it['id']}", "kind": "photo", "thumb": it.get("webformatURL") or it.get("previewURL", ""),
            "preview": it.get("webformatURL", ""), "w": it.get("imageWidth"), "h": it.get("imageHeight"), "duration": None}


def _openverse(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    if kind != "photo":
        return []
    # only licences that allow commercial use and changes: an ad is both
    # 20 is the most Openverse gives without a key
    params = {"q": q[:200], "page_size": min(n, 20), "page": page, "license_type": "commercial,modification", "mature": "false"}
    if portrait:
        params["aspect_ratio"] = "tall"
    r = httpx.get("https://api.openverse.org/v1/images/", params=params, headers=UA, timeout=TIMEOUT)
    if r.status_code in (401, 403):  # it has no key to refuse: it's turning away anonymous searches
        raise StockError("Openverse isn't taking searches right now. Try again in a while, or add a Pexels or Pixabay key.")
    _raise(r, "Openverse")
    return [_openverse_item(it) for it in r.json().get("results", [])]


def _openverse_item(it: dict) -> dict:
    lic = (it.get("license") or "").lower()
    name = "CC0 (public domain)" if lic in ("cc0", "pdm") else f"CC {lic.upper()} {it.get('license_version') or ''}".strip()
    return {"ref": f"openverse:photo:{it['id']}", "source": "openverse", "kind": "photo",
            "thumb": it.get("thumbnail") or f"https://api.openverse.org/v1/images/{it['id']}/thumb/",
            "preview": it.get("thumbnail") or "", "w": it.get("width"), "h": it.get("height"), "duration": None,
            "title": it.get("title") or "Openverse photo", "author": it.get("creator") or "",
            "author_url": it.get("creator_url") or "", "page_url": it.get("foreign_landing_url") or "",
            "license": name, "license_url": it.get("license_url") or "",
            "credit_needed": lic not in ("cc0", "pdm"), "attribution": it.get("attribution") or ""}


def _mock(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    out = []
    for i in range(min(n, 6)):
        k = (page - 1) * n + i
        out.append({"ref": f"mock:{kind}:{k}", "source": "mock", "kind": kind, "thumb": "/static/icon-192.png",
                    "preview": "/static/icon-512.png", "w": 720, "h": 1280, "duration": 8 if kind == "video" else None,
                    "title": f"{q or 'Sample'} {kind} {k + 1}", "author": "Test", "author_url": "", "page_url": "",
                    "license": "Test licence", "license_url": "", "credit_needed": False})
    return out


SEARCHERS = {"pexels": _pexels, "pixabay": _pixabay, "openverse": _openverse}
_CACHE: dict[tuple, tuple[float, list[dict]]] = {}  # (source, q, kind, page, portrait) -> results, kept an hour
CACHE_SECONDS = 3600
IDEAS = ["skincare routine", "hands applying cream", "happy woman smiling", "gift box", "shopping bags", "coffee morning",
         "beach sunset", "city street at night", "kitchen cooking", "flowers close up", "makeup brushes", "fashion model walking",
         "market stall", "phone shopping online", "self care spa", "gold jewelry", "fresh fruit", "candles cozy",
         "friends laughing", "hair care", "perfume bottle", "nature leaves", "delivery package", "workspace laptop"]


def _raise(r: httpx.Response, name: str) -> None:
    if r.status_code in (401, 403):
        raise StockError(f"{name} refused the key. Check it in the server's .env.")
    if r.status_code == 429:
        raise StockError(f"{name} says too many searches for now. Try again in a minute.")
    if r.status_code >= 400:
        raise StockError(f"{name} had a problem ({r.status_code}).")


def _title_from_url(url: str) -> str:
    # pexels.com/photo/woman-applying-cream-12345/ -> "Woman applying cream"
    m = re.search(r"/(?:photo|video)/([a-z0-9-]+?)-\d+/?$", url or "")
    return m.group(1).replace("-", " ").capitalize() if m else ""


def search(q: str, kind: str = "photo", source: str = "all", page: int = 1, portrait: bool = True) -> dict:
    """Results from one source or all of them (interleaved), plus a note per source that couldn't answer."""
    q = (q or "").strip()[:120]
    kind = "video" if kind == "video" else "photo"
    page = max(1, min(int(page or 1), 50))
    if not q:
        return {"items": [], "notes": {}, "more": False}
    if settings.mock:
        items = _mock(q, kind, page, 12, portrait)
        return {"items": items, "notes": {}, "more": page < 3}
    names = [s for s in SOURCES if kind in SOURCES[s]["kinds"] and (source in ("all", s))]
    notes: dict[str, str] = {}
    ready = [s for s in names if available(s)]
    for s in names:
        if s not in ready:
            if s != "pexels":  # Pexels isn't issuing new keys: its links and the browse buttons cover it
                notes[s] = f"Add a free {SOURCES[s]['name']} key to search it ({SOURCES[s]['env']})."
    per = 24 if len(ready) == 1 else 12
    results: dict[str, list[dict]] = {}

    def one(s: str) -> None:
        key = (s, q.lower(), kind, page, per, portrait)
        hit = _CACHE.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            results[s] = [dict(x) for x in hit[1]]
            return
        try:
            results[s] = SEARCHERS[s](q, kind, page, per, portrait)
            _CACHE[key] = (time.time(), results[s])
            if len(_CACHE) > 400:
                _CACHE.pop(next(iter(_CACHE)))
        except StockError as e:
            notes[s] = str(e)
        except httpx.HTTPError as e:
            log.warning("%s search failed: %s", s, e)
            notes[s] = f"{SOURCES[s]['name']} didn't answer. Try again."

    with ThreadPoolExecutor(max_workers=3) as ex:
        list(ex.map(one, ready))
    items: list[dict] = []
    lists = [results.get(s, []) for s in ready]
    for row in range(max((len(x) for x in lists), default=0)):  # take turns, so no source drowns the others
        items += [x[row] for x in lists if row < len(x)]
    seen = {a["ref"] for a in db.list_stock()}
    for it in items:
        it["saved"] = it["ref"] in seen
    return {"items": items, "notes": notes, "more": any(len(x) >= min(per, 20) for x in lists)}


def suggest(q: str = "", n: int = 10) -> dict:
    """A handful of photos and videos to tempt her on Studio: from her idea's words if given, else a random theme."""
    import random

    words = [w for w in re.findall(r"[A-Za-z]{3,}", q or "") if w.lower() not in _STOP][:3]
    theme = " ".join(words) if words else random.choice(IDEAS)
    page = random.randint(1, 3) if not words else 1
    photos = search(theme, "photo", "all", page)
    videos = search(theme, "video", "all", page)
    mix: list[dict] = []
    ps, vs = photos["items"], videos["items"]
    random.shuffle(ps)
    random.shuffle(vs)
    while (ps or vs) and len(mix) < n:  # alternate, so both kinds show
        if vs:
            mix.append(vs.pop())
        if ps and len(mix) < n:
            mix.append(ps.pop())
    if not mix and words:  # her words found nothing: fall back to a theme
        return suggest("", n)
    return {"theme": theme, "items": mix, "notes": {**photos["notes"], **videos["notes"]}}


_STOP = {"the", "and", "for", "with", "my", "our", "your", "this", "that", "from", "seconds", "second", "end", "make",
         "video", "videos", "about", "order", "instagram", "tiktok", "women", "men", "people", "who", "are", "not", "but",
         "have", "has", "just", "very", "really", "want", "need", "like", "ad", "ads"}


# ------------------------------------------------------------------ save (download + prepare)
def _resolve(ref: str) -> tuple[dict, str]:
    """Look the item up again at its source (never trusting a link from the browser) and pick the file to fetch."""
    try:
        source, kind, sid = ref.split(":", 2)
    except ValueError:
        raise StockError("That isn't a free-library item.")
    if source not in SOURCES and not (settings.mock and source == "mock"):
        raise StockError("Unknown source.")
    if kind not in ("photo", "video") or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sid):
        raise StockError("That isn't a free-library item.")
    if settings.mock:  # tests: never reach the real sites
        return _mock(sid, kind, 1, 1, True)[0] | {"ref": ref, "source": source}, ""
    if not available(source):
        raise StockError(f"Add a {SOURCES[source]['name']} key first ({SOURCES[source]['env']}).")
    if source == "pexels":
        h = {"Authorization": _key("pexels"), **UA}
        url = f"https://api.pexels.com/videos/videos/{sid}" if kind == "video" else f"https://api.pexels.com/v1/photos/{sid}"
        r = httpx.get(url, headers=h, timeout=TIMEOUT)
        _raise(r, "Pexels")
        it = r.json()
        item = _pexels_item(it, kind)
        if kind == "video":
            files = [f for f in it.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")
                     and max(f.get("width") or 0, f.get("height") or 0) <= 1920]
            if not files:
                raise StockError("Pexels has no download for that video.")
            # closest to 1080x1920 without going over: sharp enough, quick to fetch
            best = min(files, key=lambda f: abs(max(f.get("width") or 0, f.get("height") or 0) - 1920))
            return item, best["link"]
        src = it.get("src") or {}
        return item, src.get("large2x") or src.get("original") or src.get("large", "")
    if source == "pixabay":
        url = "https://pixabay.com/api/videos/" if kind == "video" else "https://pixabay.com/api/"
        r = httpx.get(url, params={"key": _key("pixabay"), "id": sid}, headers=UA, timeout=TIMEOUT)
        _raise(r, "Pixabay")
        hits = r.json().get("hits") or []
        if not hits:
            raise StockError("Pixabay doesn't have that any more.")
        it = hits[0]
        item = _pixabay_item(it, kind)
        if kind == "video":
            v = it.get("videos") or {}
            pick = next((v[k] for k in ("large", "medium", "small", "tiny") if (v.get(k) or {}).get("url")
                         and max(v[k].get("width") or 0, v[k].get("height") or 0) <= 1920), None)
            if not pick:
                raise StockError("Pixabay has no download for that video.")
            return item, pick["url"]
        return item, it.get("largeImageURL") or it.get("webformatURL", "")
    r = httpx.get(f"https://api.openverse.org/v1/images/{sid}/", headers=UA, timeout=TIMEOUT)
    _raise(r, "Openverse")
    it = r.json()
    return _openverse_item(it), it.get("url") or ""


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def _download(url: str, dest: Path, limit: int) -> None:
    """Fetch a file from the source's own servers, checking every hop is a public host."""
    for _ in range(5):
        u = urlparse(url)
        if u.scheme not in ("https", "http") or not u.hostname or not _public_host(u.hostname):
            raise StockError("That file isn't reachable from the studio.")
        with httpx.stream("GET", url, headers=UA, timeout=httpx.Timeout(60, connect=10), follow_redirects=False) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = str(httpx.URL(url).join(r.headers["location"]))
                continue
            if r.status_code != 200:
                raise StockError(f"The site wouldn't hand over the file ({r.status_code}).")
            size = 0
            with dest.open("wb") as f:
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise StockError("That file is too big to use.")
                    f.write(chunk)
            return
    raise StockError("Too many redirects.")


def save(ref: str) -> dict:
    """Download one item and prepare it for the editor; returns the saved asset (reused if already saved)."""
    existing = db.get_stock_by_ref(ref)
    if existing and Path(existing["path"]).exists():
        return existing
    item, url = _resolve(ref)

    def fetch(d: Path) -> Path:
        if settings.mock:
            return _mock_file(d, item["kind"])
        if not url:
            raise StockError("The site gave no file for that.")
        _download(url, d / "source", MAX_VIDEO_BYTES if item["kind"] == "video" else MAX_PHOTO_BYTES)
        return d / "source"

    return _store(ref, item, fetch)


def _mock_file(d: Path, kind: str) -> Path:
    if kind == "video":
        media.run(["-f", "lavfi", "-i", "testsrc2=size=480x854:rate=30", "-t", "6", str(d / "source.mp4")])
        return d / "source.mp4"
    media.run(["-f", "lavfi", "-i", "smptebars=size=800x1000", "-frames:v", "1", str(d / "source.png")])
    return d / "source.png"


def _store(ref: str, item: dict, fetch) -> dict:
    """Fetch the file (fetch(dir) -> path) and prepare it for the editor. item['kind'] may be 'auto'."""
    asset_id = uuid.uuid4().hex[:12]
    d = settings.data_dir / "stock" / asset_id
    d.mkdir(parents=True, exist_ok=True)
    W, H = settings.width, settings.height
    threads = ["-threads", str(settings.ffmpeg_threads)]
    try:
        src = fetch(d)
        if item["kind"] == "auto":
            try:
                item["kind"] = "video" if media.is_video(src) else "photo"
            except Exception:
                raise StockError("That isn't a photo or video file. On the site, use its download button, "
                                 "then add it from your phone.")
        if item["kind"] == "video":
            out, poster = d / "clip.mp4", d / "poster.jpg"
            seconds = media.duration(src)
            media.run(["-t", str(MAX_CLIP_SECONDS), "-i", str(src), *threads, "-an",
                       "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps=30,setsar=1,format=yuv420p",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-movflags", "+faststart", str(out)])
            media.run(["-ss", str(min(1.0, max(0.0, seconds / 3))), "-i", str(out), "-frames:v", "1", "-q:v", "4", str(poster)])
            seconds = min(seconds, MAX_CLIP_SECONDS)
        else:
            out = poster = d / "photo.jpg"
            media.run(["-i", str(src), "-frames:v", "1", "-vf", "scale='min(1600,iw)':-2", "-q:v", "3", str(out)])
            media.probe(out)  # a real image, not an error page
            seconds = 0.0
    except StockError:
        _rmtree(d)
        raise
    except Exception as e:
        log.warning("Saving %s failed: %s", ref, e)
        _rmtree(d)
        raise StockError("That file couldn't be prepared. Try another one.")
    finally:
        for f in d.glob("source*"):
            f.unlink(missing_ok=True)
    credit = item.get("credit") or f"{'Video' if item['kind'] == 'video' else 'Photo'} by {item['author'] or 'unknown'} on {SOURCES.get(item['source'], {}).get('name', item['source'])}"
    if item.get("credit_needed"):
        credit = item.get("attribution") or f"{credit} ({item['license']})"
    asset = {"id": asset_id, "created": time.time(), "ref": ref, "source": item["source"], "kind": item["kind"],
             "title": (item.get("title") or "")[:200], "author": (item.get("author") or "")[:120],
             "author_url": item.get("author_url") or "", "page_url": item.get("page_url") or "",
             "license": item.get("license") or "", "license_url": item.get("license_url") or "",
             "credit": credit[:400], "credit_needed": bool(item.get("credit_needed")),
             "path": str(out), "poster": str(poster), "seconds": round(seconds, 1)}
    db.add_stock(asset)
    return asset


# ------------------------------------------------------------------ from a link, or a file from her phone
SITES = {"pexels.com": "Pexels", "pixabay.com": "Pixabay", "mixkit.co": "Mixkit", "coverr.co": "Coverr",
         "unsplash.com": "Unsplash", "videvo.net": "Videvo"}
BROWSE = [  # free sites to look around on (opened in a new tab: they can't be shown inside the app)
    {"name": "Pexels", "url": "https://www.pexels.com/videos/", "what": "Photos and videos"},
    {"name": "Pixabay", "url": "https://pixabay.com/videos/", "what": "Photos and videos"},
    {"name": "Mixkit", "url": "https://mixkit.co/free-stock-video/", "what": "Videos"},
    {"name": "Coverr", "url": "https://coverr.co/", "what": "Videos"},
    {"name": "Unsplash", "url": "https://unsplash.com/", "what": "Photos"},
]


def _site(host: str) -> str:
    host = (host or "").lower()
    return next((n for dom, n in SITES.items() if host == dom or host.endswith("." + dom)), host)


def add_link(url: str) -> dict:
    """A page or file link copied from a free site. Pexels/Pixabay pages resolve to their file; other sites
    need the file's own address (long-press the video -> Copy video address), or a download + upload."""
    url = (url or "").strip()
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise StockError("Paste a full link, starting with https://")
    site = _site(u.hostname)
    m = re.search(r"/(photos?|videos?|illustrations|vectors)/[^/]*?-?(\d{3,})/?$", u.path)
    if site in ("Pexels", "Pixabay") and m and not u.hostname.startswith(("images.", "videos.", "cdn.")):
        kind = "video" if m.group(1).startswith("video") else "photo"
        sid, source = m.group(2), site.lower()
        if available(source):
            return save(f"{source}:{kind}:{sid}")
        slug = re.sub(r"-?\d+$", "", u.path.rstrip("/").split("/")[-1]).replace("-", " ").strip().capitalize()
        if source == "pexels":  # no key needed for the file itself
            file_url = (f"https://www.pexels.com/download/video/{sid}/" if kind == "video"
                        else f"https://images.pexels.com/photos/{sid}/pexels-photo-{sid}.jpeg?auto=compress&cs=tinysrgb&w=1880")
            item = {"source": "pexels", "kind": kind, "title": slug or f"Pexels {kind}", "author": "", "page_url": url,
                    "license": "Pexels License", "license_url": "https://www.pexels.com/license/",
                    "credit": f"{'Video' if kind == 'video' else 'Photo'} from Pexels"}
            return _from_url(f"pexels:{kind}:{sid}", item, file_url, site)
        raise StockError("Add your free Pixabay key to use Pixabay links (or download it and add it from your phone).")
    # any other link has to be the file itself
    item = {"source": "link", "kind": "auto", "title": Path(u.path).stem.replace("-", " ").replace("_", " ")[:80] or site,
            "author": "", "page_url": url, "license": f"See {site}", "license_url": "", "credit": f"From {site}"}
    return _from_url("link:" + hashlib.sha1(url.encode()).hexdigest()[:16], item, url, site)


def _from_url(ref: str, item: dict, file_url: str, site: str) -> dict:
    existing = db.get_stock_by_ref(ref)
    if existing and Path(existing["path"]).exists():
        return existing

    def fetch(d: Path) -> Path:
        if settings.mock:
            return _mock_file(d, item["kind"] if item["kind"] != "auto" else "photo")
        try:
            _download(file_url, d / "source", MAX_VIDEO_BYTES)
        except StockError as e:
            raise StockError(f"{site} wouldn't hand that file over here ({e}) Download it on your phone, "
                             "then use Add from your phone.")
        head = (d / "source").read_bytes()[:400].lstrip().lower()
        if head.startswith((b"<!doctype", b"<html")):  # a web page, not the file
            raise StockError(f"That's a page, not the file itself. On {site}, long-press the video or photo and choose "
                             "Copy video address / Copy image address, or download it and use Add from your phone.")
        return d / "source"

    return _store(ref, dict(item), fetch)


def add_upload(tmp: Path, title: str = "", credit: str = "") -> dict:
    """A photo or video she downloaded from a free site (or made herself), added from her phone."""
    item = {"source": "own", "kind": "auto", "title": (title or "My file")[:120], "author": "", "page_url": "",
            "license": "Your file", "license_url": "", "credit": (credit or "Added from your phone")[:300]}

    def fetch(d: Path) -> Path:
        dest = d / ("source" + tmp.suffix.lower()[:6])
        tmp.replace(dest)
        return dest

    return _store(f"own:{uuid.uuid4().hex[:16]}", item, fetch)


def _rmtree(d: Path) -> None:
    for f in d.glob("*"):
        f.unlink(missing_ok=True)
    try:
        d.rmdir()
    except OSError:
        pass


def delete(asset_id: str) -> None:
    a = db.get_stock(asset_id)
    if not a:
        return
    db.delete_stock(asset_id)
    _rmtree(Path(a["path"]).parent)


def label(asset: dict, use: str) -> str:
    """How the script writer is told about it (it must not claim a stock shot is her product)."""
    what = "photo" if asset["kind"] == "photo" else "video clip"
    if use == "product":
        return f"free stock {what} used as the product: {asset['title']}"
    return f"free stock {what} for a cutaway (mood or setting, not the product itself): {asset['title']}"
