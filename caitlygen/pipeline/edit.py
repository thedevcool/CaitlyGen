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


def normalize(edit: dict | None, script: dict | None = None) -> dict:
    """Fill defaults and clamp every value to something the renderer understands."""
    e = {**DEFAULTS, **(edit or {})}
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
    return {k: e[k] for k in DEFAULTS}


# ------------------------------------------------------------------ cache keys
def _h(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()[:16]


def voice_key(say: str, pace: str, voice_ref: str | None) -> str:
    return _h("voice", say.strip(), pace, voice_ref or "stock")


def avatar_key(talk_voice_keys: list[str], mode: str, source: str) -> str:
    return _h("avatar", mode, source, *talk_voice_keys)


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
    keys = [voice_key(s["say"], pace, ref) for s in segs]
    new_chars = sum(len(s["say"]) for s, k in zip(segs, keys) if not (cd / f"voice_{k}.wav").exists())
    talk = [k for s, k in zip(segs, keys) if s["visual"] == "avatar"]
    avatar = 0.0
    if talk:
        akey = avatar_key(talk, job["mode"], job["data"]["avatar"])
        if not (cd / f"avatar_{akey}.mp4").exists():
            secs = sum(costs.speech_seconds(s["say"]) for s in segs if s["visual"] == "avatar") / speed
            avatar = costs.lipsync_cost(secs, job["mode"])
    parts = {"voice": costs.tts_cost(new_chars), "avatar": avatar, "edit": 0.0}
    parts["total"] = round(sum(parts.values()), 3)
    parts["seconds"] = round(sum(costs.speech_seconds(s["say"]) for s in segs) / speed, 1)
    return parts
