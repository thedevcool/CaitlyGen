"""Hosted open-source models on fal.ai (pay per use, no GPU needed).

Each function has a mock twin used when CG_MOCK=1, so the whole pipeline can be
tested for free. If fal changes a model's input fields, the arguments are in
one place per model below.
"""
from __future__ import annotations

import logging
import math
import re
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
PHOTO_AUDIO_TAIL = 0.6  # seconds of silence after each chunk, so the audio always outlasts the frames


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
        # The model wants a little more audio than the frames it makes: send a short silent tail
        # (the edit trims the clip back to the spoken length, so it never shows).
        pad = max(PHOTO_AUDIO_TAIL, frames / INFINITALK_FPS - secs + PHOTO_AUDIO_TAIL)
        sent = media.pad_audio(chunk_audio, pad, out.with_name(f"talk_chunk{i}_padded.wav"))
        for attempt in range(2):
            try:
                result = _call(settings.models.photo_avatar, {
                    "image_url": image_url,
                    "audio_url": _upload(sent),
                    "prompt": prompt,
                    "num_frames": frames,
                    "resolution": "480p",
                })
                break
            except Exception as e:
                need = re.search(r"at least ([\d.]+)\s*s", str(e))
                if attempt or not need:
                    raise
                # it told us how long the audio must be: pad to that (plus a margin) and try once more
                pad = float(need.group(1)) - secs + 0.5
                log.warning("Photo avatar wanted %.2fs of audio; padding to it and retrying", float(need.group(1)))
                sent = media.pad_audio(chunk_audio, pad, out.with_name(f"talk_chunk{i}_padded2.wav"))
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


# ---------------------------------------------------------------- images
ASPECTS = {"9:16": ("portrait_16_9", 720, 1280), "1:1": ("square_hd", 1024, 1024), "4:5": ("portrait_4_3", 864, 1080)}


def _call_flexible(model: str, required: dict[str, Any], optional: dict[str, Any]) -> dict[str, Any]:
    """Send optional fields too; if the model rejects them, retry with the required ones only."""
    try:
        return _call(model, {**required, **optional})
    except Exception as e:  # fal raises an HTTP 422 for unknown/invalid fields
        if optional and "422" in str(e):
            log.warning("%s rejected optional fields %s; retrying without them", model, list(optional))
            return _call(model, required)
        raise


def _save_image(result: dict[str, Any], out: Path) -> Path:
    url = _find_url(result, ("images", "image"))
    if not url:
        raise RuntimeError(f"Image model returned no image: {str(result)[:300]}")
    raw = _download(url, out.with_suffix(".src"))
    media.run(["-i", str(raw), "-frames:v", "1", "-q:v", "2", str(out)])  # normalise to JPEG
    raw.unlink(missing_ok=True)
    return out


def generate_image(prompt: str, out: Path, aspect: str = "9:16", quality: str = "best") -> Path:
    """Text to image. 'fast' = FLUX schnell (~$0.003), 'best' = Nano Banana (~$0.04)."""
    preset, w, h = ASPECTS.get(aspect, ASPECTS["9:16"])
    if settings.mock:
        return media.mock_image(prompt, out, w, h)
    if quality == "fast":
        result = _call_flexible(settings.models.image_fast, {"prompt": prompt},
                                {"image_size": preset, "num_images": 1, "enable_safety_checker": True})
    else:
        result = _call_flexible(settings.models.image_best, {"prompt": prompt},
                                {"aspect_ratio": aspect, "num_images": 1, "output_format": "jpeg"})
    return _save_image(result, out)


def edit_image(prompt: str, refs: list[Path], out: Path, aspect: str = "9:16") -> Path:
    """Image(s) + instruction -> new image that keeps the product's look (Nano Banana edit, ~$0.04)."""
    _, w, h = ASPECTS.get(aspect, ASPECTS["9:16"])
    if settings.mock:
        return media.mock_edit(refs[0], out, w, h)
    urls = [_upload(r) for r in refs[:4]]
    result = _call_flexible(settings.models.image_edit, {"prompt": prompt, "image_urls": urls},
                            {"aspect_ratio": aspect, "num_images": 1, "output_format": "jpeg"})
    return _save_image(result, out)


# ---------------------------------------------------------------- music and cut-outs
def generate_music(prompt: str, seconds: int, out: Path) -> Path:
    """Royalty-free instrumental from a mood prompt (CassetteAI on fal by default, ~$0.02/min)."""
    if settings.mock:
        media.run(["-f", "lavfi", "-i", f"sine=f=220:d={seconds}", "-f", "lavfi", "-i", f"sine=f=330:d={seconds}",
                   "-filter_complex", "amix=inputs=2,volume=0.4,tremolo=f=2:d=0.6", "-ac", "2", str(out)])
        return out
    result = _call_flexible(settings.models.music, {"prompt": prompt}, {"duration": int(seconds)})
    url = _find_url(result, ("audio_file", "audio", "audio_url"))
    if not url:
        raise RuntimeError(f"Music model returned no audio: {str(result)[:300]}")
    raw = _download(url, out.with_suffix(".src"))
    media.run(["-i", str(raw), "-vn", "-ac", "2", "-ar", "44100", "-b:a", "192k", str(out)])
    raw.unlink(missing_ok=True)
    return out


def cutout_video(video: Path, out: Path) -> str:
    """Remove the background from ordinary footage. Returns how to key the result: 'alpha' or 'green'."""
    if settings.mock:
        media.run(["-i", str(video), "-an", "-c:v", "png", "-pix_fmt", "rgb24", str(out)])
        return "green"
    result = _call(settings.models.cutout, {"video_url": _upload(video)})
    url = _find_url(result, ("video",))
    if not url:
        raise RuntimeError(f"Background removal returned no video: {str(result)[:300]}")
    raw = _download(url, out.with_suffix(".src"))
    media.to_alpha_mov(raw, out)
    raw.unlink(missing_ok=True)
    return "alpha" if media.has_alpha(out) else "green"
