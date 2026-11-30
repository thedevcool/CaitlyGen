"""Socials: connect TikTok, Instagram and Facebook once, then post finished videos with captions Claude writes
for each platform.

  instagram  Instagram API with Instagram Login: publishes a Reel from a signed public link to the video.
             Needs an Instagram Professional (Business) account.
  facebook   Pages API with Facebook Login: publishes a Reel to a Facebook Page she manages.
  tiktok     Content Posting API, "upload" (video.upload): sends the video to her TikTok inbox as a draft;
             she adds the caption and posts it in the TikTok app (drafts can't carry a caption).
  whatsapp   No posting API exists for Status: the phone's share sheet sends the video and caption (browser side).

Login tokens are stored encrypted (key in CG_SECRET_KEY, or data/secret.key) and renewed before they expire.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

import httpx

from . import db, vault
from .config import settings

log = logging.getLogger("caitlygen.social")

GRAPH_V = os.getenv("CG_META_GRAPH_VERSION", "v23.0")
PLATFORMS = {
    "tiktok": {"label": "TikTok", "env": ("CG_TIKTOK_CLIENT_KEY", "CG_TIKTOK_CLIENT_SECRET"), "mode": "drafts"},
    "instagram": {"label": "Instagram", "env": ("CG_IG_APP_ID", "CG_IG_APP_SECRET"), "mode": "post"},
    "facebook": {"label": "Facebook", "env": ("CG_META_APP_ID", "CG_META_APP_SECRET"), "mode": "post"},
}
SHARE_ONLY = {"whatsapp": "WhatsApp", "x": "X"}  # captions + the share sheet; no auto-posting (yet)
IG_SCOPES = "instagram_business_basic,instagram_business_content_publish"
FB_SCOPES = "pages_show_list,pages_read_engagement,pages_manage_posts"
TT_SCOPES = "user.info.basic,video.upload"
STATE_TTL = 15 * 60


class SocialError(RuntimeError):
    """A problem to show her in plain words."""


# ------------------------------------------------------------------ HTTP (one place, so tests can stand in)
def _get(url: str, **kw) -> httpx.Response:
    return httpx.get(url, timeout=kw.pop("timeout", 30), **kw)


def _post(url: str, **kw) -> httpx.Response:
    return httpx.post(url, timeout=kw.pop("timeout", 60), **kw)


def _put(url: str, **kw) -> httpx.Response:
    return httpx.put(url, timeout=kw.pop("timeout", 300), **kw)


def _json(r: httpx.Response, what: str) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {}
    err = data.get("error") if isinstance(data, dict) else None
    if r.status_code >= 400 or (isinstance(err, dict) and err.get("code") not in (None, "ok")):
        msg = ""
        if isinstance(err, dict):
            msg = err.get("message") or err.get("error_user_msg") or err.get("code") or ""
        elif isinstance(err, str):
            msg = data.get("error_description") or data.get("error_message") or err
        raise SocialError(f"{what} failed ({r.status_code}): {str(msg or r.text)[:240]}")
    return data


# ------------------------------------------------------------------ encrypted token store
def _fernet():
    from cryptography.fernet import Fernet
    key = os.getenv("CG_SECRET_KEY", "").strip()
    if not key:
        kf = settings.data_dir / "secret.key"
        if not kf.exists():
            kf.parent.mkdir(parents=True, exist_ok=True)
            kf.write_bytes(Fernet.generate_key())
            os.chmod(kf, 0o600)
        key = kf.read_text().strip()
    return Fernet(key.encode())


def _save(platform: str, tokens: dict, account: dict, **extra) -> None:
    db.set_kv(f"social:{platform}", {"enc": _fernet().encrypt(json.dumps(tokens).encode()).decode(),
                                     "account": account, "connected_at": time.time(), **extra})


def _load(platform: str) -> tuple[dict, dict] | None:
    rec = db.get_kv(f"social:{platform}")
    if not rec or not rec.get("enc"):
        return None
    try:
        tokens = json.loads(_fernet().decrypt(rec["enc"].encode()))
    except Exception:  # key changed: the login has to be made again
        return None
    return tokens, rec


def disconnect(platform: str) -> None:
    db.set_kv(f"social:{platform}", None)


def configured(platform: str) -> bool:
    return settings.mock or all(os.getenv(k, "").strip() for k in PLATFORMS[platform]["env"])


def _creds(platform: str) -> tuple[str, str]:
    a, b = PLATFORMS[platform]["env"]
    return os.getenv(a, "").strip(), os.getenv(b, "").strip()


def redirect_uri(platform: str) -> str:
    return f"{settings.base_url.rstrip('/')}/social/{platform}/callback"


def status() -> list[dict]:
    out = []
    for key, cfg in PLATFORMS.items():
        loaded = _load(key)
        rec = loaded[1] if loaded else (db.get_kv(f"social:{key}") or {})
        out.append({"key": key, "label": cfg["label"], "mode": cfg["mode"], "configured": configured(key),
                    "connected": bool(loaded), "account": (loaded[1]["account"] if loaded else {}),
                    "needs_pick": bool(rec.get("pages")) and not loaded, "redirect_uri": redirect_uri(key),
                    "env": cfg["env"]})
    return out


def connected() -> list[str]:
    return [s["key"] for s in status() if s["connected"]]


# ------------------------------------------------------------------ connecting (OAuth)
def start_url(platform: str) -> str:
    if platform not in PLATFORMS:
        raise SocialError("Unknown platform.")
    if not configured(platform):
        a, b = PLATFORMS[platform]["env"]
        raise SocialError(f"{PLATFORMS[platform]['label']} isn't set up on the server yet: add {a} and {b} to .env and restart.")
    state = secrets.token_urlsafe(24)
    db.set_kv(f"social_state:{state}", {"platform": platform, "at": time.time()})
    cid, _ = _creds(platform)
    ru = redirect_uri(platform)
    if settings.mock:
        return f"/social/{platform}/callback?code=test-code&state={state}"
    if platform == "instagram":
        return "https://www.instagram.com/oauth/authorize?" + urlencode(
            {"client_id": cid, "redirect_uri": ru, "response_type": "code", "scope": IG_SCOPES, "state": state})
    if platform == "facebook":
        return f"https://www.facebook.com/{GRAPH_V}/dialog/oauth?" + urlencode(
            {"client_id": cid, "redirect_uri": ru, "response_type": "code", "scope": FB_SCOPES, "state": state})
    return "https://www.tiktok.com/v2/auth/authorize/?" + urlencode(
        {"client_key": cid, "redirect_uri": ru, "response_type": "code", "scope": TT_SCOPES, "state": state})


def finish(platform: str, code: str, state: str) -> str:
    """Handle the provider's redirect. Returns a short message for the Socials page."""
    rec = db.get_kv(f"social_state:{state}") if state else None
    db.set_kv(f"social_state:{state}", None)
    if not rec or rec.get("platform") != platform or time.time() - rec["at"] > STATE_TTL:
        raise SocialError("That sign-in link expired or didn't come from here. Tap Connect again.")
    if not code:
        raise SocialError("The sign-in was cancelled.")
    if settings.mock:
        _save(platform, {"access_token": f"test-{platform}", "expires_at": time.time() + 60 * 86400},
              {"id": "123", "name": f"Test {PLATFORMS[platform]['label']}", "username": "test"})
        return f"{PLATFORMS[platform]['label']} connected (test mode)."
    return {"instagram": _finish_instagram, "facebook": _finish_facebook, "tiktok": _finish_tiktok}[platform](code)


def _finish_instagram(code: str) -> str:
    cid, sec = _creds("instagram")
    short = _json(_post("https://api.instagram.com/oauth/access_token", data={
        "client_id": cid, "client_secret": sec, "grant_type": "authorization_code",
        "redirect_uri": redirect_uri("instagram"), "code": code}), "Instagram sign-in")
    short = (short.get("data") or [short])[0]
    long = _json(_get("https://graph.instagram.com/access_token", params={
        "grant_type": "ig_exchange_token", "client_secret": sec, "access_token": short["access_token"]}), "Instagram token")
    me = _json(_get(f"https://graph.instagram.com/{GRAPH_V}/me", params={
        "fields": "user_id,username,account_type", "access_token": long["access_token"]}), "Instagram account")
    _save("instagram", {"access_token": long["access_token"], "expires_at": time.time() + int(long.get("expires_in", 5184000))},
          {"id": str(me.get("user_id") or me.get("id") or short.get("user_id")), "name": me.get("username", ""),
           "username": me.get("username", ""), "type": me.get("account_type", "")})
    return f"Instagram connected as @{me.get('username', '')}."


def _finish_facebook(code: str) -> str:
    cid, sec = _creds("facebook")
    base = f"https://graph.facebook.com/{GRAPH_V}"
    short = _json(_get(f"{base}/oauth/access_token", params={
        "client_id": cid, "client_secret": sec, "redirect_uri": redirect_uri("facebook"), "code": code}), "Facebook sign-in")
    long = _json(_get(f"{base}/oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": cid, "client_secret": sec,
        "fb_exchange_token": short["access_token"]}), "Facebook token")
    pages = _json(_get(f"{base}/me/accounts", params={"fields": "id,name,access_token",
                                                     "access_token": long["access_token"]}), "Facebook Pages").get("data", [])
    if not pages:
        raise SocialError("No Facebook Page came through. Facebook only lets apps post to Pages you manage: "
                          "create a Page (or tick it when Facebook asks which Pages to share), then connect again.")
    if len(pages) == 1:
        return pick_page(pages[0]["id"], pages)
    enc = _fernet().encrypt(json.dumps(pages).encode()).decode()
    db.set_kv("social:facebook", {"pages": enc, "page_names": [{"id": p["id"], "name": p["name"]} for p in pages]})
    return "Choose which Facebook Page to post to."


def page_choices() -> list[dict]:
    rec = db.get_kv("social:facebook") or {}
    return rec.get("page_names", []) if rec.get("pages") else []


def pick_page(page_id: str, pages: list[dict] | None = None) -> str:
    if pages is None:
        rec = db.get_kv("social:facebook") or {}
        if not rec.get("pages"):
            raise SocialError("Connect Facebook again to choose a Page.")
        pages = json.loads(_fernet().decrypt(rec["pages"].encode()))
    page = next((p for p in pages if p["id"] == page_id), None)
    if not page:
        raise SocialError("That Page isn't one of yours. Connect Facebook again.")
    _save("facebook", {"access_token": page["access_token"]}, {"id": page["id"], "name": page["name"], "username": ""})
    return f"Facebook connected to the Page “{page['name']}”."


def _finish_tiktok(code: str) -> str:
    cid, sec = _creds("tiktok")
    tok = _json(_post("https://open.tiktokapis.com/v2/oauth/token/", data={
        "client_key": cid, "client_secret": sec, "code": code, "grant_type": "authorization_code",
        "redirect_uri": redirect_uri("tiktok")}, headers={"Content-Type": "application/x-www-form-urlencoded"}), "TikTok sign-in")
    if "video.upload" not in tok.get("scope", "video.upload"):
        raise SocialError("TikTok didn't grant permission to upload videos. Connect again and allow it.")
    info = _json(_get("https://open.tiktokapis.com/v2/user/info/", params={"fields": "open_id,display_name"},
                      headers={"Authorization": f"Bearer {tok['access_token']}"}), "TikTok account")
    user = (info.get("data") or {}).get("user") or {}
    _save("tiktok", {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token", ""),
                     "expires_at": time.time() + int(tok.get("expires_in", 86400)),
                     "refresh_expires_at": time.time() + int(tok.get("refresh_expires_in", 31536000))},
          {"id": tok.get("open_id", ""), "name": user.get("display_name", ""), "username": ""})
    return f"TikTok connected{(' as ' + user['display_name']) if user.get('display_name') else ''}."


def _token(platform: str) -> tuple[str, dict]:
    """A valid access token, renewed if it's close to expiring."""
    loaded = _load(platform)
    if not loaded:
        raise SocialError(f"{PLATFORMS[platform]['label']} isn't connected. Connect it on the Socials page.")
    tokens, rec = loaded
    exp = tokens.get("expires_at") or 0
    if settings.mock or not exp or exp - time.time() > 15 * 86400 or (platform == "tiktok" and exp - time.time() > 600):
        return tokens["access_token"], rec["account"]
    try:
        if platform == "instagram":
            r = _json(_get("https://graph.instagram.com/refresh_access_token", params={
                "grant_type": "ig_refresh_token", "access_token": tokens["access_token"]}), "Instagram token renewal")
            tokens.update(access_token=r["access_token"], expires_at=time.time() + int(r.get("expires_in", 5184000)))
        elif platform == "tiktok":
            cid, sec = _creds("tiktok")
            r = _json(_post("https://open.tiktokapis.com/v2/oauth/token/", data={
                "client_key": cid, "client_secret": sec, "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"]}, headers={"Content-Type": "application/x-www-form-urlencoded"}),
                "TikTok token renewal")
            tokens.update(access_token=r["access_token"], refresh_token=r.get("refresh_token", tokens["refresh_token"]),
                          expires_at=time.time() + int(r.get("expires_in", 86400)))
        _save(platform, tokens, rec["account"])
    except SocialError:
        if exp < time.time():
            raise SocialError(f"The {PLATFORMS[platform]['label']} login has expired. Connect it again on the Socials page.")
    return tokens["access_token"], rec["account"]


# ------------------------------------------------------------------ posting
def _video(job: dict) -> tuple[Path, str]:
    """The latest version's file and a signed public link to it (for Meta to fetch)."""
    from . import umi
    vs = vault.versions(job)
    if not vs:
        raise SocialError("This video has no finished file yet.")
    n = vs[-1]["n"]
    f = vault.version_file(job, n)
    if not f:
        raise SocialError("The video file is missing.")
    return f, umi.signed_url(f"/share/{job['id']}/video/{n}", ttl=6 * 3600)


def _post_instagram(job: dict, text: str) -> dict:
    token, acct = _token("instagram")
    _, url = _video(job)
    base = f"https://graph.instagram.com/{GRAPH_V}"
    c = _json(_post(f"{base}/{acct['id']}/media", data={"media_type": "REELS", "video_url": url, "caption": text,
                                                         "share_to_feed": "true", "access_token": token}), "Instagram upload")
    for _ in range(72):  # Instagram fetches and processes the video: up to ~6 minutes
        st = _json(_get(f"{base}/{c['id']}", params={"fields": "status_code,status", "access_token": token}), "Instagram processing")
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise SocialError(f"Instagram couldn't process the video: {st.get('status', 'unknown error')}")
        time.sleep(0 if settings.mock else 5)
    else:
        raise SocialError("Instagram is still processing the video after 6 minutes. Try again later.")
    pub = _json(_post(f"{base}/{acct['id']}/media_publish", data={"creation_id": c["id"], "access_token": token}), "Instagram publish")
    link = ""
    try:
        link = _json(_get(f"{base}/{pub['id']}", params={"fields": "permalink", "access_token": token}), "Instagram link").get("permalink", "")
    except SocialError:
        pass
    return {"status": "posted", "id": pub["id"], "url": link}


def _post_facebook(job: dict, text: str) -> dict:
    token, acct = _token("facebook")
    _, url = _video(job)
    base = f"https://graph.facebook.com/{GRAPH_V}/{acct['id']}/video_reels"
    start = _json(_post(base, data={"upload_phase": "start", "access_token": token}), "Facebook upload start")
    vid = start["video_id"]
    up = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH_V}/{vid}"
    _json(_post(up, headers={"Authorization": f"OAuth {token}", "file_url": url}), "Facebook upload")
    _json(_post(base, data={"upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
                            "description": text, "access_token": token}), "Facebook publish")
    return {"status": "posted", "id": vid, "url": f"https://www.facebook.com/reel/{vid}"}


def _post_tiktok(job: dict, text: str) -> dict:
    token, _ = _token("tiktok")
    f, _ = _video(job)
    size = f.stat().st_size
    chunk = size if size <= 64 << 20 else 10 << 20
    count = max(1, size // chunk)
    init = _json(_post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/",
                       headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
                       json={"source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                                             "total_chunk_count": count}}), "TikTok upload start")
    data = init.get("data") or {}
    with f.open("rb") as fh:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1
            fh.seek(start)
            body = fh.read(end - start + 1)
            r = _put(data["upload_url"], content=body, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(body)), "Content-Range": f"bytes {start}-{end}/{size}"})
            if r.status_code >= 300:
                raise SocialError(f"TikTok upload failed ({r.status_code}).")
    return {"status": "drafted", "id": data.get("publish_id", ""), "url": "",
            "note": "Sent to your TikTok drafts: open TikTok, tap the notification, paste the caption, switch on the "
                    "AI-generated label, and post."}


_POSTERS = {"instagram": _post_instagram, "facebook": _post_facebook, "tiktok": _post_tiktok}
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caitlygen-social")
_lock = threading.Lock()


def _set(job_id: str, platform: str, **fields) -> None:
    with _lock:
        job = db.get_job(job_id)
        data = job["data"]
        posts = data.setdefault("social", {}).setdefault("posts", {})
        posts[platform] = {**posts.get(platform, {}), **fields, "at": time.time()}
        db.update_job(job_id, data=data)


def _run(job_id: str, platform: str, text: str) -> None:
    _set(job_id, platform, status="posting", error="")
    try:
        job = db.get_job(job_id)
        if settings.mock:
            res = {"status": "drafted" if platform == "tiktok" else "posted", "id": "test",
                   "url": "" if platform == "tiktok" else f"https://example.test/{platform}/{job_id}"}
        else:
            res = _POSTERS[platform](job, text)
        _set(job_id, platform, **res)
        db.add_event(job_id, "posted")
    except SocialError as e:
        _set(job_id, platform, status="failed", error=str(e))
    except Exception as e:  # network trouble and the like
        log.exception("Posting %s to %s failed", job_id, platform)
        _set(job_id, platform, status="failed", error=f"Something went wrong: {str(e)[:160]}")


def post(job_id: str, texts: dict[str, str]) -> None:
    """Queue posts. texts: platform -> the final text (caption plus hashtags)."""
    for platform, text in texts.items():
        if platform not in PLATFORMS:
            continue
        _set(job_id, platform, status="queued", error="", text=text[:2200])
        _pool.submit(_run, job_id, platform, text[:2200])


def wait_idle() -> None:
    _pool.submit(lambda: None).result()


def compose(copy: dict) -> str:
    """Caption + hashtags as one post text."""
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in copy.get("hashtags", []) if t.strip())
    return (copy.get("caption", "").strip() + ("\n\n" + tags if tags else "")).strip()


def history(limit: int = 8) -> str:
    """Her past posts and the numbers she entered, to tune captions and timing."""
    lines = []
    for j in db.list_jobs(200):
        posts = ((j["data"].get("social") or {}).get("posts") or {})
        m = (j["data"].get("feedback") or {}).get("metrics") or {}
        done = [p for p, v in posts.items() if v.get("status") in ("posted", "drafted")]
        if done:
            when = time.strftime("%a %H:%M", time.localtime(max(v.get("at", 0) for v in posts.values())))
            nums = ", ".join(f"{m[k]} {k}" for k in ("views", "likes", "sales") if m.get(k) is not None) or "no numbers yet"
            lines.append(f"- {vault.title(j)}: posted to {', '.join(done)} on {when}; {nums}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)
