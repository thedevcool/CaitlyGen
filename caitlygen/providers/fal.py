"""Hosted open-source models on fal.ai (pay per use, no GPU needed).

Each function has a mock twin used when CG_MOCK=1, so the whole pipeline can be
tested for free. If fal changes a model's input fields, the arguments are in
one place per model below.
"""
from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Any

import httpx

from ..config import settings
from ..pipeline import media

log = logging.getLogger("caitlygen.fal")

INFINITALK_FPS = 25
INFINITALK_MAX_FRAMES = 721  # ~28.8s per request; longer talk is split into chunks
INFINITALK_CHUNK_SECONDS = 28.0


def _client():
    import fal_client  # imported lazily so mock mode needs no key

    return fal_client


def _upload(path: Path) -> str:
    return _client().upload_file(path)


def _call(model: str, arguments: dict[str, Any]) -> dict[str, Any]:
    log.info("fal call %s", model)
    return _client().subscribe(model, arguments=arguments, with_logs=False, client_timeout=1800)


def _find_url(obj: Any, prefer: tuple[str, ...]) -> str | None:
    if isinstance(obj, dict):
        for key in prefer:
            v = obj.get(key)
            if isinstance(v, dict) and isinstance(v.get("url"), str):
                return v["url"]
            if isinstance(v, str) and v.startswith("http"):
                return v
        for v in obj.values():
            found = _find_url(v, prefer)
            if found:
                return found
        if isinstance(obj.get("url"), str):
            return obj["url"]
    elif isinstance(obj, list):
        for v in obj:
            found = _find_url(v, prefer)
            if found:
                return found
    return None


def _download(url: str, out: Path) -> Path:
    with httpx.stream("GET", url, timeout=300, follow_redirects=True) as r:
        r.raise_for_status()
        with out.open("wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    return out


# ---------------------------------------------------------------- speech to text
def transcribe(audio: Path) -> str:
    if settings.mock:
        return ""
    result = _call(settings.models.transcribe, {"audio_url": _upload(audio), "task": "transcribe"})
    return (result.get("text") or "").strip()


# ---------------------------------------------------------------- text to speech
def tts(text: str, out: Path, voice_ref: Path | None = None) -> Path:
    if settings.mock:
        from ..costs import speech_seconds

        return media.mock_speech(speech_seconds(text), out)
    args: dict[str, Any] = {"text": text}
    if voice_ref is not None:
        args["audio_url"] = _upload(voice_ref)  # clone this voice
    if voice := os.getenv("CG_TTS_VOICE"):
        args["voice"] = voice
    result = _call(settings.models.tts, args)
    url = _find_url(result, ("audio", "audio_url", "audio_file"))
    if not url:
        raise RuntimeError(f"TTS returned no audio: {str(result)[:300]}")
    raw = _download(url, out.with_suffix(".src"))
    return media.to_wav(raw, out)


# ---------------------------------------------------------------- talking avatar
def lipsync_video(video: Path, audio: Path, out: Path) -> Path:
    """Digital twin: re-sync the lips of your own footage to new audio (LatentSync)."""
    seconds = media.duration(audio)
    looped = media.silent_loop(video, seconds, out.with_name("twin_src.mp4"))
    if settings.mock:
        return media.mux_loop(looped, audio, out)
    result = _call(settings.models.lipsync_video,
                   {"video_url": _upload(looped), "audio_url": _upload(audio)})
    url = _find_url(result, ("video",))
    if not url:
        raise RuntimeError(f"Lip-sync returned no video: {str(result)[:300]}")
    return _download(url, out)


def photo_avatar(image: Path, audio: Path, out: Path, prompt: str) -> Path:
    """Photo avatar: animate one picture from audio (InfiniTalk), chunked for long audio."""
    if settings.mock:
        return media.still_to_video(image, audio, out)
    total = media.duration(audio)
    n_chunks = max(1, math.ceil(total / INFINITALK_CHUNK_SECONDS))
    image_url = _upload(image)
    parts: list[Path] = []
    for i in range(n_chunks):
        start = i * INFINITALK_CHUNK_SECONDS
        secs = min(INFINITALK_CHUNK_SECONDS, total - start)
        chunk_audio = media.extract_audio(audio, out.with_name(f"talk_chunk{i}.wav"), start, secs)
        frames = min(INFINITALK_MAX_FRAMES, max(41, math.ceil(secs * INFINITALK_FPS) + 4))
        result = _call(settings.models.photo_avatar, {
            "image_url": image_url,
            "audio_url": _upload(chunk_audio),
            "prompt": prompt,
            "num_frames": frames,
            "resolution": "480p",
        })
        url = _find_url(result, ("video",))
        if not url:
            raise RuntimeError(f"Photo avatar returned no video: {str(result)[:300]}")
        parts.append(_download(url, out.with_name(f"talk_chunk{i}.mp4")))
    if len(parts) == 1:
        return parts[0].rename(out)
    # Re-attach the exact audio chunks so the joins stay in sync.
    fixed = [media.avatar_slice(p, 0, min(INFINITALK_CHUNK_SECONDS, total - i * INFINITALK_CHUNK_SECONDS),
                                out.with_name(f"talk_chunk{i}.wav"), out.with_name(f"talk_fix{i}.mp4"))
             for i, p in enumerate(parts)]
    return media.concat_clips(fixed, out)
