"""The two phases of a job: prepare (brief -> editable script) and render (script -> video)."""
from __future__ import annotations

import logging
from pathlib import Path

from .. import apprentice, costs, db, learning, notify
from ..config import settings
from ..providers import fal, llm, research
from . import captions, edit, images, media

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
        try:
            own = [p for p, lab in zip(products, labels) if "for a cutaway" not in lab] or products
            found, data["research_by"] = apprentice.research(jid, brief, own)
            notes = found.notes
            data["research_notes"], data["research_sources"] = found.notes, found.sources
        except costs.BudgetExceeded:
            raise
        except Exception as e:  # e.g. web search not enabled for the API key
            log.warning("Research skipped: %s", e)
            data["research_error"] = str(e)[:300]

    # AI scene shots of the product, for lifestyle cutaways.
    if data.get("scenes") and products and not data.get("scenes_done"):
        db.update_job(jid, stage="scenes")
        n = min(2, int(data.get("scenes") or 0) or 2)
        costs.check(n * settings.prices.image_edit, "Making scene shots")
        for k, prompt in enumerate(images.scene_prompts(brief)[:n]):
            out = d / "in" / f"scene{k}.jpg"
            try:
                own = [p for p, lab in zip(products, labels) if "for a cutaway" not in lab and not media.is_video(p)]
                if not own:
                    break
                fal.edit_image(prompt, own[:2], out)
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
    script, data["draft_by"] = apprentice.write_script(jid, brief, products, presenter, data["target_seconds"],
                                                       notes, labels, playbook)
    data["first_draft"] = script.model_dump()  # how much you edit it teaches the apprentice
    data.pop("draft_scored", None)

    data["script"] = script.model_dump()
    data["draft_script"] = script.model_dump()  # kept so CaitlyGen can learn from your edits
    if "edit" not in data:
        data["edit"] = edit.normalize(None, data["script"])
        if not data.get("captions", True):
            data["edit"]["caption_style"] = "none"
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
def _swap_background(jid: str, job: dict, ed: dict, akey: str, avatar_video: Path, products: list[Path],
                     cd: Path) -> Path:
    """Green/blue screen keying (free) or AI cut-out (paid once, then cached), onto the chosen backdrop."""
    drop = ed["backdrop"]
    picked = products[int(drop[8:])] if drop.startswith("product:") and int(drop[8:]) < len(products) else None
    out = cd / f"bg_{edit._h(akey, ed['background'], drop, str(picked or ''))}.mp4"
    if out.exists():
        return out
    backdrop = None
    if drop.startswith("product:") and media.is_video(products[int(drop[8:])]):
        backdrop = products[int(drop[8:])]  # a video background plays behind her
    elif drop.startswith("product:"):
        backdrop = media.backdrop_image(drop, products[int(drop[8:])], None, cd / f"drop_{edit._h(drop)}.png")
    elif drop.startswith("color:"):
        backdrop = media.backdrop_image(drop, None, edit.COLOURS[drop[6:]], cd / f"drop_{edit._h(drop)}.png")
    if ed["background"] in ("green", "blue"):
        return media.replace_background(avatar_video, out, ed["background"], backdrop)
    # AI cut-out of ordinary footage
    cut = cd / f"cutout_{edit.cutout_key(akey, 'ai')}.mov"
    if not cut.exists():
        seconds = media.duration(avatar_video)
        costs.check(seconds * settings.prices.cutout_per_sec, "Cutting out the background")
        key = fal.cutout_video(avatar_video, cut)
        costs.charge(jid, "cutout", seconds * settings.prices.cutout_per_sec)
    else:
        key = "alpha" if media.has_alpha(cut) else "green"
    return media.replace_background(cut, out, key, backdrop, blur_source=avatar_video)


def render(job: dict) -> None:
    jid, data, d = job["id"], job["data"], job_dir(job["id"])
    script = data["script"]
    products = [Path(p) for p in data["products"]]
    ed = edit.normalize(data.get("edit"), script, len(products))
    segments = [edit.normalize_segment(s) for s in script["segments"] if s["say"].strip()]
    if not segments:
        raise ValueError("The script has no spoken lines.")
    est = edit.estimate(job, script, ed, d)
    costs.check(est["total"], "Rendering this video")
    voice_ref = Path(data["voice_ref"]) if data.get("voice_ref") else None
    cd = edit.cache_dir(d)
    speed = edit.PACES[ed["pace"]][1]

    # 1. Voice, one file per line, cached by its words + pace (re-edits reuse them for free).
    db.update_job(jid, stage="voice")
    seg_audio: list[Path] = []
    keys: list[str] = []
    new_chars = 0
    for seg in segments:
        key = edit.voice_key(seg["say"], ed["pace"], data.get("voice_ref"))
        out = cd / f"voice_{key}.wav"
        if not out.exists():
            raw = fal.tts(seg["say"], cd / f"tts_{key}.wav", voice_ref)
            media.retime(raw, speed, out) if speed != 1.0 else raw.rename(out)
            new_chars += len(seg["say"])
        seg_audio.append(out)
        keys.append(key)
    costs.charge(jid, "voice", costs.tts_cost(new_chars))
    spoken = [media.duration(a) for a in seg_audio]
    # Holds: a pause after a line lets a shot breathe (the voice file is reused).
    for i, seg in enumerate(segments):
        if seg["hold"]:
            lk = edit.line_key(keys[i], seg["hold"])
            seg_audio[i] = media.pad_audio(seg_audio[i], seg["hold"], cd / f"line_{lk}.wav") \
                if not (cd / f"line_{lk}.wav").exists() else cd / f"line_{lk}.wav"
            keys[i] = lk
    lengths = [media.duration(a) for a in seg_audio]
    total = sum(lengths)
    if total > settings.max_video_seconds + 5:
        raise ValueError(f"The voice-over runs {total:.0f}s; the limit is {settings.max_video_seconds}s. Shorten the script.")

    # 2. One talking-avatar render for the on-camera lines, cached by exactly those lines.
    db.update_job(jid, stage="avatar")
    talk_idx = [i for i, s in enumerate(segments) if s["visual"] == "avatar"]
    avatar_video: Path | None = None
    if talk_idx:
        akey = edit.avatar_key([keys[i] for i in talk_idx], job["mode"], data["avatar"])
        avatar_video = cd / f"avatar_{akey}.mp4"
        if not avatar_video.exists():
            talk_audio = media.concat_audio([seg_audio[i] for i in talk_idx], cd / f"talk_{akey}.wav")
            talk_seconds = media.duration(talk_audio)
            source = Path(data["avatar"])
            if job["mode"] == "video":
                fal.lipsync_video(source, talk_audio, avatar_video)
            else:
                fal.photo_avatar(source, talk_audio, avatar_video, script.get("avatar_prompt", ""))
            costs.charge(jid, "avatar", costs.lipsync_cost(talk_seconds, job["mode"]))

        # Green screen / AI cut-out: put the presenter on a new background (cached per backdrop).
        if ed["background"] != "original":
            avatar_video = _swap_background(jid, job, ed, akey, avatar_video, products, cd)

    # 3. Edit: avatar slices (with punch-ins) and product cutaways, in script order.
    db.update_job(jid, stage="edit")
    clips: list[Path] = []
    offset = 0.0
    talk_n = 0
    for i, seg in enumerate(segments):
        out = d / f"clip{i}.mp4"
        flash = ed["flash_cuts"] and i > 0
        if seg["visual"] == "avatar" and avatar_video is not None:
            zoom = 1.14 if (ed["punch_ins"] and talk_n % 2 == 1) else 1.0
            clips.append(media.avatar_slice(avatar_video, offset, lengths[i], seg_audio[i], out, zoom, flash))
            offset += lengths[i]
            talk_n += 1
        else:
            img = products[seg.get("product_index", 0)] if products else Path(data["avatar"])
            if media.is_video(img):  # a video cutaway from the free library
                used = sum(1 for s2 in segments[:i] if s2["visual"] == "product" and s2.get("product_index") == seg.get("product_index"))
                start = (used * 3.0) % max(1.0, media.duration(img) - 1)  # a later cut to the same clip shows a later moment
                clips.append(media.video_cutaway(img, lengths[i], seg_audio[i], out, flash, start))
            else:
                clips.append(media.product_clip(img, lengths[i], seg_audio[i], out, flash))
    transitions = [edit.TRANSITIONS[s["transition"]][1] if i else None for i, s in enumerate(segments)]
    rough = media.assemble(clips, lengths, transitions, d / "rough.mp4")

    # 4. Finish: look, captions + titles, progress bar, music ducked under the voice.
    final = d / "final.mp4"
    ass = None
    starts = [sum(lengths[:i]) for i in range(len(segments))]
    stickers = [(starts[i] + 0.1, starts[i] + lengths[i], s["sticker"], s["sticker_text"], s["sticker_pos"])
                for i, s in enumerate(segments) if s["sticker"] != "none"]
    timeline: list[tuple[str, float]] = []
    for i, s in enumerate(segments):  # captions follow the voice; holds stay quiet
        timeline += [(s["say"], spoken[i])] + ([("", lengths[i] - spoken[i])] if lengths[i] > spoken[i] + 0.01 else [])
    if ed["caption_style"] != "none" or ed["hook_title"] or ed["cta_text"] or stickers:
        ass = captions.build_ass(timeline, d / "captions.ass", ed["caption_style"], ed["caption_position"],
                                 ed["hook_title"], ed["cta_text"], stickers)
    music = Path(data["music"]) if data.get("music") and Path(data["music"]).exists() else None
    effects = [(media.sfx_file(s["sfx"], cd), max(0.0, starts[i] - (0.25 if s["sfx"] == "whoosh" else 0)))
               for i, s in enumerate(segments) if s["sfx"] != "none"]
    media.finish(rough, final, ass, edit.LOOKS[ed["look"]][1], ed["progress_bar"], music, ed["music_volume"],
                 [(path, at) for path, at in effects if path])
    media.thumbnail(final, d / "thumb.jpg")
    data["edit"] = ed

    data["output"] = str(final)
    data["seconds"] = round(media.duration(final), 1)
    from .. import vault  # local import: vault depends on this module

    latest = db.get_job(jid) or job  # keep versions recorded by earlier renders
    data["versions"] = latest["data"].get("versions", data.get("versions", []))
    vault.record_render(jid, data, final, d / "thumb.jpg", clips, segments, lengths)
    db.update_job(jid, status="done", data=data, stage="")
    spent = (db.get_job(jid) or {}).get("spent_usd", 0)
    fal_left = costs.pot_balance("fal")
    notify.send(f"CaitlyGen: video ready · ${spent:.2f} spent · ${fal_left:.2f} fal.ai left",
                f"\"{script.get('title', 'Your video')}\" is done ({data['seconds']}s).\n"
                f"Watch and download: {notify.job_link(jid)}\n\n"
                f"This video cost ${spent:.2f}. Credit left: {costs.balance_text()}.")
