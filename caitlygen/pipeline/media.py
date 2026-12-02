"""ffmpeg helpers. Everything here is free and runs on the machine hosting CaitlyGen."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..config import settings

FPS = 30
VCODEC = ["-c:v", "libx264", "-threads", str(settings.ffmpeg_threads), "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", str(FPS)]
ACODEC = ["-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]


class MediaError(RuntimeError):
    pass


def run(args: list[str]) -> None:
    threads = ["-threads", str(settings.ffmpeg_threads), "-filter_threads", str(settings.ffmpeg_threads)]
    nice = ["nice", "-n", "10"] if shutil.which("nice") else []
    proc = subprocess.run([*nice, "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *threads, *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise MediaError(proc.stderr.strip()[-1500:] or "ffmpeg failed")


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        raise MediaError(f"cannot read {path.name}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def duration(path: Path) -> float:
    return float(probe(path)["format"].get("duration", 0) or 0)


def has_audio(path: Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path)["streams"])


def is_video(path: Path) -> bool:
    info = probe(path)
    fmt = info["format"].get("format_name", "")
    if any(x in fmt for x in ("image2", "png_pipe", "jpeg_pipe", "webp_pipe")):
        return False
    return any(s.get("codec_type") == "video" for s in info["streams"]) and duration(path) > 0.5


def extract_audio(src: Path, out: Path, start: float = 0, seconds: float | None = None) -> Path:
    args = ["-ss", str(start), "-i", str(src)]
    if seconds:
        args += ["-t", str(seconds)]
    run([*args, "-vn", "-ac", "1", "-ar", "44100", str(out)])
    return out


def to_wav(src: Path, out: Path) -> Path:
    run(["-i", str(src), "-vn", "-ac", "1", "-ar", "44100", str(out)])
    return out


def concat_audio(parts: list[Path], out: Path) -> Path:
    args: list[str] = []
    for p in parts:
        args += ["-i", str(p)]
    labels = "".join(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono[a{i}];" for i in range(len(parts)))
    joined = "".join(f"[a{i}]" for i in range(len(parts)))
    run([*args, "-filter_complex", f"{labels}{joined}concat=n={len(parts)}:v=0:a=1[out]",
         "-map", "[out]", "-ac", "1", "-ar", "44100", str(out)])
    return out


def silence(seconds: float, out: Path) -> Path:
    run(["-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", f"{seconds:.3f}", str(out)])
    return out


def mock_speech(seconds: float, out: Path) -> Path:
    """A quiet tone with a speech-like rhythm, for testing without paid TTS."""
    run(["-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds:.3f}",
         "-af", "volume='0.15*(0.6+0.4*sin(2*PI*3*t))':eval=frame", "-ac", "1", "-ar", "44100", str(out)])
    return out


def silent_loop(src: Path, seconds: float, out: Path) -> Path:
    """Loop a source video (no audio) until it covers `seconds`. Used before lip-sync."""
    run(["-stream_loop", "-1", "-i", str(src), "-t", f"{seconds + 0.5:.3f}", "-an",
         "-vf", f"scale=-2:'min({settings.height},ih)'", *VCODEC, str(out)])
    return out


def still_to_video(image: Path, audio: Path, out: Path) -> Path:
    """Mock avatar: the still image held for the length of the audio."""
    W, H = settings.width, settings.height
    run(["-loop", "1", "-i", str(image), "-i", str(audio), "-shortest",
         "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}",
         *VCODEC, *ACODEC, str(out)])
    return out


def mux_loop(video: Path, audio: Path, out: Path) -> Path:
    """Mock lip-sync: loop the video under the new audio."""
    run(["-stream_loop", "-1", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a",
         "-shortest", *VCODEC, *ACODEC, str(out)])
    return out


def _cover() -> str:
    W, H = settings.width, settings.height
    return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"


FLASH = "fade=t=in:st=0:d=0.14:color=white"


def avatar_slice(avatar: Path, start: float, seconds: float, audio: Path, out: Path,
                 zoom: float = 1.0, flash: bool = False) -> Path:
    """Cut [start, start+seconds) out of the talking-avatar video, put the segment audio on it.

    zoom > 1 punches in (CapCut-style jump-cut framing); flash adds a quick white flash in.
    """
    punch = f"crop=iw/{zoom:.3f}:ih/{zoom:.3f}:(iw-iw/{zoom:.3f})/2:(ih-ih/{zoom:.3f})/3," if zoom > 1.001 else ""
    vf = f"{punch}{_cover()},fps={FPS},tpad=stop_mode=clone:stop_duration=3" + (f",{FLASH}" if flash else "")
    run(["-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", str(avatar), "-i", str(audio),
         "-map", "0:v", "-map", "1:a", "-vf", vf,
         "-af", "apad", "-t", f"{seconds:.3f}",
         *VCODEC, *ACODEC, str(out)])
    return out


def product_clip(image: Path, seconds: float, audio: Path, out: Path, flash: bool = False) -> Path:
    """Product cutaway: blurred fill background, product centred, slow push-in."""
    W, H = settings.width, settings.height
    frames = max(1, int(seconds * FPS))
    graph = (
        f"[0:v]split[a][b];"
        f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2,eq=brightness=-0.08[bg];"
        f"[b]scale={int(W*0.86)}:{int(H*0.62)}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,scale={W*2}:{H*2},"
        f"zoompan=z='min(1+0.0015*on,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={W}x{H}:fps={FPS},setsar=1" + (f",{FLASH}" if flash else "") + "[v]"
    )
    run(["-loop", "1", "-framerate", str(FPS), "-i", str(image), "-i", str(audio),
         "-filter_complex", graph, "-map", "[v]", "-map", "1:a", "-t", f"{seconds:.3f}",
         *VCODEC, *ACODEC, str(out)])
    return out


def video_cutaway(video: Path, seconds: float, audio: Path, out: Path, flash: bool = False, start: float = 0.0) -> Path:
    """A video cutaway (e.g. a free-library clip): fills the frame, its own sound muted under the voice,
    looped if the line runs longer than the clip."""
    W, H = settings.width, settings.height
    vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1"
          + (f",{FLASH}" if flash else "") + "[v]")
    run(["-stream_loop", "-1", "-ss", f"{start:.2f}", "-i", str(video), "-i", str(audio),
         "-filter_complex", vf, "-map", "[v]", "-map", "1:a", "-t", f"{seconds:.3f}",
         *VCODEC, *ACODEC, str(out)])
    return out


def concat_clips(clips: list[Path], out: Path) -> Path:
    args: list[str] = []
    for c in clips:
        args += ["-i", str(c)]
    streams = "".join(f"[{i}:v][{i}:a]" for i in range(len(clips)))
    run([*args, "-filter_complex", f"{streams}concat=n={len(clips)}:v=1:a=1[v][a]",
         "-map", "[v]", "-map", "[a]", *VCODEC, *ACODEC, str(out)])
    return out


def retime(audio: Path, speed: float, out: Path) -> Path:
    """Speed up speech without changing pitch (pace control)."""
    if abs(speed - 1.0) < 0.01:
        return audio
    run(["-i", str(audio), "-af", f"atempo={speed:.3f}", "-ac", "1", "-ar", "44100", str(out)])
    return out


def finish(video: Path, out: Path, ass_file: Path | None = None, look: str = "", progress_bar: bool = False,
           music: Path | None = None, music_volume: float = 0.18,
           sfx: list[tuple[Path, float]] | None = None) -> Path:
    """Final pass: colour look, captions and titles, progress bar, music ducked under the voice, loudness."""
    total = duration(video)
    vf = []
    if look:
        vf.append(look)
    if ass_file is not None:
        path = str(ass_file).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
        vf.append(f"subtitles='{path}'")
    if progress_bar:
        vf.append(f"drawbox=x=0:y=0:w='iw*t/{total:.3f}':h=6:color=white@0.85:t=fill")
    args = ["-i", str(video)]
    if music is not None:
        args += ["-stream_loop", "-1", "-i", str(music)]
        fade_at = max(0.0, total - 1.5)
        audio = (f"[1:a]aresample=44100,aformat=channel_layouts=stereo,volume={music_volume:.3f},"
                 f"afade=t=out:st={fade_at:.3f}:d=1.5[m];"
                 f"[0:a]asplit[v1][v2];[m][v1]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=350[duck];"
                 f"[v2][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        audio = "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    if sfx:  # effects sit on top of voice and music, never ducked
        base = args.count("-i")  # index of the first effect input
        for path, _ in sfx:
            args += ["-i", str(path)]
        audio = audio.replace("[a]", "[mix]")
        delays = "".join(f"[{base + k}:a]adelay={int(at * 1000)}|{int(at * 1000)},volume=0.8[s{k}];"
                         for k, (_, at) in enumerate(sfx))
        audio += ";" + delays + "[mix]" + "".join(f"[s{k}]" for k in range(len(sfx))) + \
            f"amix=inputs={len(sfx) + 1}:duration=first:normalize=0,alimiter=limit=0.95[a]"
    graph = f"[0:v]{','.join(vf) or 'null'}[v];{audio}"
    run([*args, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
         *VCODEC, *ACODEC, "-movflags", "+faststart", str(out)])
    return out


def burn_captions(video: Path, ass_file: Path, out: Path) -> Path:
    path = str(ass_file).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
    run(["-i", str(video), "-vf", f"subtitles='{path}'", *VCODEC, "-c:a", "copy",
         "-movflags", "+faststart", str(out)])
    return out


def thumbnail(video: Path, out: Path) -> Path:
    run(["-ss", "0.5", "-i", str(video), "-frames:v", "1", "-vf", "scale=360:-2", str(out)])
    return out


def mock_image(prompt: str, out: Path, w: int, h: int) -> Path:
    """Test-mode stand-in for a generated image: a soft gradient, different per prompt."""
    seed = sum(map(ord, prompt)) % 360
    run(["-f", "lavfi", "-i", f"gradients=s={w}x{h}:c0=0x1a1a1a:c1=0xffb38a:x0=0:y0=0:x1={w}:y1={h}:seed={seed}",
         "-vf", f"hue=h={seed}", "-frames:v", "1", "-q:v", "3", str(out)])
    return out


def mock_edit(ref: Path, out: Path, w: int, h: int) -> Path:
    """Test-mode stand-in for an image edit: the reference, reframed with a warm grade."""
    run(["-i", str(ref), "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
         "eq=saturation=1.2:gamma=1.05,colorbalance=rs=.08:bs=-.05,vignette", "-frames:v", "1", "-q:v", "3", str(out)])
    return out


# ------------------------------------------------------------------ holds, transitions
def pad_audio(audio: Path, seconds: float, out: Path) -> Path:
    """Add a pause after a line (lets a shot breathe)."""
    if seconds <= 0:
        return audio
    run(["-i", str(audio), "-af", f"apad=pad_dur={seconds:.2f}", "-ac", "1", "-ar", "44100", str(out)])
    return out


def assemble(clips: list[Path], lengths: list[float], transitions: list[str | None], out: Path,
             dur: float = 0.3) -> Path:
    """Join clips with a transition into each one (None = hard cut). Voice timing never shifts:
    each clip's last frame is held under the transition, and audio is joined end to end."""
    if not any(transitions[1:]):
        return concat_clips(clips, out)
    one_frame = 1 / FPS
    d = [dur if t else one_frame for t in transitions] + [0.0]
    args: list[str] = []
    for c in clips:
        args += ["-i", str(c)]
    parts = [f"[{i}:v]tpad=stop_mode=clone:stop_duration={d[i + 1]:.3f},settb=AVTB,fps={FPS},format=yuv420p[v{i}]"
             for i in range(len(clips))]
    prev, offset = "v0", 0.0
    for i in range(1, len(clips)):
        offset += lengths[i - 1]
        kind = transitions[i] or "fade"
        parts.append(f"[{prev}][v{i}]xfade=transition={kind}:duration={d[i]:.3f}:offset={offset:.3f}[x{i}]")
        prev = f"x{i}"
    audio = "".join(f"[{i}:a]" for i in range(len(clips))) + f"concat=n={len(clips)}:v=0:a=1[a]"
    run([*args, "-filter_complex", ";".join(parts) + ";" + audio, "-map", f"[{prev}]", "-map", "[a]",
         "-t", f"{sum(lengths):.3f}", *VCODEC, *ACODEC, str(out)])
    return out


# ------------------------------------------------------------------ sound effects (synthesised, no licences)
SFX_RECIPES = {
    "whoosh": "anoisesrc=d=0.55:c=pink:a=0.7,highpass=f=350,lowpass=f=6000,afade=t=in:d=0.3,afade=t=out:st=0.3:d=0.25",
    "pop": "sine=f=520:d=0.12,asetrate=44100*1.6,aresample=44100,afade=t=out:st=0.01:d=0.11,volume=0.9",
    "ding": "sine=f=1320:d=1.1,afade=t=out:st=0.02:d=1.05:curve=exp,volume=0.55",
    "click": "anoisesrc=d=0.035:c=white:a=0.9,highpass=f=2500,afade=t=out:d=0.035",
    "boom": "sine=f=52:d=0.8,afade=t=out:st=0.04:d=0.75:curve=exp,volume=2.2,lowpass=f=180",
}


def sfx_file(name: str, cache: Path) -> Path | None:
    if name not in SFX_RECIPES:
        return None
    out = cache / f"sfx_{name}.wav"
    if not out.exists():
        run(["-f", "lavfi", "-i", SFX_RECIPES[name], "-ac", "2", "-ar", "44100", str(out)])
    return out


# ------------------------------------------------------------------ background replacement
def backdrop_image(spec: str, product: Path | None, colour: str | None, out: Path) -> Path:
    """A still backdrop at video size (product photo or flat colour)."""
    W, H = settings.width, settings.height
    if product is not None:
        run(["-i", str(product), "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             "boxblur=6:1,eq=brightness=-0.04", "-frames:v", "1", str(out)])
    else:
        run(["-f", "lavfi", "-i", f"color=c={colour or '0x0b0b0b'}:s={W}x{H}", "-frames:v", "1", str(out)])
    return out


def replace_background(fg: Path, out: Path, key: str, backdrop: Path | None, blur_source: Path | None = None) -> Path:
    """Put the presenter on a new background.
    key: 'green' / 'blue' = chroma key a real screen; 'alpha' = footage already has transparency."""
    W, H = settings.width, settings.height
    cover = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    if key == "alpha":
        cut = f"[0:v]{cover},format=yuva420p[fg]"
    else:
        colour = "0x00d639" if key == "green" else "0x1a5cff"
        cut = (f"[0:v]{cover},chromakey={colour}:0.14:0.08,despill=type={'green' if key == 'green' else 'blue'},"
               f"format=yuva420p[fg]")
    if backdrop is not None and is_video(backdrop):  # a moving background (free-library clip), looped
        bg_in = ["-stream_loop", "-1", "-i", str(backdrop)]
        bg = f"[1:v]{cover},fps={FPS},setsar=1[bg]"
    elif backdrop is not None:
        bg_in = ["-loop", "1", "-i", str(backdrop)]
        bg = f"[1:v]{cover},setsar=1[bg]"
    else:  # 'portrait mode': the original footage, blurred, behind the sharp presenter
        bg_in = ["-i", str(blur_source or fg)]
        bg = f"[1:v]{cover},boxblur=22:2,eq=brightness=-0.06[bg]"
    run(["-i", str(fg), *bg_in, "-filter_complex", f"{cut};{bg};[bg][fg]overlay=0:0:shortest=1,format=yuv420p[v]",
         "-map", "[v]", "-map", "0:a?", *VCODEC, *ACODEC, str(out)])
    return out


def has_alpha(path: Path) -> bool:
    v = next((s for s in probe(path)["streams"] if s.get("codec_type") == "video"), {})
    fmt = v.get("pix_fmt", "")
    return any(x in fmt for x in ("yuva", "rgba", "argb", "bgra", "abgr", "gbrap", "ya8", "ya16"))


def to_alpha_mov(src: Path, out: Path) -> Path:
    """Normalise a cut-out clip to a .mov that keeps its transparency (VP8/VP9 need libvpx to decode alpha)."""
    v = next((s for s in probe(src)["streams"] if s.get("codec_type") == "video"), {})
    dec = {"vp9": ["-c:v", "libvpx-vp9"], "vp8": ["-c:v", "libvpx"]}.get(v.get("codec_name", ""), [])
    run([*dec, "-i", str(src), "-an", "-c:v", "png", "-pix_fmt", "rgba", str(out)])
    return out
