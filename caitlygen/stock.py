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
import threading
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
    "unsplash": {"name": "Unsplash", "kinds": ("photo",), "home": "https://unsplash.com", "env": "UNSPLASH_ACCESS_KEY",
                 "get": "unsplash.com/developers"},
    "openverse": {"name": "Openverse", "kinds": ("photo",), "home": "https://openverse.org", "env": "", "get": ""},
    "wikimedia": {"name": "Wikimedia Commons", "kinds": ("photo", "video"), "home": "https://commons.wikimedia.org",
                  "env": "", "get": ""},
}
KEYLESS = ("openverse", "wikimedia")
UNSPLASH_UTM = "utm_source=caitlygen&utm_medium=referral"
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
    return settings.mock or source in KEYLESS or bool(_key(source))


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
    params = {"q": q[:200], "page_size": min(n, 20), "page": page, "license": "cc0,pdm,by", "mature": "false"}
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


# ------------------------------------------------------------------ Unsplash (photos, free key)
def _unsplash(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    if kind != "photo":
        return []
    params = {"query": q[:100], "per_page": min(n, 30), "page": page, "content_filter": "high",
              **({"orientation": "portrait"} if portrait else {})}
    r = httpx.get("https://api.unsplash.com/search/photos", params=params,
                  headers={"Authorization": f"Client-ID {_key('unsplash')}", "Accept-Version": "v1", **UA}, timeout=TIMEOUT)
    _raise(r, "Unsplash")
    return [_unsplash_item(it) for it in r.json().get("results", [])]


def _unsplash_item(it: dict) -> dict:
    user, urls, links = it.get("user") or {}, it.get("urls") or {}, it.get("links") or {}
    name = user.get("name") or "an Unsplash photographer"
    title = (it.get("alt_description") or it.get("description") or "Unsplash photo").strip().capitalize()
    return {"ref": f"unsplash:photo:{it['id']}", "source": "unsplash", "kind": "photo",
            "thumb": urls.get("small") or urls.get("thumb", ""), "preview": urls.get("regular") or urls.get("small", ""),
            "w": it.get("width"), "h": it.get("height"), "duration": None, "title": title[:120],
            "author": name, "author_url": f"{(user.get('links') or {}).get('html', 'https://unsplash.com')}?{UNSPLASH_UTM}",
            "page_url": f"{links.get('html', 'https://unsplash.com')}?{UNSPLASH_UTM}",
            "license": "Unsplash License", "license_url": "https://unsplash.com/license", "credit_needed": False,
            "credit": f"Photo by {name} on Unsplash"}


# ------------------------------------------------------------------ Wikimedia Commons (photos + videos, no key)
WIKI_API = "https://commons.wikimedia.org/w/api.php"
FREE_LICENCES = ("cc0", "public domain", "pd", "cc by 1", "cc by 2", "cc by 3", "cc by 4", "cc-by-1", "cc-by-2",
                 "cc-by-3", "cc-by-4", "no restrictions")


def _wiki_ok(lic: str) -> bool:
    """Only licences with no share-alike / non-commercial strings attached: an ad mustn't inherit a licence."""
    lic = (lic or "").lower()
    return bool(lic) and "sa" not in re.split(r"[\s-]+", lic) and "nc" not in re.split(r"[\s-]+", lic) \
        and "gfdl" not in lic and any(lic.startswith(x) or x in lic for x in FREE_LICENCES)


def _strip_html(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", t or "")).strip()


def _wiki_query(extra: dict, kind: str) -> list[dict]:
    if kind == "video":
        props = {"prop": "videoinfo", "viprop": "url|size|mime|extmetadata|derivatives", "viurlwidth": 400}
    else:
        props = {"prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 400}
    r = httpx.get(WIKI_API, params={"action": "query", "format": "json", "formatversion": 2, **props, **extra},
                  headers=UA, timeout=TIMEOUT)
    _raise(r, "Wikimedia Commons")
    pages = (r.json().get("query") or {}).get("pages") or []
    out = []
    for pg in sorted(pages, key=lambda x: x.get("index", 0)):
        info = (pg.get("videoinfo") if kind == "video" else pg.get("imageinfo")) or []
        if not info:
            continue
        it = _wiki_item(pg, info[0], kind)
        if it:
            out.append(it)
    return out


def _wiki_item(pg: dict, info: dict, kind: str) -> dict | None:
    meta = info.get("extmetadata") or {}
    lic = _strip_html((meta.get("LicenseShortName") or {}).get("value", ""))
    if not _wiki_ok(lic):
        return None
    mime = info.get("mime", "")
    if kind == "video" and not mime.startswith("video/"):
        return None
    if kind == "photo" and mime not in ("image/jpeg", "image/png", "image/webp"):
        return None
    title = re.sub(r"^File:|\.[A-Za-z0-9]+$", "", pg.get("title", "")).replace("_", " ")
    author = _strip_html((meta.get("Artist") or {}).get("value", ""))[:120] or "unknown"
    public = any(x in lic.lower() for x in ("cc0", "public domain", "no restrictions")) or lic.lower() == "pd"
    page = info.get("descriptionurl") or f"https://commons.wikimedia.org/?curid={pg.get('pageid')}"
    item = {"ref": f"wikimedia:{kind}:{pg.get('pageid')}", "source": "wikimedia", "kind": kind,
            "thumb": info.get("thumburl", ""), "preview": info.get("thumburl", "") if kind == "video" else info.get("thumburl", ""),
            "w": info.get("width"), "h": info.get("height"), "duration": info.get("duration"),
            "title": title[:120] or "Wikimedia Commons", "author": author, "author_url": "", "page_url": page,
            "license": lic, "license_url": (meta.get("LicenseUrl") or {}).get("value", ""),
            "credit_needed": not public,
            "attribution": f"“{title}” by {author}, {lic}, via Wikimedia Commons" if not public else ""}
    if kind == "video":
        ders = [d for d in info.get("derivatives") or [] if d.get("src") and 0 < (d.get("height") or 0) <= 1080]
        best = min(ders, key=lambda d: abs((d.get("height") or 0) - 720), default=None)
        item["file"] = (best or {}).get("src") or (info.get("url") if (info.get("size") or 0) < MAX_VIDEO_BYTES else "")
        item["preview"] = (min(ders, key=lambda d: d.get("height") or 9999, default={}) or {}).get("src", "") or item["file"]
        if not item["file"]:
            return None
    else:
        item["file"] = info.get("thumburl", "").replace("/400px-", "/1600px-") if (info.get("width") or 0) > 1600 else info.get("url", "")
        item["preview"] = info.get("thumburl", "").replace("/400px-", "/800px-") if (info.get("width") or 0) > 800 else info.get("url", "")
    return item


def _wikimedia(q: str, kind: str, page: int, n: int, portrait: bool) -> list[dict]:
    want = "filetype:video" if kind == "video" else "filetype:bitmap"
    # ask for more than needed: files with share-alike licences are left out afterwards
    items = _wiki_query({"generator": "search", "gsrsearch": f"{q[:100]} {want}", "gsrnamespace": 6,
                         "gsrlimit": min(n * 3, 50), "gsroffset": (page - 1) * min(n * 3, 50)}, kind)
    return items[:n]


SEARCHERS = {"pexels": _pexels, "pixabay": _pixabay, "unsplash": _unsplash, "openverse": _openverse,
             "wikimedia": _wikimedia}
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

    with ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(one, ready))
    items: list[dict] = []
    lists = [results.get(s, []) for s in ready]
    for row in range(max((len(x) for x in lists), default=0)):  # take turns, so no source drowns the others
        items += [x[row] for x in lists if row < len(x)]
    seen = {a["ref"] for a in db.list_stock()}
    for it in items:
        it["saved"] = it["ref"] in seen
    return {"items": items, "notes": notes, "more": any(len(x) >= min(per, 20) for x in lists)}


_STOP = {"the", "and", "for", "with", "my", "our", "your", "this", "that", "from", "seconds", "second", "end", "make",
         "video", "videos", "about", "order", "instagram", "tiktok", "women", "men", "people", "who", "are", "not", "but",
         "have", "has", "just", "very", "really", "want", "need", "like", "ad", "ads", "ladies", "girls", "boys",
         "students", "kids", "sell", "selling", "sells", "offer", "handmade", "natural", "new", "best", "buy", "now", "today", "link", "bio", "dms", "dm"}

# What her idea is about -> what to show. (pattern, product searches, what people do with it)
CATEGORIES = [
    (r"shea|butter|cream|lotion|serum|skin|soap|balm|moistur|body oil|glow", ["skincare jar", "natural cosmetics"], "applying cream"),
    (r"makeup|make-up|lipstick|lip gloss|lipgloss|foundation|lash|brow|nail", ["makeup products", "lipstick"], "applying makeup"),
    (r"hair|wig|braid|shampoo|conditioner", ["hair care products", "hair oil bottle"], "hair care"),
    (r"perfume|fragrance|scent|cologne", ["perfume bottle"], "wearing perfume"),
    (r"sneaker|shoe|heel|sandal|slipper", ["sneakers", "shoes"], "walking"),
    (r"bag|purse|tote", ["handbag"], "carrying handbag"),
    (r"jewel|ring|necklace|bracelet|earring|bead|gold", ["gold jewelry", "necklace"], "wearing jewelry"),
    (r"dress|cloth|fashion|shirt|ankara|fabric|outfit|wear|gown|abaya", ["clothing rack", "fashion flat lay"], "fashion"),
    (r"juice|smoothie|drink|zobo|tea|coffee", ["fresh juice bottle", "drink"], "drinking"),
    (r"food|snack|cake|bake|chin chin|cookie|bread|meal|spice|pepper|sauce|chops|pastry", ["homemade snacks", "food"], "eating"),
    (r"candle|diffuser|home|decor", ["scented candle", "home decor"], "relaxing at home"),
    (r"phone|gadget|charger|earbud|headphone|laptop", ["phone accessories", "gadgets"], "using phone"),
    (r"baby|diaper|toddler", ["baby products"], "with baby"),
    (r"gym|fitness|workout|protein", ["fitness gear"], "working out"),
]
AUDIENCE = [
    (r"women|ladies|lady|woman|female|her\b", "woman"), (r"girls|teen", "young woman"), (r"mothers|moms|mums|mum|mom", "mother"),
    (r"men\b|guys|man\b|male|gentlemen", "man"), (r"boys", "young man"), (r"kids|children|child", "child"),
    (r"babies|baby", "mother and baby"), (r"students", "student"), (r"brides|bride|wedding", "bride"), (r"couples", "couple"),
]
PEOPLE_IDEAS = ["woman smiling", "friends laughing", "happy customer", "woman shopping", "man using phone",
                "mother and child", "woman applying cream", "couple laughing", "people dancing", "woman unboxing"]
PRODUCT_IDEAS = ["skincare jar", "perfume bottle", "gift box", "sneakers", "handbag", "gold jewelry", "scented candle",
                 "cosmetics flat lay", "fresh juice bottle", "homemade snacks"]


def themes(q: str, mode: str) -> list[str]:
    """Searches that fit her idea: people for cutaways, or product shots."""
    import random

    text = (q or "").lower()
    if not re.search(r"[a-z]{3,}", text):
        pool = PEOPLE_IDEAS if mode == "people" else PRODUCT_IDEAS
        return random.sample(pool, 2)
    cat = next((c for c in CATEGORIES if re.search(c[0], text)), None)
    who = next((w for pat, w in AUDIENCE if re.search(r"\b(?:for|to)\b[^.]*\b(?:" + pat + ")", text)), "")
    if mode == "people":
        person = who or "woman"
        action = cat[2] if cat else "smiling"
        return [f"{person} {action}", f"happy {person} smiling"]
    m = re.search(r"\bmy ((?:[a-z']+ ){0,3}?[a-z']+)(?=\s*(?:[.,!;:]|\bfor\b|\bthat\b|\bwhich\b|\bwith\b|\bis\b|\band\b|$))", text)
    phrase = m.group(1).strip() if m else ""
    phrase = re.sub(r"^(?:new|brand new|own|homemade|handmade|natural|organic)\s+", "", phrase)
    if not phrase:
        words = [w for w in re.findall(r"[a-z]{3,}", text) if w not in _STOP]
        phrase = " ".join(words[:2])
    found = [phrase] if phrase else []
    found += cat[1] if cat else []
    return list(dict.fromkeys(x for x in found if x))[:3] or random.sample(PRODUCT_IDEAS, 2)


def suggest(q: str = "", n: int = 10, mode: str = "people") -> dict:
    """A handful of free photos and videos for Studio. mode='people': people for cutaways (videos and photos);
    mode='products': product shots (photos). Steered by her idea's words, else a random theme."""
    import random

    mode = "products" if mode == "products" else "people"
    picks = themes(q, mode)
    page = 1 if q and q.strip() else random.randint(1, 3)
    pools: list[list[dict]] = []
    notes: dict[str, str] = {}
    for i, theme in enumerate(picks[:2]):
        kinds = ("video", "photo") if mode == "people" else ("photo",)
        for kind in kinds:
            r = search(theme, kind, "all", page if i == 0 else 1)
            notes.update(r["notes"])
            items = r["items"][:]
            random.shuffle(items)
            pools.append(items)
    mix: list[dict] = []
    seen: set[str] = set()
    while any(pools) and len(mix) < n:  # take turns between themes and kinds
        for pool in pools:
            while pool:
                it = pool.pop()
                if it["ref"] not in seen:
                    seen.add(it["ref"])
                    mix.append(it)
                    break
            if len(mix) >= n:
                break
    if not mix and q and q.strip():  # her words found nothing: fall back to a theme
        return suggest("", n, mode)
    return {"theme": picks[0], "themes": picks, "mode": mode, "items": mix, "notes": notes}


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
    if source == "unsplash":
        h = {"Authorization": f"Client-ID {_key('unsplash')}", "Accept-Version": "v1", **UA}
        r = httpx.get(f"https://api.unsplash.com/photos/{sid}", headers=h, timeout=TIMEOUT)
        _raise(r, "Unsplash")
        it = r.json()
        # Unsplash asks apps to report each use through its download endpoint, which also hands over the file link
        dl = (it.get("links") or {}).get("download_location")
        file_url = ""
        if dl:
            d = httpx.get(dl, headers=h, timeout=TIMEOUT)
            if d.status_code == 200:
                file_url = d.json().get("url", "")
        file_url = file_url or (it.get("urls") or {}).get("full", "")
        if file_url:
            file_url += ("&" if "?" in file_url else "?") + "w=1600&q=85&fm=jpg"
        return _unsplash_item(it), file_url
    if source == "wikimedia":
        if not sid.isdigit():
            raise StockError("That isn't a Wikimedia Commons file.")
        items = _wiki_query({"pageids": sid}, kind)
        if not items:
            raise StockError("That Wikimedia file isn't one the app can use (its licence asks for share-alike, "
                             "or it isn't a photo or video).")
        return items[0], items[0]["file"]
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


_preview_lock = threading.Lock()
PREVIEW_SECONDS = 8
MAX_PREVIEWS = 60


def preview_file(ref: str) -> Path:
    """A short, small MP4 of a video that iPhones can't play as it comes (Wikimedia's WebM/OGV), made once and kept."""
    if not re.fullmatch(r"[a-z]+:video:[A-Za-z0-9_-]{1,64}", ref or ""):
        raise StockError("Previews are for videos.")
    d = settings.data_dir / "stock" / "previews"
    d.mkdir(parents=True, exist_ok=True)
    out = d / (hashlib.sha1(ref.encode()).hexdigest()[:20] + ".mp4")
    if out.exists():
        return out
    with _preview_lock:  # one at a time on a small server
        if out.exists():
            return out
        src = d / (out.stem + ".src")
        try:
            if settings.mock:
                media.run(["-f", "lavfi", "-i", "testsrc2=size=480x270:rate=30", "-t", "3", "-c:v", "libvpx-vp9",
                           "-b:v", "200k", "-f", "webm", str(src)])
            else:
                item, url = _resolve(ref)
                _download(item.get("preview") or url, src, 80 * 1024 * 1024)
            media.run(["-t", str(PREVIEW_SECONDS), "-i", str(src), "-threads", str(settings.ffmpeg_threads), "-an",
                       "-vf", "scale=-2:'min(480,ih)',fps=24,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                       "-crf", "28", "-movflags", "+faststart", str(out)])
        except StockError:
            raise
        except Exception as e:
            log.warning("Preview of %s failed: %s", ref, e)
            out.unlink(missing_ok=True)
            raise StockError("Couldn't make a preview of that one. You can still use it.")
        finally:
            src.unlink(missing_ok=True)
        old = sorted(d.glob("*.mp4"), key=lambda f: f.stat().st_mtime)
        for f in old[:-MAX_PREVIEWS]:
            f.unlink(missing_ok=True)
    return out


def look_prompt(ref: str = "", asset_id: str = "") -> str:
    """How a new, made-up presenter in this shot's style should look (Claude describes clothes, hair, setting;
    never the face). Falls back to the title when Claude isn't available."""
    from .providers import llm

    saved = db.get_stock(asset_id) if asset_id else None
    if saved and Path(saved.get("poster") or "").exists():  # a saved item (any source, incl. her phone): its still
        fallback = f"a person like in a stock shot of '{saved.get('title') or 'a person'}', friendly expression, natural light"
        try:
            return llm.presenter_look(Path(saved["poster"]), saved.get("title") or "")
        except Exception as e:
            log.info("Look description fell back to the title: %s", e)
            return fallback
    if not ref:
        raise StockError("Pick a photo or video first.")
    item, _ = _resolve(ref)
    fallback = f"a person like in a stock shot of '{item.get('title') or 'a person'}', friendly expression, natural light"
    thumb = item.get("thumb") or ""
    d = settings.data_dir / "stock" / "looks"
    d.mkdir(parents=True, exist_ok=True)
    still = d / (hashlib.sha1(ref.encode()).hexdigest()[:20] + ".jpg")
    try:
        if settings.mock:
            media.run(["-f", "lavfi", "-i", "color=c=0x996655:s=320x480", "-frames:v", "1", str(still)])
        elif not still.exists():
            if not thumb.startswith("http"):
                return fallback
            raw = d / (still.stem + ".src")
            _download(thumb, raw, 8 * 1024 * 1024)
            media.run(["-i", str(raw), "-frames:v", "1", "-vf", "scale='min(768,iw)':-2", str(still)])
            raw.unlink(missing_ok=True)
        return llm.presenter_look(still, item.get("title") or "")
    except Exception as e:
        log.info("Look description fell back to the title: %s", e)
        return fallback


def needs_preview(item: dict) -> bool:
    """Videos whose own preview an iPhone can't play."""
    return item.get("kind") == "video" and item.get("source") == "wikimedia"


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
         "unsplash.com": "Unsplash", "videvo.net": "Videvo", "commons.wikimedia.org": "Wikimedia Commons"}
BROWSE = [  # free sites to look around on (opened in a new tab: they can't be shown inside the app)
    {"name": "Pexels", "url": "https://www.pexels.com/videos/", "what": "Photos and videos"},
    {"name": "Pixabay", "url": "https://pixabay.com/videos/", "what": "Photos and videos"},
    {"name": "Mixkit", "url": "https://mixkit.co/free-stock-video/", "what": "Videos"},
    {"name": "Coverr", "url": "https://coverr.co/", "what": "Videos"},
    {"name": "Unsplash", "url": "https://unsplash.com/", "what": "Photos"},
    {"name": "Wikimedia", "url": "https://commons.wikimedia.org/wiki/Main_Page", "what": "Photos and videos"},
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
    if site == "Unsplash":
        um = re.search(r"/photos/(?:[^/]*-)?([A-Za-z0-9_-]{11})/?$", u.path)
        if um and available("unsplash"):
            return save(f"unsplash:photo:{um.group(1)}")
        raise StockError("Add your free Unsplash key to use Unsplash links (or download it and add it from your phone).")
    if site == "Wikimedia Commons":
        wm = re.search(r"/wiki/(File:[^?#]+)", u.path)
        if not wm:
            raise StockError("Paste the link of a file page on Wikimedia Commons (it has File: in it).")
        from urllib.parse import unquote
        title = unquote(wm.group(1))
        if settings.mock:
            return save("wikimedia:photo:1")
        for kind in ("video", "photo"):
            items = _wiki_query({"titles": title}, kind)
            if items:
                return save(items[0]["ref"])
        raise StockError("That Wikimedia file can't be used here: its licence asks for share-alike, "
                         "or it isn't a photo or video.")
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
