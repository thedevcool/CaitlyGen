"""In-app guide chatbot on a free, open-source model (DeepSeek by default, via any OpenAI-compatible API).

Defaults to OpenRouter's free DeepSeek models. Point it at DeepSeek's own API, or a model on
your own machine (Ollama), by changing ASSISTANT_BASE_URL / ASSISTANT_MODELS / ASSISTANT_API_KEY.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Iterator

import httpx

from ..config import settings

log = logging.getLogger("caitlygen.assistant")

BASE_URL = os.getenv("ASSISTANT_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
API_KEY = os.getenv("ASSISTANT_API_KEY", "")
MODELS = [m.strip() for m in os.getenv(
    "ASSISTANT_MODELS", "deepseek/deepseek-r1-0528:free,deepseek/deepseek-chat-v3-0324:free").split(",") if m.strip()]
GUIDE = (Path(__file__).resolve().parent.parent / "guide.md").read_text(encoding="utf-8")

SYSTEM = """You are the built-in guide of CaitlyGen, a personal AI studio for UGC video ads. Help the user use the app, get unstuck, and make better videos.

How to answer:
- Short and practical: a sentence or two, or a few numbered steps. Use the app's exact button and page names.
- Link to pages with markdown links to relative paths only, e.g. [Library](/library), [Credit](/wallet), [Start the tour](/?tour=1).
- Use the CURRENT PAGE info to answer "why" questions (e.g. read the error shown, the balance).
- You may also give general advice on making good UGC ads (hooks, pacing, filming tips).
- If something isn't covered by the guide, say you're not sure rather than inventing features, buttons or prices.
- You can't press buttons or change anything yourself; tell the user what to tap.

THE APP GUIDE:
{guide}"""


def configured() -> bool:
    return settings.mock or bool(API_KEY) or "localhost" in BASE_URL or "127.0.0.1" in BASE_URL


def _events(model: str, messages: list[dict]) -> Iterator[tuple[str, str]]:
    """Yield ('think'|'text', chunk) from an OpenAI-compatible streaming chat call."""
    headers = {"Content-Type": "application/json"}
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    if "openrouter.ai" in BASE_URL:
        headers["X-Title"] = "CaitlyGen"
    body = {"model": model, "messages": messages, "stream": True, "temperature": 0.4, "max_tokens": 1500}
    with httpx.stream("POST", f"{BASE_URL}/chat/completions", headers=headers, json=body,
                      timeout=httpx.Timeout(90, connect=15)) as r:
        if r.status_code != 200:
            raise httpx.HTTPStatusError(f"{r.status_code}: {r.read().decode(errors='ignore')[:300]}",
                                        request=r.request, response=r)
        in_think = False  # some servers (Ollama) put reasoning inside <think> tags
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0].get("delta", {})
            except (ValueError, KeyError, IndexError):
                continue
            reasoning = delta.get("reasoning") or delta.get("reasoning_content")
            if reasoning:
                yield "think", reasoning
            text = delta.get("content") or ""
            while text:
                if in_think:
                    end = text.find("</think>")
                    if end < 0:
                        yield "think", text
                        text = ""
                    else:
                        yield "think", text[:end]
                        text, in_think = text[end + 8:], False
                else:
                    start = text.find("<think>")
                    if start < 0:
                        yield "text", text
                        text = ""
                    else:
                        if start:
                            yield "text", text[:start]
                        text, in_think = text[start + 7:], True


def _mock(question: str, page: str) -> Iterator[tuple[str, str]]:
    for chunk in ["The user is asking about ", "the app. ", "I'll point them to the right page."]:
        time.sleep(0.05)
        yield "think", chunk
    answer = (f"Test mode reply. You asked: “{question[:80]}”. You're on {page}. "
              "To make a video, go to [Studio](/), add yourself and your products, then tap **Write the script**. "
              "You can replay the [tour](/?tour=1) any time.")
    for word in answer.split(" "):
        time.sleep(0.01)
        yield "text", word + " "


def chat(history: list[dict], page_context: str) -> Iterator[tuple[str, str]]:
    """Stream ('think'|'text'|'model'|'error', data) for the conversation."""
    history = [m for m in history if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-12:]
    for m in history:
        m["content"] = m["content"][:4000]
    if not history or history[-1]["role"] != "user":
        yield "error", "Ask me something first."
        return
    if settings.mock:
        yield "model", "test mode"
        yield from _mock(history[-1]["content"], page_context.splitlines()[0] if page_context else "a page")
        return
    if not configured():
        yield "error", ("The guide isn't set up yet. Add a free OpenRouter key as ASSISTANT_API_KEY in the server's "
                        ".env (see the README), then restart CaitlyGen.")
        return
    messages = [{"role": "system", "content": SYSTEM.format(guide=GUIDE)},
                {"role": "system", "content": f"CURRENT PAGE:\n{page_context}"}, *history]
    last_error = ""
    for model in MODELS:  # free endpoints rate-limit; fall through to the next model before any output
        started = False
        try:
            for kind, chunk in _events(model, messages):
                if not started:
                    yield "model", model.split("/")[-1].replace(":free", "")
                    started = True
                yield kind, chunk
            if started:
                return
        except httpx.HTTPError as e:
            last_error = str(e)
            log.warning("Assistant model %s failed: %s", model, last_error[:200])
            if started:
                yield "error", "The answer was cut off. Please ask again."
                return
    if "429" in last_error:
        yield "error", "The free model is busy or today's free limit is used up. Try again in a little while."
    else:
        yield "error", "The guide couldn't reach its model just now. Try again in a moment."
