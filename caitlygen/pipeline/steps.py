"""The two phases of a job: prepare (brief -> editable script) and render (script -> video)."""
from __future__ import annotations

import logging
from pathlib import Path

from .. import costs, db, learning, notify
from ..config import settings
from ..providers import fal, llm, research
from . import captions, images, media

log = logging.getLogger("caitlygen.steps")


def job_dir(job_id: str) -> Path:
    d = settings.data_dir / "jobs" / job_id
    d.mkdir(parents=True, exist_ok=True)
    return d


# ------------------------------------------------------------------ phase 1
def prepare(job: dict) -> None:
    jid, data, d = job["id"], job["data"], job_dir(job["id"])
    avatar = Path(data["avatar"])
    brief = job["brief"].strip()

    if data.get("narration"):
        costs.check(settings.prices.transcribe_per_call, "Transcribing your voice note")
        spoken = fal.transcribe(Path(data["narration"]))
        costs.charge(jid, "transcribe", settings.prices.transcribe_per_call)
        if spoken:
            brief = f"{brief}\n\nVoice note from the creator: {spoken}".strip()
    if not brief:
        brief = "Make an engaging ad for the product in the photos."

    if job["mode"] == "video":
        presenter = d / "presenter.jpg"
        media.run(["-ss", "0.5", "-i", str(avatar), "-frames:v", "1", str(presenter)])
        # Your own voice from the uploaded clip becomes the cloned voice, unless a sample was uploaded.
        if not data.get("voice_ref") and media.has_audio(avatar):
            start = 0.5 if media.duration(avatar) > 12 else 0
            data["voice_ref"] = str(media.extract_audio(avatar, d / "voice_ref.wav", start, 20))
    else:
        presenter = avatar
    data["poster"] = str(presenter)

    products = [Path(p) for p in data["products"]]
    labels = data.setdefault("product_labels", ["real photo"] * len(products))

    # Research the product online (optional; never blocks the script).
    notes = ""
    if data.get("research"):
        db.update_job(jid, stage="research")
        costs.check(settings.prices.research_per_call, "Researching the product")
        try:
            found = research.research_product(brief, products)
            notes = found.notes
            data["research_notes"], data["research_sources"] = found.notes, found.sources
        except Exception as e:  # e.g. web search not enabled for the API key
            log.warning("Research skipped: %s", e)
            data["research_error"] = str(e)[:300]
        costs.charge(jid, "research", settings.prices.research_per_call)

    # AI scene shots of the product, for lifestyle cutaways.
    if data.get("scenes") and products and not data.get("scenes_done"):
        db.update_job(jid, stage="scenes")
        n = min(2, int(data.get("scenes") or 0) or 2)
        costs.check(n * settings.prices.image_edit, "Making scene shots")
        for k, prompt in enumerate(images.scene_prompts(brief)[:n]):
            out = d / "in" / f"scene{k}.jpg"
            try:
                fal.edit_image(prompt, products[:2], out)
            except Exception as e:
                log.warning("Scene %d failed: %s", k, e)
                continue
            costs.charge(jid, "scene", settings.prices.image_edit)
            data["products"].append(str(out))
            labels.append("AI scene shot")
        data["scenes_done"] = True
        products = [Path(p) for p in data["products"]]

    db.update_job(jid, stage="script")
    playbook, n_lessons = learning.prompt_block(exclude_job=jid)
    costs.check(settings.prices.llm_per_call, "Writing the script")
    script = llm.write_script(brief, products, presenter, data["target_seconds"], notes, labels, playbook)
    costs.charge(jid, "script", settings.prices.llm_per_call)

    data["script"] = script.model_dump()
    data["draft_script"] = script.model_dump()  # kept so CaitlyGen can learn from your edits
    data["lessons_used"] = n_lessons
    data["brief_used"] = brief
    est = costs.estimate_render(data["script"], job["mode"])
    if data.get("auto_approve"):
        db.update_job(jid, status="queued", data=data, estimate_usd=est["total"], stage="")
        return
    db.update_job(jid, status="review", data=data, estimate_usd=est["total"], stage="")
    if settings.email_on_script_ready:
        notify.send("CaitlyGen: your script is ready to review",
                    f"\"{script.title}\" is ready. Edit or approve it here:\n{notify.job_link(jid)}\n\n"
                    f"Estimated render cost: ${est['total']:.2f}")


# ------------------------------------------------------------------ phase 2
def render(job: dict) -> None:
    jid, data, d = job["id"], job["data"], job_dir(job["id"])
    script = data["script"]
    segments = [s for s in script["segments"] if s["say"].strip()]
    if not segments:
        raise ValueError("The script has no spoken lines.")
    est = costs.estimate_render(script, job["mode"])
    costs.check(est["total"], "Rendering this video")
    voice_ref = Path(data["voice_ref"]) if data.get("voice_ref") else None
    products = [Path(p) for p in data["products"]]

    # 1. Voice, one file per segment so we know exact timings.
    db.update_job(jid, stage="voice")
    seg_audio: list[Path] = []
    for i, seg in enumerate(segments):
        seg_audio.append(fal.tts(seg["say"], d / f"seg{i}.wav", voice_ref))
    costs.charge(jid, "voice", costs.tts_cost(sum(len(s["say"]) for s in segments)))
    lengths = [media.duration(a) for a in seg_audio]
    total = sum(lengths)
    if total > settings.max_video_seconds + 5:
        raise ValueError(f"The voice-over runs {total:.0f}s; the limit is {settings.max_video_seconds}s. Shorten the script.")

    # 2. One talking-avatar render covering only the parts where the presenter is on screen.
    db.update_job(jid, stage="avatar")
    talk_idx = [i for i, s in enumerate(segments) if s["visual"] == "avatar"]
    avatar_video: Path | None = None
    if talk_idx:
        talk_audio = media.concat_audio([seg_audio[i] for i in talk_idx], d / "talk.wav")
        talk_seconds = media.duration(talk_audio)
        source = Path(data["avatar"])
        if job["mode"] == "video":
            avatar_video = fal.lipsync_video(source, talk_audio, d / "avatar.mp4")
        else:
            avatar_video = fal.photo_avatar(source, talk_audio, d / "avatar.mp4", script.get("avatar_prompt", ""))
        costs.charge(jid, "avatar", costs.lipsync_cost(talk_seconds, job["mode"]))

    # 3. Edit: avatar slices and product cutaways in script order.
    db.update_job(jid, stage="edit")
    clips: list[Path] = []
    offset = 0.0
    for i, seg in enumerate(segments):
        out = d / f"clip{i}.mp4"
        if seg["visual"] == "avatar" and avatar_video is not None:
            clips.append(media.avatar_slice(avatar_video, offset, lengths[i], seg_audio[i], out))
            offset += media.duration(seg_audio[i])
        else:
            img = products[seg.get("product_index", 0)] if products else Path(data["avatar"])
            clips.append(media.product_clip(img, lengths[i], seg_audio[i], out))
    rough = media.concat_clips(clips, d / "rough.mp4")

    # 4. Captions.
    final = d / "final.mp4"
    if data.get("captions", True):
        ass = captions.build_ass([(s["say"], lengths[i]) for i, s in enumerate(segments)], d / "captions.ass")
        media.burn_captions(rough, ass, final)
    else:
        rough.rename(final)
    media.thumbnail(final, d / "thumb.jpg")

    data["output"] = str(final)
    data["seconds"] = round(media.duration(final), 1)
    db.update_job(jid, status="done", data=data, stage="")
    spent = (db.get_job(jid) or {}).get("spent_usd", 0)
    notify.send(f"CaitlyGen: video ready · ${spent:.2f} spent · ${costs.balance():.2f} left",
                f"\"{script.get('title', 'Your video')}\" is done ({data['seconds']}s).\n"
                f"Watch and download: {notify.job_link(jid)}\n\n"
                f"This video cost ${spent:.2f}. Credit left: ${costs.balance():.2f} of ${costs.credit():.2f}.")
