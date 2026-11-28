"""Music library: your uploads and AI-generated, royalty-free tracks, reusable across videos."""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from . import costs, db
from .config import settings
from .pipeline import media
from .providers import fal

KEY = "music_library"
MOODS = {
    "upbeat": "Upbeat modern pop instrumental, bright synths, punchy drums, positive energy, 118 bpm",
    "lofi": "Chill lo-fi hip hop instrumental, warm keys, soft vinyl crackle, relaxed groove, 80 bpm",
    "afrobeats": "Afrobeats instrumental, bouncy log drum-free percussion, warm guitar plucks, feel-good groove, 104 bpm",
    "amapiano": "Amapiano instrumental, deep log drum bass, airy pads, shakers, smooth late-night groove, 112 bpm",
    "acoustic": "Warm acoustic guitar instrumental, light claps, hopeful and homely, 96 bpm",
    "cinematic": "Cinematic build instrumental, soft piano into swelling strings and drums, inspiring, 100 bpm",
    "hiphop": "Clean hip hop beat instrumental, crisp snares, deep 808, confident, 92 bpm",
    "luxury": "Minimal luxury fashion instrumental, sleek deep house groove, elegant, 120 bpm",
}
MOOD_LABELS = {"upbeat": "Upbeat pop", "lofi": "Chill lo-fi", "afrobeats": "Afrobeats", "amapiano": "Amapiano",
               "acoustic": "Acoustic", "cinematic": "Cinematic", "hiphop": "Hip-hop", "luxury": "Luxe house"}


def music_dir() -> Path:
    d = settings.data_dir / "music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def library() -> list[dict]:
    return [t for t in (db.get_kv(KEY) or []) if Path(t["path"]).exists()]


def get(track_id: str) -> dict | None:
    return next((t for t in library() if t["id"] == track_id), None)


def _add(entry: dict) -> dict:
    db.set_kv(KEY, [entry] + [t for t in library() if t["id"] != entry["id"]])
    return entry


def add_file(src: Path, name: str, source: str = "upload", prompt: str = "") -> dict:
    tid = uuid.uuid4().hex[:10]
    out = music_dir() / f"{tid}.m4a"
    media.run(["-i", str(src), "-vn", "-ac", "2", "-ar", "44100", "-c:a", "aac", "-b:a", "192k", str(out)])
    return _add({"id": tid, "name": name[:60] or "Track", "path": str(out), "source": source, "prompt": prompt,
                 "seconds": round(media.duration(out), 1), "created": time.time()})


def generate(mood: str, prompt: str, seconds: int) -> dict:
    seconds = max(10, min(int(seconds or 30), 60))
    text = MOODS.get(mood, "")
    if prompt.strip():
        text = f"{text}. {prompt.strip()}" if text else prompt.strip()
    if not text:
        text = MOODS["upbeat"]
    text += ". Instrumental only, no vocals, loopable, suits a short social video ad."
    costs.check(settings.prices.music_per_track, "Making a music track")
    tid = uuid.uuid4().hex[:10]
    raw = fal.generate_music(text, seconds, music_dir() / f"{tid}_gen.m4a")
    costs.charge(f"music:{tid}", "music", settings.prices.music_per_track)
    name = MOOD_LABELS.get(mood, "Custom") + (f" · {prompt.strip()[:24]}" if prompt.strip() else "")
    entry = add_file(raw, name, "ai", text)
    raw.unlink(missing_ok=True)
    return entry


def delete(track_id: str) -> None:
    for t in library():
        if t["id"] == track_id:
            Path(t["path"]).unlink(missing_ok=True)
    db.set_kv(KEY, [t for t in library() if t["id"] != track_id])
