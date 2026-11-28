"""Script writer: turns a rough brief + product photos into a timed UGC script (Claude)."""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from ..config import settings
from ..pipeline import media


class Segment(BaseModel):
    visual: Literal["avatar", "product"] = Field(
        description="'avatar' = presenter talks to camera; 'product' = cut to a product photo while the voice continues")
    product_index: int = Field(description="Which product photo to show (0-based). Use 0 for avatar segments.")
    say: str = Field(description="Exactly what the presenter says in this segment. Spoken, casual, no stage directions.")


class Script(BaseModel):
    title: str
    angle: str = Field(description="One line: the hook angle chosen and why it fits the product.")
    avatar_prompt: str = Field(description="Short visual description of the presenter speaking, for the animation model.")
    segments: list[Segment]


SYSTEM = """You write short-form UGC video ads (TikTok, Reels, Shorts) delivered by one presenter talking to a phone camera.

Rules:
- Segment 1 is always an 'avatar' segment containing the hook: a pattern-interrupting first line under 12 words.
- Structure: hook -> the problem or desire -> the product (with 'product' cutaways) -> one concrete proof point from the brief -> clear call to action (avatar).
- Mix in 1 to 3 'product' segments of one or two sentences each, pointing at the photos provided. Never reference a product photo index that does not exist.
- Sound like a real person: contractions, short sentences, one casual aside. No emojis, hashtags, brackets or stage directions in 'say'.
- Some photos may be AI-made scene shots of the product; they are labelled. Use them for lifestyle moments, real photos for close looks.
- Use only facts from the brief, what is visible in the photos, and the research notes if given. Prefer the brief where they disagree. Never name competitors. Do not invent statistics, prices, discounts, awards, medical or financial claims, or a personal history with the product ("I've used this for years"). The presenter may react to the product and explain it.
- Respect the requested length: about {words} spoken words in total.
- If the brief names a language, write in that language."""


def _image_block(path: Path) -> dict:
    small = path.with_name(path.stem + "_llm.jpg")
    if not small.exists():
        media.run(["-i", str(path), "-vf", "scale='min(1024,iw)':-2", "-frames:v", "1", "-q:v", "4", str(small)])
    data = base64.standard_b64encode(small.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def _mock_script(brief: str, n_products: int) -> Script:
    topic = (brief.strip().split(".")[0] or "this")[:80]
    segs = [
        Segment(visual="avatar", product_index=0, say="Okay, I need to show you something real quick."),
        Segment(visual="avatar", product_index=0, say=f"So here's the thing: {topic}."),
    ]
    for i in range(min(n_products, 2)):
        segs.append(Segment(visual="product", product_index=i, say="Look at this. It's honestly so simple to use."))
    segs.append(Segment(visual="avatar", product_index=0, say="Link is below. Go check it out before it sells out."))
    return Script(title="Mock script", angle="Mock mode: no model call was made.",
                  avatar_prompt="A person talking casually to a phone camera.", segments=segs)


def write_script(brief: str, product_images: list[Path], presenter_image: Path | None,
                 target_seconds: int, research_notes: str = "",
                 labels: list[str] | None = None, playbook: str = "") -> Script:
    if settings.mock:
        return _mock_script(brief, len(product_images))

    import anthropic

    content: list[dict] = []
    if presenter_image is not None:
        content += [{"type": "text", "text": "The presenter (for context only):"}, _image_block(presenter_image)]
    for i, img in enumerate(product_images):
        label = (labels[i] if labels and i < len(labels) else "real photo")
        content += [{"type": "text", "text": f"Product photo {i} ({label}):"}, _image_block(img)]
    text = f"Target length: about {target_seconds} seconds.\n\nBrief from the creator:\n{brief}"
    if research_notes:
        text += f"\n\nResearch notes from the web (check against the brief):\n{research_notes}"
    if playbook:
        text += f"\n\n{playbook}"
    content.append({"type": "text", "text": text})

    client = anthropic.Anthropic()
    response = client.beta.messages.parse(
        model=settings.models.llm,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=SYSTEM.format(words=int(target_seconds * 2.6)),
        messages=[{"role": "user", "content": content}],
        output_format=Script,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The script model declined this brief. Try rewording it.")
    script = response.parsed_output
    if script is None:
        raise RuntimeError("The script model returned no usable script.")
    # Keep indexes valid even if the model slips.
    for s in script.segments:
        if s.visual == "product" and not (0 <= s.product_index < len(product_images)):
            s.visual, s.product_index = "avatar", 0
    return script


# ------------------------------------------------------------------ learning
class LessonOut(BaseModel):
    text: str = Field(description="One short, specific instruction for future scripts, in the imperative.")
    evidence: str = Field(description="What in the edits or results showed this, in a few words.")


class LearnResult(BaseModel):
    lessons: list[LessonOut] = Field(description="The full updated list of learned lessons, most important first.")
    summary: str = Field(description="One sentence for the creator: what you learned this time, or that nothing new was learned.")


LEARN_SYSTEM = """You maintain a short playbook of what one creator wants from their UGC ad scripts, learned from how they edit drafts and how their videos perform.

You get the current learned lessons, the creator's own fixed rules, and one new piece of evidence. Return the full updated list of learned lessons.

- Learn preferences that will generalise to future videos: tone, hook style, length of lines, words and phrases they add or always cut, how they close, language or dialect, how much they mention the product, pacing.
- Ignore one-off content changes (a corrected fact, a product-specific detail) unless they reveal a pattern.
- Evidence from results counts more than evidence from edits; repeated evidence counts more than a single case.
- Merge duplicates, sharpen vague lessons, and drop lessons the new evidence contradicts.
- Never repeat or contradict the creator's fixed rules; they are handled separately.
- At most {max_lessons} lessons, each under 25 words. If the evidence teaches nothing new, return the current lessons unchanged."""


def _mock_learn(current: list[dict], evidence: str) -> LearnResult:
    lessons = [LessonOut(text=l["text"], evidence=l.get("evidence", "")) for l in current]
    first = next((ln[6:].strip() for ln in evidence.splitlines() if ln.startswith("AFTER:")), "")
    if first and all("Open with lines like" not in l.text for l in lessons):
        lessons.insert(0, LessonOut(text=f'Open with lines like: "{first[:60]}"', evidence="Test mode: from your edit"))
        return LearnResult(lessons=lessons, summary="Test mode: learned your hook style from an edit.")
    return LearnResult(lessons=lessons, summary="Test mode: nothing new learned.")


def learn(current: list[dict], fixed_rules: list[str], evidence: str, max_lessons: int = 15) -> LearnResult:
    if settings.mock:
        return _mock_learn(current, evidence)

    import anthropic

    current_txt = "\n".join(f"- {l['text']}  (evidence: {l.get('evidence', '')})" for l in current) or "(none yet)"
    fixed_txt = "\n".join(f"- {r}" for r in fixed_rules) or "(none)"
    response = anthropic.Anthropic().beta.messages.parse(
        model=settings.models.llm,
        max_tokens=8000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=LEARN_SYSTEM.format(max_lessons=max_lessons),
        messages=[{"role": "user", "content": f"CURRENT LEARNED LESSONS:\n{current_txt}\n\n"
                                               f"CREATOR'S FIXED RULES:\n{fixed_txt}\n\nNEW EVIDENCE:\n{evidence}"}],
        output_format=LearnResult,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError("The learning step returned nothing usable.")
    result = response.parsed_output
    result.lessons = result.lessons[:max_lessons]
    return result
