"""Script writer: turns a rough brief + product photos into a timed UGC script."""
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
    hook_title: str = Field(description="2 to 6 punchy words shown on screen over the first seconds. Not the same words as the first spoken line.")
    cta_text: str = Field(description="2 to 6 words for the end card, e.g. 'Order on Instagram'. Only what the brief supports.")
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
                  avatar_prompt="A person talking casually to a phone camera.",
                  hook_title="Wait for it", cta_text="Link below", segments=segs)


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


# ------------------------------------------------------------------ director
class DirSegment(Segment):
    transition: Literal["cut", "fade", "slide", "slideup", "zoom", "whip", "wipe", "dissolve", "circle"] = Field(
        description="Transition INTO this line from the previous one. 'cut' for most lines; use effects sparingly.")
    hold: float = Field(description="Pause after the line in seconds: 0, 0.5 or 1. Lets a product shot breathe.")
    sticker: Literal["none", "arrow", "circle", "star", "heart", "check", "sparkle", "badge"]
    sticker_text: str = Field(description="Text for a 'badge' sticker (1-3 words), else empty.")
    sticker_pos: Literal["tr", "tl", "center", "br", "bl"]
    sfx: Literal["none", "whoosh", "pop", "ding", "click", "boom"] = Field(description="Sound effect at the start of this line.")


class EditPlan(BaseModel):
    caption_style: Literal["pop", "karaoke", "clean", "boxed", "none"]
    caption_position: Literal["lower", "middle"]
    punch_ins: bool = Field(description="Alternate tight and wide framing on talking lines.")
    flash_cuts: bool = Field(description="Quick white flash into each new shot.")
    progress_bar: bool = Field(description="Thin bar along the top that fills as the video plays.")
    look: Literal["natural", "warm", "crisp", "moody", "mono"]
    pace: Literal["normal", "brisk", "fast"] = Field(description="Speech speed: 1.0x, 1.1x, 1.2x.")
    hook_title: str = Field(description="On-screen text over the first seconds; empty for none.")
    cta_text: str = Field(description="End card text; empty for none.")
    music_volume: float = Field(description="0 to 1. Music is only heard if a track is chosen.")
    background: Literal["original", "green", "blue", "ai"] = Field(
        description="'green'/'blue' only if the presenter was filmed on that colour screen; 'ai' cuts out any footage (paid).")
    backdrop: str = Field(description="What goes behind the presenter when background isn't original: 'blur', "
                                      "'product:N', or 'color:black|white|cream|blush|sky|sage'.")


class DirectorTake(BaseModel):
    reply: str = Field(description="One or two short sentences to the creator: what you changed, or why you didn't.")
    segments: list[DirSegment] = Field(description="The full script after your changes (unchanged lines included).")
    edit: EditPlan = Field(description="The full edit settings after your changes.")
    render_now: bool = Field(description="True only if the creator asked to render, export or make the video now.")


DIRECTOR_SYSTEM = """You are the director of a short UGC video ad. The creator talks to you in plain words; you change the script and the edit to match, like a good human editor would.

You can change:
- The script lines: rewrite, shorten, lengthen, reorder, add or remove lines, change the shot for a line ('avatar' = presenter on camera, 'product' = cut to product photo N).
- Per line: the transition into it, a hold (pause) after it, a sticker (arrow, circle, star, heart, check, sparkle, or a text badge) with its position, and a sound effect at its start (whoosh, pop, ding, click, boom).
- The edit: caption style (pop = bold word pops, karaoke = words fill as spoken, clean = calm sentence captions, boxed = text on a dark box, none), caption position, punch-in zooms, flash cuts, progress bar, colour look, pace, hook title, end card text, music volume, and the background behind the presenter (green/blue screen keying, AI cut-out, with a blur, product photo or colour behind).

Rules:
- Do exactly what was asked, plus only the small changes needed to make it work (e.g. shortening to hit a target length). Leave everything else as it is.
- About 2.6 spoken words per second at normal pace; brisk is 1.1x, fast is 1.2x. Holds add to the length.
- Taste: effects should help the message. A whoosh pairs with a slide or whip; a ding or check suits a benefit or result; an arrow or circle points at the product. Don't put an effect on every line.
- You can't make new music; if asked, say they can generate a track in the Music section of the Edit panel.
- Keep the script's facts honest: use only what is in the brief and the current script. No invented claims, prices or testimonials.
- Product photo indexes must exist. If asked for something you can't do (new footage, a specific song, effects not listed), say so briefly in the reply and suggest the closest option.
- Follow the creator's playbook below unless this instruction says otherwise.
- Reply like a calm, confident editor. Short."""


def _mock_direct(message: str, segments: list[dict], edit_plan: dict) -> DirectorTake:
    m = message.lower()
    segs = [DirSegment(**{"transition": "cut", "hold": 0.0, "sticker": "none", "sticker_text": "",
                          "sticker_pos": "tr", "sfx": "none", **s}) for s in segments]
    e = dict(edit_plan)
    done = []
    for style in ("karaoke", "clean", "boxed", "pop"):
        if style in m:
            e["caption_style"] = style; done.append(f"{style} captions")
    for look in ("warm", "crisp", "moody", "mono"):
        if look in m:
            e["look"] = look; done.append(f"{look} look")
    if "shorter" in m and len(segs) > 2:
        segs.pop(-2); done.append("cut a line")
    if "faster" in m or "fast pace" in m:
        e["pace"] = "brisk"; done.append("brisker pace")
    if "whoosh" in m and len(segs) > 1:
        segs[1].transition, segs[1].sfx = "slide", "whoosh"; done.append("slide + whoosh into line 2")
    if "sticker" in m or "arrow" in m:
        k = next((i for i, x in enumerate(segs) if x.visual == "product"), 0)
        segs[k].sticker, segs[k].sticker_pos = "arrow", "tr"; done.append(f"arrow on line {k + 1}")
    if "green screen" in m:
        e["background"], e["backdrop"] = "green", "product:0"; done.append("green screen onto product 1")
    if "no captions" in m:
        e["caption_style"] = "none"; done.append("captions off")
    reply = "Test mode: " + (", ".join(done) if done else "I couldn't match that to a change.") + "."
    return DirectorTake(reply=reply, segments=segs, edit=EditPlan(**e), render_now="render" in m)


def direct(message: str, brief: str, segments: list[dict], edit_plan: dict, labels: list[str],
           playbook: str = "", history: list[dict] | None = None) -> DirectorTake:
    if settings.mock:
        return _mock_direct(message, segments, edit_plan)

    import json

    import anthropic

    shots = "\n".join(f"- product {i}: {l}" for i, l in enumerate(labels)) or "(no product photos)"
    recent = "\n".join(f"Creator: {h['you']}\nYou: {h['director']}" for h in (history or [])[-4:])
    state = (f"BRIEF:\n{brief}\n\nPRODUCT PHOTOS:\n{shots}\n\n"
             f"CURRENT SCRIPT (JSON):\n{json.dumps(segments, ensure_ascii=False)}\n\n"
             f"CURRENT EDIT (JSON):\n{json.dumps(edit_plan)}\n\n"
             + (f"CREATOR'S PLAYBOOK:\n{playbook}\n\n" if playbook else "")
             + (f"EARLIER IN THIS SESSION:\n{recent}\n\n" if recent else "")
             + f"INSTRUCTION:\n{message}")
    response = anthropic.Anthropic().beta.messages.parse(
        model=settings.models.llm,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=DIRECTOR_SYSTEM,
        messages=[{"role": "user", "content": state}],
        output_format=DirectorTake,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError("The director couldn't work with that instruction. Try rewording it.")
    return response.parsed_output


# ------------------------------------------------------------------ social captions
SocialPlatform = Literal["tiktok", "instagram", "facebook", "x", "whatsapp"]


class PlatformCopy(BaseModel):
    platform: SocialPlatform
    caption: str = Field(description="The post text, without the hashtags (they go in 'hashtags').")
    hashtags: list[str] = Field(description="Hashtags without the # sign. Empty for WhatsApp.")
    first_comment: str = Field(description="Instagram only: an optional first comment (e.g. a question to start replies). Empty otherwise.")
    alt_text: str = Field(description="Instagram and Facebook: one-sentence description of the video for screen readers. Empty otherwise.")
    best_time: str = Field(description="When to post, as a short suggestion in plain words, based on the past results given; general guidance if there are none.")
    tip: str = Field(description="One practical tip for this platform for this video (e.g. the AI-content label, the cover, the first line).")


class SocialPack(BaseModel):
    posts: list[PlatformCopy]


SOCIAL_SYSTEM = """You write the posts that go with a finished short vertical video ad (9:16, under a minute) made by a small creator about her own product. Write one post per requested platform, tuned for engagement there:

- TikTok: a scroll-stopping first line (under 100 characters), 1 or 2 more short lines, a clear call to action; 3 to 5 hashtags mixing niche and broad. Remind her in the tip to switch on TikTok's AI-generated content label, because the video uses an AI voice and lip-sync.
- Instagram (Reels): the hook within the first 125 characters, short lines, a call to action; up to 5 relevant hashtags; a first_comment that invites replies; alt_text. Tip: mention the "AI info" label when posting if Instagram offers it.
- Facebook (Page Reel): conversational, 1 to 3 short sentences, a call to action, 0 to 3 hashtags; alt_text.
- X: at most 270 characters including the hashtags; punchy; 1 or 2 hashtags.
- WhatsApp: a friendly message she can send to customers or post with the video: 1 to 3 sentences and the call to action, no hashtags, at most 1 emoji.

Rules: use only facts from the brief, the script and the plan. Never invent prices, discounts, results, statistics, medical or financial claims, or links; if the brief names where to order, use it, otherwise say "link in bio" (Instagram/TikTok) or "message me" (WhatsApp/Facebook). Match the language of the brief. Emojis: at most 2 per post, none if the brief's tone is formal. No hashtag stuffing. Each platform's post should read naturally there, not as a copy of the others."""


LOOK_SYSTEM = """You write the description for generating a NEW, made-up presenter for a short video ad, inspired by
the look of a stock photo. Describe only generic, non-identifying things: rough age range, gender presentation,
hair style and colour, clothing, accessories, mood/expression, setting and lighting. Never describe distinctive
facial features, never name or guess who the person is, and never ask to copy their face. One sentence, under 40
words, starting with "a" (e.g. "a man in his 40s with short grey hair and a neat beard, navy suit and striped tie,
calm confident look, inside a bright greenhouse"). If there is no person, describe a fitting presenter for the scene."""


def presenter_look(image: Path, title: str = "") -> str:
    """A description of the look in a stock shot, for making a new, fictional presenter in that style."""
    if settings.mock:
        return f"a woman in her late 20s with braids, cream knit top, warm smile, bright apartment ({title or 'stock shot'})"

    import anthropic

    response = anthropic.Anthropic().beta.messages.create(
        model=settings.models.llm,
        max_tokens=400,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=LOOK_SYSTEM,
        messages=[{"role": "user", "content": [{"type": "text", "text": f"Stock shot titled: {title[:120]}"}, _image_block(image)]}],
    )
    text = " ".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip().strip('"')
    if not text:
        raise RuntimeError("No description came back.")
    return text[:400]


def _mock_social(platforms: list[str], title: str) -> SocialPack:
    posts = []
    for p in platforms:
        posts.append(PlatformCopy(platform=p, caption=f"Test mode post for {p}: {title}. Order today!",
                                  hashtags=[] if p == "whatsapp" else ["testmode", "ugc"],
                                  first_comment="Which one would you try first?" if p == "instagram" else "",
                                  alt_text="A creator shows the product to camera." if p in ("instagram", "facebook") else "",
                                  best_time="Weekday evening", tip="Test mode: no model call was made."))
    return SocialPack(posts=posts)


def social_captions(platforms: list[str], title: str, brief: str, script_text: str, plan: dict, history: str = "") -> SocialPack:
    if settings.mock:
        return _mock_social(platforms, title)

    import anthropic

    plan_txt = "\n".join(f"{k}: {v}" for k, v in (plan or {}).items() if v) or "(none)"
    response = anthropic.Anthropic().beta.messages.parse(
        model=settings.models.llm,
        max_tokens=6000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=SOCIAL_SYSTEM,
        messages=[{"role": "user", "content": f"PLATFORMS: {', '.join(platforms)}\n\nTITLE: {title}\n\nBRIEF:\n{brief[:2000]}\n\n"
                                               f"WHAT SHE SAYS IN THE VIDEO:\n{script_text[:2500]}\n\nPLAN:\n{plan_txt}\n\n"
                                               f"HER PAST POSTS AND RESULTS:\n{history or '(none yet)'}"}],
        output_format=SocialPack,
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise RuntimeError("The caption writer returned nothing usable.")
    pack = response.parsed_output
    pack.posts = [p for p in pack.posts if p.platform in platforms]
    return pack
