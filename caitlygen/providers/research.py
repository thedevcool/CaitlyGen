"""Online research: the AI searches the web about the product before the script is written.

Uses the Anthropic API's built-in web search tool (runs on Anthropic's side, billed per search),
so there is no extra search service or key. Research is a helper: if it fails, the
script is still written from your brief alone.
"""
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from pathlib import Path

from ..config import settings

log = logging.getLogger("caitlygen.research")
MAX_SEARCHES = 4

SYSTEM = """You research products for short UGC video ads. Use web search to learn about the product in the brief (the photos may show the brand and name on the label).

Write concise research notes for a scriptwriter, in plain text with these headings:
WHAT IT IS - one or two lines.
KEY FACTS - specs, ingredients, sizes, what it does. Only facts you found stated by the brand or a reputable seller.
WHO BUYS IT AND WHY - the problems it solves, in customers' own words where reviews show them.
COMMON OBJECTIONS - what doubters say, and the honest answer if there is one.
ANGLES - three hook ideas grounded in the above.
AVOID - claims that would be unsupported, medical/financial, or that only competitors or forums make.

If you cannot identify the exact product, research the product category instead and say so in WHAT IT IS.
Keep it under 350 words. No marketing fluff."""


@dataclass
class Research:
    notes: str = ""
    sources: list[dict] = field(default_factory=list)  # {"title", "url"}
    searches: int = 0


def _image_block(path: Path) -> dict:
    small = path.with_name(path.stem + "_llm.jpg")
    if not small.exists():
        from ..pipeline import media

        media.run(["-i", str(path), "-vf", "scale='min(1024,iw)':-2", "-frames:v", "1", "-q:v", "4", str(small)])
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.standard_b64encode(small.read_bytes()).decode()}}


def research_product(brief: str, product_images: list[Path]) -> Research:
    if settings.mock:
        return Research(
            notes="WHAT IT IS - Test mode: no web search was made.\nKEY FACTS - (from your brief only)\n"
                  "ANGLES - Show the problem, then the product in use, then the result.",
            sources=[{"title": "Test mode", "url": "https://example.com"}],
        )

    import anthropic

    content: list[dict] = []
    for i, img in enumerate(product_images[:3]):
        content += [{"type": "text", "text": f"Product photo {i}:"}, _image_block(img)]
    content.append({"type": "text", "text": f"Brief from the creator:\n{brief}"})
    messages: list[dict] = [{"role": "user", "content": content}]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": MAX_SEARCHES}]

    client = anthropic.Anthropic()
    out = Research()
    for _ in range(3):  # resume server-side search loops that pause, at most twice
        response = client.beta.messages.create(
            model=settings.models.llm,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low"},
            system=SYSTEM,
            tools=tools,
            messages=messages,
        )
        if response.stop_reason == "refusal":
            return out
        for block in response.content:
            if block.type == "server_tool_use":
                out.searches += 1
            elif block.type == "web_search_tool_result" and isinstance(block.content, list):
                for r in block.content:
                    url, title = getattr(r, "url", None), getattr(r, "title", None)
                    if url and url.startswith(("https://", "http://")) and all(s["url"] != url for s in out.sources):
                        out.sources.append({"title": title or url, "url": url})
        if response.stop_reason != "pause_turn":
            out.notes = "".join(b.text for b in response.content if b.type == "text").strip()
            break
        messages = [messages[0], {"role": "assistant", "content": response.content}]
    out.sources = out.sources[:8]
    return out
