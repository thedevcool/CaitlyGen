"""Image studio: presenter portraits, product scenes, studio clean-ups, free prompts.

Images are made in a small background pool so the page stays responsive, and every
image is charged to the wallet like any other paid step.
"""
from __future__ import annotations

import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import costs, db
from ..config import settings
from ..providers import fal

log = logging.getLogger("caitlygen.images")
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caitlygen-images")

NO_TEXT = "No added text, captions, watermarks or logos other than those already on the product."

PRESETS = {
    "presenter": {
        "label": "Presenter",
        "hint": "A woman in her late 20s with braids, warm smile, cream knit top, bright apartment",
        "aspect": "9:16",
        "template": ("Photorealistic vertical smartphone selfie-video frame of {p}. Looking straight into the camera, "
                     "mouth closed and relaxed, face and shoulders in frame, natural window light, real skin texture, "
                     "candid everyday look, slightly imperfect framing like a creator filming themselves. {no_text}"),
    },
    "scene": {
        "label": "Product scene",
        "hint": "On a bathroom shelf in soft morning light, next to a towel and a plant",
        "aspect": "9:16",
        "needs_ref": True,
        "template": ("Place this exact product {p}. Keep the product's shape, label, colours and printed text exactly "
                     "as in the reference photo, at a believable real-world size. Photorealistic vertical smartphone "
                     "photo, natural light, gentle depth of field. {no_text}"),
    },
    "clean": {
        "label": "Studio clean-up",
        "hint": "Soft warm beige background",
        "aspect": "4:5",
        "needs_ref": True,
        "template": ("Turn this into a clean studio product photo of the same product: identical shape, label, colours "
                     "and printed text. Centred on a seamless background ({p}), soft diffused key light, subtle "
                     "contact shadow, crisp focus. {no_text}"),
    },
    "free": {
        "label": "Anything",
        "hint": "Close-up of hands rubbing shea butter into dry knuckles, warm light",
        "aspect": "9:16",
        "template": "{p}. Photorealistic. {no_text}",
    },
}


def scene_prompts(brief: str) -> list[str]:
    """Two lifestyle shots for a video, from the creator's brief."""
    about = " ".join(brief.split())[:220]
    t = PRESETS["scene"]["template"]
    return [
        t.format(p=f"in a person's hand in the everyday setting where it is used (context: {about})", no_text=NO_TEXT),
        t.format(p=f"styled on a tidy surface with a few complementary props that suit this product (context: {about})",
                 no_text=NO_TEXT),
    ]


def build_prompt(kind: str, text: str) -> str:
    preset = PRESETS.get(kind, PRESETS["free"])
    return preset["template"].format(p=text.strip().rstrip("."), no_text=NO_TEXT)


def price(kind: str, quality: str, has_refs: bool) -> float:
    p = settings.prices
    if has_refs:
        return p.image_edit
    return p.image_fast if quality == "fast" else p.image_best


def image_dir() -> Path:
    d = settings.data_dir / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run(image_id: str) -> None:
    img = db.get_image(image_id)
    if not img or img["status"] != "pending":
        return
    refs = [Path(r) for r in img["refs"] if Path(r).exists()]
    opts = img["opts"]
    cost = price(img["kind"], opts.get("quality", "best"), bool(refs))
    out = image_dir() / f"{image_id}.jpg"
    try:
        costs.check(cost, "Making this image")
        prompt = build_prompt(img["kind"], img["prompt"])
        aspect = opts.get("aspect") or PRESETS.get(img["kind"], PRESETS["free"])["aspect"]
        if refs:
            fal.edit_image(prompt, refs, out, aspect)
        else:
            fal.generate_image(prompt, out, aspect, opts.get("quality", "best"))
        costs.charge(f"image:{image_id}", "image", cost)
        db.update_image(image_id, status="done", path=str(out))
    except Exception as e:
        log.warning("Image %s failed: %s", image_id, e)
        db.update_image(image_id, status="failed", error=str(e)[:300])


def submit(image_id: str) -> None:
    _pool.submit(_run, image_id)


def resume_pending() -> None:
    for img in db.list_images(500, status="pending"):
        submit(img["id"])


def add_upload(src: Path) -> str:
    """Keep an uploaded photo in the gallery so it can be cleaned up or used in scenes."""
    image_id = db.create_image("upload", "", [], {}, status="done")
    out = image_dir() / f"{image_id}{src.suffix.lower() or '.jpg'}"
    shutil.copy(src, out)
    db.update_image(image_id, path=str(out))
    return image_id
