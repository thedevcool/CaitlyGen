"""Edit settings (the CapCut-style controls) and the render cache.

The cache is what makes re-editing free: voice lines and the lip-synced avatar are
stored under a hash of what produced them. Change captions, look, music or titles and
the next render reuses them, so only ffmpeg runs. Change a line, and only that line's
voice (and the avatar, if it is on camera) is made again.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .. import costs

CAPTION_STYLES = {"pop": "Bold pop", "karaoke": "Karaoke", "clean": "Clean", "boxed": "Boxed", "none": "Off"}
POSITIONS = {"lower": "Lower", "middle": "Middle"}
LOOKS = {
    "natural": ("Natural", ""),
    "warm": ("Warm", "colorbalance=rs=.06:gs=.01:bs=-.06:rm=.05:bm=-.04,eq=saturation=1.08"),
    "crisp": ("Crisp", "eq=contrast=1.08:saturation=1.15,unsharp=5:5:0.6"),
    "moody": ("Moody", "eq=contrast=1.12:brightness=-0.03:saturation=0.85,vignette=PI/5"),
    "mono": ("Mono", "hue=s=0,eq=contrast=1.1"),
}
PACES = {"normal": ("Normal", 1.0), "brisk": ("Brisk", 1.1), "fast": ("Fast", 1.2)}

DEFAULTS = {
    "caption_style": "pop",
    "caption_position": "lower",
    "punch_ins": True,      # alternate tight/wide framing on talking lines (jump-cut feel)
    "flash_cuts": False,    # quick white flash into each new shot
    "progress_bar": True,   # thin bar along the top that fills as the video plays
    "look": "natural",
    "pace": "normal",
    "hook_title": "",       # big text over the first seconds
    "cta_text": "",         # end card text over the last seconds
    "music_volume": 0.18,   # only used when a music track is uploaded
}


def normalize(edit: dict | None, script: dict | None = None, n_products: int = 99) -> dict:
    """Fill defaults and clamp every value to something the renderer understands."""
    e = {**DEFAULTS, **EDIT_EXTRA_DEFAULTS, **(edit or {})}
    if script is not None and edit is None:  # first time: take the writer's title and CTA
        e["hook_title"] = script.get("hook_title", "") or ""
        e["cta_text"] = script.get("cta_text", "") or ""
    e["caption_style"] = e["caption_style"] if e["caption_style"] in CAPTION_STYLES else "pop"
    e["caption_position"] = e["caption_position"] if e["caption_position"] in POSITIONS else "lower"
    e["look"] = e["look"] if e["look"] in LOOKS else "natural"
    e["pace"] = e["pace"] if e["pace"] in PACES else "normal"
    for k in ("punch_ins", "flash_cuts", "progress_bar"):
        e[k] = bool(e[k])
    e["hook_title"] = str(e["hook_title"] or "").strip()[:60]
    e["cta_text"] = str(e["cta_text"] or "").strip()[:60]
    try:
        e["music_volume"] = min(1.0, max(0.0, float(e["music_volume"])))
    except (TypeError, ValueError):
        e["music_volume"] = DEFAULTS["music_volume"]
    e = normalize_background(e, n_products)
    return {k: e[k] for k in (*DEFAULTS, *EDIT_EXTRA_DEFAULTS)}


# ------------------------------------------------------------------ cache keys
def _h(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()[:16]


def voice_key(say: str, pace: str, voice_ref: str | None) -> str:
    return _h("voice", say.strip(), pace, voice_ref or "stock")


def avatar_key(talk_voice_keys: list[str], mode: str, source: str) -> str:
    return _h("avatar", mode, source, *talk_voice_keys)


def line_key(voice: str, hold: float) -> str:
    return voice if not hold else _h("line", voice, f"{hold:.1f}")


def cutout_key(akey: str, background: str) -> str:
    return _h("cutout", akey, background)


def cache_dir(job_dir: Path) -> Path:
    d = job_dir / "cache"
    d.mkdir(exist_ok=True)
    return d


def estimate(job: dict, script: dict, edit: dict, job_dir: Path) -> dict[str, float]:
    """What a render would cost now, counting only what isn't already cached."""
    cd = cache_dir(job_dir)
    segs = [s for s in script.get("segments", []) if s.get("say", "").strip()]
    pace = edit.get("pace", "normal")
    speed = PACES.get(pace, PACES["normal"])[1]
    ref = job["data"].get("voice_ref")
    segs = [normalize_segment(s) for s in segs]
    keys = [voice_key(s["say"], pace, ref) for s in segs]
    new_chars = sum(len(s["say"]) for s, k in zip(segs, keys) if not (cd / f"voice_{k}.wav").exists())
    talk = [line_key(k, s["hold"]) for s, k in zip(segs, keys) if s["visual"] == "avatar"]
    talk_secs = sum(costs.speech_seconds(s["say"]) / speed + s["hold"] for s in segs if s["visual"] == "avatar")
    avatar = cutout = 0.0
    if talk:
        akey = avatar_key(talk, job["mode"], job["data"]["avatar"])
        if not (cd / f"avatar_{akey}.mp4").exists():
            avatar = costs.lipsync_cost(talk_secs, job["mode"])
        if edit.get("background") == "ai" and not (cd / f"cutout_{cutout_key(akey, 'ai')}.mov").exists():
            cutout = talk_secs * costs.settings.prices.cutout_per_sec
    parts = {"voice": costs.tts_cost(new_chars), "avatar": avatar, "cutout": cutout, "edit": 0.0}
    parts["total"] = round(sum(parts.values()), 3)
    parts["seconds"] = round(sum(costs.speech_seconds(s["say"]) / speed + s["hold"] for s in segs), 1)
    return parts


# ------------------------------------------------------------------ per-line effects
TRANSITIONS = {  # into this line: our name -> (label, ffmpeg xfade transition)
    "cut": ("Cut", None), "fade": ("Fade", "fade"), "slide": ("Slide", "slideleft"), "slideup": ("Slide up", "slideup"),
    "zoom": ("Zoom", "zoomin"), "whip": ("Whip", "hblur"), "wipe": ("Wipe", "wipeleft"),
    "dissolve": ("Dissolve", "dissolve"), "circle": ("Circle", "circleopen"),
}
HOLDS = {0.0: "No hold", 0.5: "Hold +0.5s", 1.0: "Hold +1s"}
STICKERS = {"none": "No sticker", "arrow": "Arrow", "circle": "Circle", "star": "Star", "heart": "Heart",
            "check": "Tick", "sparkle": "Sparkle", "badge": "Text badge"}
STICKER_POS = {"tr": "Top right", "tl": "Top left", "center": "Centre", "br": "Bottom right", "bl": "Bottom left"}
SFX = {"none": "No sound", "whoosh": "Whoosh", "pop": "Pop", "ding": "Ding", "click": "Click", "boom": "Boom"}

SEGMENT_DEFAULTS = {"transition": "cut", "hold": 0.0, "sticker": "none", "sticker_text": "", "sticker_pos": "tr",
                    "sfx": "none"}


def normalize_segment(seg: dict) -> dict:
    s = {**SEGMENT_DEFAULTS, **seg}
    s["transition"] = s["transition"] if s["transition"] in TRANSITIONS else "cut"
    try:
        s["hold"] = min(HOLDS, key=lambda h: abs(h - float(s["hold"] or 0)))
    except (TypeError, ValueError):
        s["hold"] = 0.0
    s["sticker"] = s["sticker"] if s["sticker"] in STICKERS else "none"
    s["sticker_text"] = str(s["sticker_text"] or "").strip()[:24]
    s["sticker_pos"] = s["sticker_pos"] if s["sticker_pos"] in STICKER_POS else "tr"
    s["sfx"] = s["sfx"] if s["sfx"] in SFX else "none"
    return s


# ------------------------------------------------------------------ background (green screen)
BACKGROUNDS = {"original": "Original", "green": "Green screen", "blue": "Blue screen", "ai": "AI cut-out"}
COLOURS = {"black": "0x0b0b0b", "white": "0xf4f3f1", "cream": "0xefe4d2", "blush": "0xf2c9bd", "sky": "0xbcd4e6",
           "sage": "0xc5d1bd"}
EDIT_EXTRA_DEFAULTS = {"background": "original", "backdrop": "blur"}


def normalize_background(e: dict, n_products: int) -> dict:
    bg = e.get("background", "original")
    e["background"] = bg if bg in BACKGROUNDS else "original"
    drop = str(e.get("backdrop") or "blur")
    ok = drop == "blur" or drop in (f"color:{c}" for c in COLOURS) or (
        drop.startswith("product:") and drop[8:].isdigit() and int(drop[8:]) < n_products)
    e["backdrop"] = drop if ok else "blur"
    return e
