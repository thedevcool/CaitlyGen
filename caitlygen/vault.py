"""Video gallery storage: every render kept as a version, its scenes kept as separate clips,
ZIP downloads, and deleting versions, scenes, videos and whole projects."""
from __future__ import annotations

import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from . import db
from .pipeline import media
from .pipeline.steps import job_dir

BUSY = ("scripting", "queued", "rendering")


def _safe(name: str, fallback: str = "video") -> str:
    name = re.sub(r"[^\w\- ]+", "", name or "").strip().replace(" ", "-")
    return (name or fallback)[:50]


def title(job: dict) -> str:
    return ((job["data"].get("script") or {}).get("title") or job["brief"] or "Untitled")[:80]


# ------------------------------------------------------------------ recording a render
def record_render(job_id: str, data: dict, final: Path, thumb: Path, clips: list[Path], segments: list[dict],
                  lengths: list[float]) -> dict:
    """Keep this render as a new version and its shots as downloadable scenes (call before saving data)."""
    d = job_dir(job_id)
    vdir, sdir = d / "versions", d / "scenes"
    vdir.mkdir(exist_ok=True)
    n = max([v["n"] for v in data.get("versions", [])] + [0]) + 1
    shutil.copy(final, vdir / f"v{n}.mp4")
    shutil.copy(thumb, vdir / f"v{n}.jpg")
    ed = data.get("edit") or {}
    data.setdefault("versions", []).append({
        "n": n, "at": time.time(), "seconds": round(media.duration(final), 1),
        "label": f"{ed.get('caption_style', 'pop')} captions · {ed.get('look', 'natural')} look",
    })
    # Scenes reflect the latest render: each shot with its voice, before captions, look and music.
    if sdir.exists():
        shutil.rmtree(sdir)
    sdir.mkdir()
    scenes = []
    for i, (clip, seg) in enumerate(zip(clips, segments)):
        dest = sdir / f"scene{i + 1:02d}.mp4"
        shutil.copy(clip, dest)
        media.run(["-ss", "0.3", "-i", str(dest), "-frames:v", "1", "-vf", "scale=240:-2", str(sdir / f"scene{i + 1:02d}.jpg")])
        scenes.append({"i": i + 1, "say": seg["say"], "visual": seg["visual"], "seconds": round(lengths[i], 1),
                       "version": n})
    data["scene_clips"] = scenes
    return data


def versions(job: dict) -> list[dict]:
    """All kept versions, newest first. Videos made before versions existed become v1 on first view."""
    data, d = job["data"], job_dir(job["id"])
    if "versions" not in data and (d / "final.mp4").exists():  # made before versions existed
        (d / "versions").mkdir(exist_ok=True)
        shutil.copy(d / "final.mp4", d / "versions" / "v1.mp4")
        if (d / "thumb.jpg").exists():
            shutil.copy(d / "thumb.jpg", d / "versions" / "v1.jpg")
        data["versions"] = [{"n": 1, "at": job["created"], "seconds": data.get("seconds", 0), "label": "First render"}]
        db.update_job(job["id"], data=data)
    return sorted((v for v in data.get("versions", []) if (d / "versions" / f"v{v['n']}.mp4").exists()),
                  key=lambda v: v["n"], reverse=True)


def scenes(job: dict) -> list[dict]:
    d = job_dir(job["id"]) / "scenes"
    return [s for s in job["data"].get("scene_clips", []) if (d / f"scene{s['i']:02d}.mp4").exists()]


def scene_images(job: dict) -> list[dict]:
    """AI-made scene stills used in this video."""
    labels = job["data"].get("product_labels") or []
    return [{"k": k, "path": p} for k, (p, lab) in enumerate(zip(job["data"].get("products", []), labels))
            if lab.startswith("AI") and Path(p).exists()]


def version_file(job: dict, n: int) -> Path | None:
    p = job_dir(job["id"]) / "versions" / f"v{n}.mp4"
    return p if p.exists() else None


def scene_file(job: dict, i: int, ext: str = "mp4") -> Path | None:
    p = job_dir(job["id"]) / "scenes" / f"scene{i:02d}.{ext}"
    return p if p.exists() else None


def download_name(job: dict, suffix: str) -> str:
    return f"{_safe(title(job))}-{suffix}"


# ------------------------------------------------------------------ deleting
def delete_version(job: dict, n: int) -> None:
    d = job_dir(job["id"])
    for ext in ("mp4", "jpg"):
        (d / "versions" / f"v{n}.{ext}").unlink(missing_ok=True)
    data = job["data"]
    data["versions"] = [v for v in data.get("versions", []) if v["n"] != n]
    left = sorted((v for v in data["versions"] if (d / "versions" / f"v{v['n']}.mp4").exists()),
                  key=lambda v: v["n"], reverse=True)
    if left:  # the newest remaining version becomes the main video
        shutil.copy(d / "versions" / f"v{left[0]['n']}.mp4", d / "final.mp4")
        if (d / "versions" / f"v{left[0]['n']}.jpg").exists():
            shutil.copy(d / "versions" / f"v{left[0]['n']}.jpg", d / "thumb.jpg")
        data["seconds"] = left[0]["seconds"]
        db.update_job(job["id"], data=data)
    else:  # nothing rendered any more: back to the script
        (d / "final.mp4").unlink(missing_ok=True)
        data.pop("output", None)
        db.update_job(job["id"], data=data, status="review" if data.get("script") else job["status"])


def delete_scene(job: dict, i: int) -> None:
    for ext in ("mp4", "jpg"):
        (job_dir(job["id"]) / "scenes" / f"scene{i:02d}.{ext}").unlink(missing_ok=True)
    job["data"]["scene_clips"] = [s for s in job["data"].get("scene_clips", []) if s["i"] != i]
    db.update_job(job["id"], data=job["data"])


def delete_video(job: dict) -> None:
    if job["status"] in BUSY:
        raise RuntimeError("This video is being worked on. Delete it once it has finished.")
    shutil.rmtree(job_dir(job["id"]), ignore_errors=True)
    db.delete_job_row(job["id"])  # what it cost stays in the spending history


def delete_project(pid: str, with_videos: bool) -> None:
    for job in db.jobs_in_project(pid):
        if with_videos and job["status"] not in BUSY:
            delete_video(job)
        else:
            db.update_job(job["id"], project_id="")
    db.delete_project_row(pid)


# ------------------------------------------------------------------ zips
def _zip(files: list[tuple[Path, str]]) -> Path:
    tmp = Path(tempfile.mkstemp(prefix="caitlygen-", suffix=".zip")[1])
    seen: set[str] = set()
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:  # video is already compressed
        for path, name in files:
            base, k = name, 2
            while name in seen:
                stem, _, ext = base.rpartition(".")
                name, k = f"{stem}-{k}.{ext}", k + 1
            seen.add(name)
            z.write(path, name)
    return tmp


def zip_video(job: dict) -> Path:
    """Latest video, every scene clip, and the AI scene stills."""
    files = []
    if (job_dir(job["id"]) / "final.mp4").exists():
        files.append((job_dir(job["id"]) / "final.mp4", f"{_safe(title(job))}.mp4"))
    for s in scenes(job):
        kind = "you" if s["visual"] == "avatar" else "product"
        files.append((scene_file(job, s["i"]), f"scenes/scene{s['i']:02d}-{kind}.mp4"))
    for img in scene_images(job):
        files.append((Path(img["path"]), f"scenes/ai-scene-{img['k'] + 1}.jpg"))
    return _zip(files)


def zip_project(pid: str) -> Path:
    """The latest version of every finished video in the project."""
    files = [(job_dir(j["id"]) / "final.mp4", f"{_safe(title(j))}.mp4") for j in db.jobs_in_project(pid)
             if (job_dir(j["id"]) / "final.mp4").exists()]
    return _zip(files)
