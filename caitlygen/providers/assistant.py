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


_free = {"at": 0.0, "ids": []}
_working: dict[str, str] = {}  # the last free model that answered, tried first next time


def free_models(prefer: tuple[str, ...] = ("deepseek",), limit: int = 4) -> list[str]:
    """Free chat models OpenRouter offers right now (cached 6 h). Free model names change often;
    this keeps the guide and the apprentice working when a listed one is retired."""
    if "openrouter.ai" not in BASE_URL or settings.mock:
        return []
    if _free["ids"] and time.time() - _free["at"] < 6 * 3600:
        return _free["ids"][:limit]
    try:
        r = httpx.get(f"{BASE_URL}/models", timeout=10)
        rows = r.json().get("data", []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return _free["ids"][:limit]
    def free(m: dict) -> bool:
        pr = m.get("pricing") or {}
        try:
            return float(pr.get("prompt", 1)) == 0 and float(pr.get("completion", 1)) == 0
        except (TypeError, ValueError):
            return False
    picks = [m for m in rows if free(m) and "text" in ((m.get("architecture") or {}).get("output_modalities") or ["text"])
             and (m.get("context_length") or 0) >= 16000]
    picks.sort(key=lambda m: (not any(w in m["id"] for w in prefer), -(m.get("context_length") or 0)))
    _free.update(at=time.time(), ids=[m["id"] for m in picks][:12])
    return _free["ids"][:limit]


def problem(statuses: list[int], text: str) -> str:
    """A plain-English reason for a failed call to the free model, with the fix."""
    low = text.lower()
    if any(s in (401, 403) for s in statuses) and "data policy" not in low:
        return ("OpenRouter refused the guide's key. Make a new free key at openrouter.ai/keys, put it in "
                "ASSISTANT_API_KEY in the server's .env, then restart CaitlyGen.")
    if "data policy" in low or "privacy" in low:
        return ("OpenRouter's privacy settings block the free models. On openrouter.ai, open Settings → Privacy "
                "and allow free models (they may use prompts for training), then ask again.")
    if 402 in statuses:
        return "OpenRouter turned the request down for billing reasons (402). Check your OpenRouter account."
    if 429 in statuses:
        return "The free model is busy or today's free limit is used up. Try again in a little while."
    return "The guide couldn't reach its model just now. Try again in a moment."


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
    from . import umi_chat
    ok, _why = umi_chat.available()
    if ok:  # Umi on Claude: reads her studio with tools; falls back to the free model if it can't answer
        said = False
        for kind, data in umi_chat.chat(history, page_context, GUIDE):
            if kind == "error" and not said:
                log.warning("Claude chat unavailable, using the free model: %s", data)
                break
            said = said or kind in ("text", "action")
            yield kind, data
        else:
            return
        if said:
            return
    if not configured():
        yield "error", ("The guide isn't set up yet. Add a free OpenRouter key as ASSISTANT_API_KEY in the server's "
                        ".env (see the README), then restart CaitlyGen.")
        return
    messages = [{"role": "system", "content": SYSTEM.format(guide=GUIDE)},
                {"role": "system", "content": f"CURRENT PAGE:\n{page_context}"}, *history]
    errors: list[str] = []
    statuses: list[int] = []
    tried: list[str] = []
    candidates = ([_working["chat"]] if _working.get("chat") else []) + MODELS
    discovered = False
    while True:
        model = next((m for m in candidates if m not in tried), None)
        if model is None:
            # the listed models failed (often: retired). Ask OpenRouter which free ones exist now, once.
            if discovered or any(s in (401, 402, 403) for s in statuses) or "data policy" in " ".join(errors).lower():
                break
            discovered = True
            candidates += [m for m in free_models() if m not in candidates][:3]
            continue
        tried.append(model)
        started = False
        try:
            for kind, chunk in _events(model, messages):  # free endpoints rate-limit: fall through before any output
                if not started:
                    yield "model", model.split("/")[-1].replace(":free", "")
                    started = True
                yield kind, chunk
            if started:
                _working["chat"] = model
                return
        except httpx.HTTPError as e:
            errors.append(str(e))
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code:
                statuses.append(int(code))
            log.warning("Assistant model %s failed: %s", model, str(e)[:300])
            if started:
                yield "error", "The answer was cut off. Please ask again."
                return
    yield "error", problem(statuses, " ".join(errors))
