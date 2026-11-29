"""The apprentice: a small local model that learns the paid model's jobs and takes them over gradually.

It sits in front of the paid ("teacher") model for the text tasks: Director edits, learning
updates, script drafts, and product research. Each task is a *skill* that moves through stages:

  watching  the teacher does the work; the apprentice quietly tries the same task for free and
            is scored against the teacher's answer.
  trial     once it agrees often enough, it answers some requests itself. The teacher still
            checks part of its work, so mistakes are caught (and the teacher's answer used).
  trusted   it answers (almost) everything; the teacher spot-checks a small share. If quality
            slips, the skill drops back to trial automatically.

Two things cost no RAM at all and save money from day one:
  * memory: research about a product you've used before is reused, and Director instructions
    it has seen before (edit-only ones) are replayed exactly as the teacher did them.
  * the dataset of teacher examples it keeps, which is also exportable for fine-tuning.

The student runs in one of two places (APPRENTICE_BACKEND):
  ollama   a small model on this server, only when there's enough free RAM; it unloads itself
           shortly after use so other apps on the server keep their memory.
  hosted   a free model on OpenRouter (or any OpenAI-compatible API): no RAM or CPU on the
           server. It shares the guide chatbot's key, and keeps to a daily request budget so the
           free tier isn't used up (some requests are left for the chatbot).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import random
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import httpx
from pydantic import BaseModel, ValidationError

from . import costs, db
from .config import settings
from .providers import llm, research as research_mod

log = logging.getLogger("caitlygen.apprentice")

OLLAMA_URL = os.getenv("APPRENTICE_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.getenv("APPRENTICE_MODEL", "qwen2.5:1.5b")
MIN_FREE_MB = int(os.getenv("APPRENTICE_MIN_FREE_MB", "1500"))
KEEP_ALIVE = os.getenv("APPRENTICE_KEEP_ALIVE", "90s")  # unload soon after use: RAM goes back to the server

# Hosted student (free model on OpenRouter by default): no RAM needed on the server.
BACKEND = "hosted" if os.getenv("APPRENTICE_BACKEND", "ollama").strip().lower() in ("hosted", "openrouter", "online") else "ollama"
HOSTED_URL = os.getenv("APPRENTICE_BASE_URL", os.getenv("ASSISTANT_BASE_URL", "https://openrouter.ai/api/v1")).rstrip("/")
HOSTED_KEY = os.getenv("APPRENTICE_API_KEY", os.getenv("ASSISTANT_API_KEY", ""))
HOSTED_MODELS = [m.strip() for m in os.getenv(
    "APPRENTICE_HOSTED_MODELS", "deepseek/deepseek-chat-v3-0324:free,deepseek/deepseek-r1-0528:free").split(",") if m.strip()]
# OpenRouter's free tier allows about 50 requests a day (about 1000 once you've bought $10 of credit);
# the apprentice keeps to this many so the guide chatbot still has some left.
DAILY_LIMIT = int(os.getenv("APPRENTICE_DAILY_LIMIT", "35"))
if BACKEND == "hosted":
    MODEL = HOSTED_MODELS[0] if HOSTED_MODELS else "none"

SKILLS: dict[str, dict[str, Any]] = {
    "research": {"label": "Product research", "what": "Reuses what it already found about a product.",
                 "memory_only": True, "price": lambda: settings.prices.research_per_call},
    "director": {"label": "Director", "what": "Turns your instructions into script and edit changes.",
                 "trial": 0.80, "trusted": 0.90, "price": lambda: settings.prices.director_per_call},
    "learn": {"label": "Learning", "what": "Updates the playbook from your edits and results.",
              "trial": 0.65, "trusted": 0.78, "price": lambda: settings.prices.learn_per_call},
    "script": {"label": "Script drafts", "what": "Writes first drafts; judged by how much you edit them.",
               "trial": 0.55, "trusted": None, "price": lambda: settings.prices.llm_per_call},
}
SHARE = {"watching": 0.0, "trial": 0.5, "trusted": 1.0}  # how often the apprentice answers
AUDIT = {"trial": 0.5, "trusted": 0.15}                 # how often the teacher checks its answer
STAGES = ("watching", "trial", "trusted")

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caitlygen-apprentice")
_rng = random.Random()


# ------------------------------------------------------------------ storage
def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(settings.data_dir / "caitlygen.sqlite3", check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


with _conn() as _c:
    _c.execute("""CREATE TABLE IF NOT EXISTS apprentice_examples (
        id INTEGER PRIMARY KEY AUTOINCREMENT, skill TEXT NOT NULL, at REAL NOT NULL,
        key TEXT NOT NULL DEFAULT '', input TEXT NOT NULL, teacher TEXT NOT NULL,
        student TEXT NOT NULL DEFAULT '', score REAL)""")


def _save_example(skill: str, inp: dict, teacher: dict, key: str = "") -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO apprentice_examples (skill, at, key, input, teacher) VALUES (?,?,?,?,?)",
                        (skill, time.time(), key, json.dumps(inp), json.dumps(teacher)))
        return int(cur.lastrowid)


def _score_example(ex_id: int, student: dict, score: float) -> None:
    with _conn() as c:
        c.execute("UPDATE apprentice_examples SET student=?, score=? WHERE id=?", (json.dumps(student), score, ex_id))


def _examples(skill: str, limit: int = 300) -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM apprentice_examples WHERE skill=? ORDER BY at DESC LIMIT ?", (skill, limit)).fetchall()
    return [{**dict(r), "input": json.loads(r["input"]), "teacher": json.loads(r["teacher"])} for r in rows]


def export_jsonl() -> str:
    """Teacher examples as chat-format JSONL, ready for fine-tuning a bigger student later."""
    out = []
    with _conn() as c:
        for r in c.execute("SELECT skill, input, teacher FROM apprentice_examples ORDER BY at"):
            out.append(json.dumps({"skill": r["skill"], "messages": [
                {"role": "user", "content": r["input"]}, {"role": "assistant", "content": r["teacher"]}]}))
    return "\n".join(out) + ("\n" if out else "")


def state() -> dict:
    s = db.get_kv("apprentice") or {}
    for k in SKILLS:
        s.setdefault(k, {"stage": "watching", "enabled": True, "scores": [], "handled": 0, "audits": 0,
                         "saved": 0.0, "edits_student": [], "edits_teacher": []})
    s.setdefault("events", [])
    return s


def _save_state(s: dict) -> None:
    s["events"] = s["events"][:40]
    db.set_kv("apprentice", s)


def set_enabled(skill: str, on: bool) -> None:
    s = state()
    if skill in SKILLS:
        s[skill]["enabled"] = on
        _save_state(s)


def reset(skill: str) -> None:
    s = state()
    if skill in SKILLS:
        s[skill] = {"stage": "watching", "enabled": s[skill]["enabled"], "scores": [], "handled": 0, "audits": 0,
                    "saved": s[skill]["saved"], "edits_student": [], "edits_teacher": []}
        _event(s, skill, "Started learning this again from scratch.")
        _save_state(s)


def _event(s: dict, skill: str, text: str) -> None:
    s["events"].insert(0, {"at": time.time(), "skill": skill, "text": text})


def total_saved() -> float:
    s = state()
    return round(sum(s[k]["saved"] for k in SKILLS), 4)


def _handled(skill: str, by: str) -> None:
    s = state()
    s[skill]["handled"] += 1
    s[skill]["saved"] = round(s[skill]["saved"] + SKILLS[skill]["price"](), 4)
    s[skill].setdefault("by", {}).setdefault(by, 0)
    s[skill]["by"][by] += 1
    _save_state(s)


# ------------------------------------------------------------------ scoring and stages
def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _record_score(skill: str, score: float, audit: bool = False) -> None:
    s = state()
    sk, cfg = s[skill], SKILLS[skill]
    sk["scores"] = (sk["scores"] + [round(score, 3)])[-20:]
    if audit:
        sk["audits"] += 1
    stage, recent = sk["stage"], sk["scores"]
    if stage == "trial":
        sk["trial_rounds"] = sk.get("trial_rounds", 0) + 1
    if stage == "watching" and len(recent) >= 8 and _mean(recent[-8:]) >= cfg["trial"]:
        sk["stage"] = "trial"
        sk["trial_rounds"] = 0
        _event(s, skill, f"Promoted to Trial: it matched the paid model {_mean(recent[-8:]):.0%} of the time. "
                         "It now handles some requests itself, with checks.")
    elif stage == "trial" and cfg.get("trusted") and sk.get("trial_rounds", 0) >= 10 and _mean(recent[-10:]) >= cfg["trusted"]:
        sk["stage"] = "trusted"
        _event(s, skill, f"Promoted to Trusted ({_mean(recent[-10:]):.0%} agreement). It handles this on its own now, "
                         "with occasional spot-checks.")
    elif stage == "trusted" and len(recent) >= 6 and _mean(recent[-6:]) < cfg["trusted"] - 0.1:
        sk["stage"] = "trial"
        _event(s, skill, "Moved back to Trial: recent spot-checks didn't match well enough.")
    elif stage == "trial" and sk.get("trial_rounds", 0) >= 6 and _mean(recent[-6:]) < cfg["trial"] - 0.1:
        sk["stage"] = "watching"
        _event(s, skill, "Moved back to Watching: its answers drifted from the paid model's.")
    _save_state(s)


def _sim(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, (a or "").lower(), (b or "").lower()).ratio()


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", (text or "").lower()))


def _jaccard(a: str, b: str) -> float:
    x, y = _tokens(a), _tokens(b)
    return len(x & y) / len(x | y) if x | y else 1.0


def _segs_score(a: list[dict], b: list[dict]) -> float:
    if not a and not b:
        return 1.0
    n = max(len(a), len(b))
    pairs = [(a[i] if i < len(a) else None, b[i] if i < len(b) else None) for i in range(n)]
    per = []
    for x, y in pairs:
        if x is None or y is None:
            per.append(0.0)
            continue
        same_shot = x.get("visual") == y.get("visual") and (x.get("visual") != "product" or x.get("product_index") == y.get("product_index"))
        fx = sum(x.get(k, d) == y.get(k, d) for k, d in (("transition", "cut"), ("sticker", "none"), ("sfx", "none"))) / 3
        per.append(0.6 * _sim(x.get("say", ""), y.get("say", "")) + 0.25 * same_shot + 0.15 * fx)
    return _mean(per)


def director_agreement(before_plan: dict, teacher: dict, student: dict) -> float:
    t_edit, s_edit = teacher["edit"], student["edit"]
    changed = [k for k in t_edit if t_edit.get(k) != before_plan.get(k) or s_edit.get(k) != before_plan.get(k)]
    edit_score = _mean([float(str(t_edit.get(k)) == str(s_edit.get(k))) for k in changed]) if changed else 1.0
    return round(0.45 * edit_score + 0.45 * _segs_score(teacher["segments"], student["segments"])
                 + 0.10 * float(teacher.get("render_now") == student.get("render_now")), 3)


def learn_agreement(teacher: dict, student: dict) -> float:
    t = [l["text"] for l in teacher.get("lessons", [])]
    s = [l["text"] for l in student.get("lessons", [])]
    if not t and not s:
        return 1.0
    if not t or not s:
        return 0.0
    cover = _mean([max(_sim(x, y) for y in s) for x in t])
    count = 1 - abs(len(t) - len(s)) / max(len(t), len(s))
    return round(0.8 * cover + 0.2 * count, 3)


def script_agreement(teacher: dict, student: dict) -> float:
    a, b = teacher.get("segments", []), student.get("segments", [])
    if not b:
        return 0.0
    count = 1 - abs(len(a) - len(b)) / max(len(a), len(b), 1)
    wa, wb = sum(len(s["say"].split()) for s in a), sum(len(s["say"].split()) for s in b)
    length = 1 - abs(wa - wb) / max(wa, wb, 1)
    shots = 1 - abs(sum(s["visual"] == "product" for s in a) - sum(s["visual"] == "product" for s in b)) / max(len(a), 1)
    hook = float(bool(b) and b[0]["visual"] == "avatar" and len(b[0]["say"].split()) <= 16)
    text = _jaccard(" ".join(s["say"] for s in a), " ".join(s["say"] for s in b))
    return round(0.25 * count + 0.25 * length + 0.15 * shots + 0.15 * hook + 0.2 * min(1.0, text * 2), 3)


# ------------------------------------------------------------------ the local model
_probe = {"at": 0.0, "ok": False, "models": []}


def free_ram_mb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def _day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def hosted_used_today() -> int:
    u = db.get_kv("apprentice_hosted_usage") or {}
    return int(u.get("count", 0)) if u.get("day") == _day() else 0


def _count_hosted_request() -> None:
    db.set_kv("apprentice_hosted_usage", {"day": _day(), "count": hosted_used_today() + 1})


_cool = {"until": 0.0, "why": ""}  # after a "too many requests" answer, rest for a while


def _hosted_status() -> dict:
    used = hosted_used_today()
    base = {"model": MODEL, "free_mb": free_ram_mb(), "backend": "hosted", "used": used, "limit": DAILY_LIMIT}
    if not HOSTED_KEY and "localhost" not in HOSTED_URL and "127.0.0.1" not in HOSTED_URL:
        return {**base, "ok": False, "reason": "Add ASSISTANT_API_KEY (a free OpenRouter key) to .env and restart, so it can use the free model."}
    if not HOSTED_MODELS:
        return {**base, "ok": False, "reason": "No model listed in APPRENTICE_HOSTED_MODELS."}
    if used >= DAILY_LIMIT:
        return {**base, "ok": False, "reason": f"Used today's {DAILY_LIMIT} free requests, so it's resting until tomorrow (UTC). The paid AI covers until then."}
    if time.time() < _cool["until"]:
        mins = max(1, int((_cool["until"] - time.time()) / 60) + 1)
        return {**base, "ok": False, "reason": f"{_cool['why']} Resting for about {mins} min."}
    return {**base, "ok": True, "reason": f"Ready. Free hosted model, {DAILY_LIMIT - used} of {DAILY_LIMIT} requests left today."}


def model_status() -> dict:
    """Is the student usable right now? (the local probe is cached for 30s)"""
    if settings.mock:
        return {"ok": True, "reason": "Test mode: a stand-in apprentice is used.", "model": "test", "free_mb": free_ram_mb(),
                "backend": BACKEND, "used": 0, "limit": DAILY_LIMIT}
    if BACKEND == "hosted":
        return _hosted_status()
    now = time.time()
    if now - _probe["at"] > 30:
        try:
            r = httpx.get(f"{OLLAMA_URL}/api/tags", timeout=1.5)
            _probe.update(ok=r.status_code == 200, models=[m["name"] for m in r.json().get("models", [])])
        except Exception:
            _probe.update(ok=False, models=[])
        _probe["at"] = now
    free = free_ram_mb()
    base = {"model": MODEL, "free_mb": free, "backend": "ollama"}
    if not _probe["ok"]:
        return {**base, "ok": False, "reason": "Ollama isn't running, so only memory is used (no RAM needed)."}
    if not any(m == MODEL or m.split(":")[0] == MODEL and ":" not in MODEL for m in _probe["models"]):
        return {**base, "ok": False, "reason": f"The model {MODEL} isn't downloaded yet (ollama pull {MODEL})."}
    if free < MIN_FREE_MB:
        return {**base, "ok": False, "reason": f"Only {free} MB RAM free; it needs {MIN_FREE_MB} MB, so it's resting."}
    return {**base, "ok": True, "reason": "Ready."}


def recommended_model() -> str:
    total = 0
    try:
        total = int(next(l for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemTotal:")).split()[1]) // 1024
    except (OSError, StopIteration, ValueError):
        pass
    if total >= 6000:
        return "qwen2.5:3b"
    if total >= 3000:
        return "qwen2.5:1.5b"
    return "qwen2.5:0.5b"


def _json_from(text: str) -> str:
    """The JSON object in a model reply: drops <think> reasoning, code fences and chatter around it."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    if "<think>" in text:  # reasoning cut off before it closed
        text = text.split("<think>", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text.strip()


def _ask_hosted(system: str, user: str, schema: type[BaseModel]) -> BaseModel | None:
    headers = {"Content-Type": "application/json"}
    if HOSTED_KEY:
        headers["Authorization"] = f"Bearer {HOSTED_KEY}"
    if "openrouter.ai" in HOSTED_URL:
        headers["X-Title"] = "CaitlyGen apprentice"
    system = (f"{system}\n\nReply with ONLY one JSON object (no markdown, no explanations) that matches this JSON Schema:\n"
              f"{json.dumps(schema.model_json_schema())}")
    from .providers import assistant
    fallback = [m for m in assistant.free_models() if m not in HOSTED_MODELS][:2]  # when listed ones are retired
    for model in HOSTED_MODELS + fallback:
        if hosted_used_today() >= DAILY_LIMIT:
            return None
        _count_hosted_request()
        try:
            r = httpx.post(f"{HOSTED_URL}/chat/completions", headers=headers, timeout=httpx.Timeout(150, connect=15), json={
                "model": model, "temperature": 0.2, "max_tokens": 6000,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        except httpx.HTTPError as e:
            log.info("Hosted apprentice %s unreachable: %s", model, str(e)[:200])
            continue
        if r.status_code == 429:
            _cool.update(until=time.time() + 15 * 60, why="The free model said 'too many requests'.")
            log.info("Hosted apprentice rate-limited: %s", r.text[:200])
            return None
        if r.status_code in (401, 402, 403):
            _cool.update(until=time.time() + 60 * 60, why=f"The free model refused the key ({r.status_code}); check ASSISTANT_API_KEY.")
            log.warning("Hosted apprentice refused (%s): %s", r.status_code, r.text[:200])
            return None
        if r.status_code != 200:  # model retired, overloaded, ...: try the next one
            log.info("Hosted apprentice %s answered %s: %s", model, r.status_code, r.text[:200])
            continue
        try:
            msg = r.json()["choices"][0]["message"]
            return schema.model_validate_json(_json_from(msg.get("content") or ""))
        except (ValidationError, KeyError, IndexError, ValueError, TypeError) as e:
            log.info("Hosted apprentice answer unusable (%s): %s", model, str(e)[:200])
            return None  # don't spend more of the day's budget on this task: the paid answer is used
    return None


def _ask_student(system: str, user: str, schema: type[BaseModel]) -> BaseModel | None:
    if not model_status()["ok"]:
        return None
    if BACKEND == "hosted":
        return _ask_hosted(system, user, schema)
    try:
        r = httpx.post(f"{OLLAMA_URL}/api/chat", timeout=180, json={
            "model": MODEL, "stream": False, "keep_alive": KEEP_ALIVE, "format": schema.model_json_schema(),
            "options": {"temperature": 0.2, "num_ctx": 4096, "num_thread": max(1, (os.cpu_count() or 2) // 2)},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return schema.model_validate_json(r.json()["message"]["content"])
    except (httpx.HTTPError, ValidationError, KeyError, ValueError) as e:
        log.info("Apprentice answer unusable: %s", str(e)[:200])
        return None


def _shots(skill: str, query: str, n: int = 3, cap: int = 1400) -> str:
    """Few-shot: the teacher's most similar past answers, so the small model copies its style."""
    best = sorted(_examples(skill, 200), key=lambda e: _jaccard(query, json.dumps(e["input"])), reverse=True)[:n]
    parts = []
    for e in reversed(best):
        parts.append(f"EXAMPLE INPUT:\n{json.dumps(e['input'])[:cap]}\nEXAMPLE ANSWER:\n{json.dumps(e['teacher'])[:cap]}")
    return "\n\n".join(parts)


def _background(fn: Callable, *args) -> None:
    _pool.submit(_safe, fn, *args)


def _safe(fn: Callable, *args) -> None:
    try:
        fn(*args)
    except Exception:
        log.exception("Apprentice background task failed")


def wait_idle() -> None:
    _pool.submit(lambda: None).result()


def _use_student(skill: str) -> bool:
    sk = state()[skill]
    return sk["enabled"] and _rng.random() < SHARE.get(sk["stage"], 0.0)


def _audit(skill: str) -> bool:
    return _rng.random() < AUDIT.get(state()[skill]["stage"], 0.0)


def _teacher(job_id: str, step: str, price: float, what: str, fn: Callable):
    costs.check(price, what, "anthropic")
    result = fn()
    costs.charge(job_id, step, price)
    return result


# ------------------------------------------------------------------ skill: Director
def _instruction_key(message: str) -> str:
    return " ".join(sorted(_tokens(message)))


def _student_direct(message, brief, segments, plan, labels, playbook) -> llm.DirectorTake | None:
    if settings.mock:
        return llm._mock_direct(message, segments, plan)
    inp = {"instruction": message, "segments": segments, "edit": plan}
    user = (f"{_shots('director', message)}\n\nNOW DO THIS ONE.\nBRIEF: {brief[:600]}\nPRODUCT PHOTOS: {labels}\n"
            f"PLAYBOOK: {playbook[:800]}\nINPUT:\n{json.dumps(inp)}")
    return _ask_student(llm.DIRECTOR_SYSTEM, user, llm.DirectorTake)


def direct(job_id, message, brief, segments, plan, labels, playbook, history) -> tuple[llm.DirectorTake, str]:
    """Returns the Director's take and who produced it: 'teacher', 'apprentice' or 'memory'."""
    sk = state()["director"]
    key = _instruction_key(message)
    # 1. memory: an edit-only instruction the teacher already answered (no RAM, no cost)
    if sk["enabled"]:
        for e in _examples("director", 300):
            t = e["teacher"]
            if e["key"] and _jaccard(key, e["key"]) >= 0.85 and t.get("edit_only"):
                delta = t["delta"]
                if all(k in plan for k in delta):
                    take = llm.DirectorTake(reply=t["reply"], render_now=t["render_now"],
                                            segments=[llm.DirSegment(**_dir_seg(s)) for s in segments],
                                            edit=llm.EditPlan(**{**plan, **delta}))
                    _handled("director", "memory")
                    return take, "memory"
    # 2. the apprentice answers (trial: half the time; trusted: always), with teacher checks
    if _use_student("director"):
        student = _student_direct(message, brief, segments, plan, labels, playbook)
        if student is not None:
            if not _audit("director"):
                _handled("director", "apprentice")
                return student, "apprentice"
            teacher = _teacher(job_id, "director", settings.prices.director_per_call, "Asking the director",
                               lambda: llm.direct(message, brief, segments, plan, labels, playbook, history))
            score = director_agreement(plan, teacher.model_dump(), student.model_dump())
            ex = _remember_director(message, segments, plan, teacher)
            _score_example(ex, student.model_dump(), score)
            _record_score("director", score, audit=True)
            return (student, "apprentice") if score >= SKILLS["director"]["trusted"] else (teacher, "teacher")
    # 3. the teacher answers; the apprentice practises on the same request in the background
    teacher = _teacher(job_id, "director", settings.prices.director_per_call, "Asking the director",
                       lambda: llm.direct(message, brief, segments, plan, labels, playbook, history))
    ex = _remember_director(message, segments, plan, teacher)
    if sk["enabled"]:
        _background(_shadow_director, ex, message, brief, segments, plan, labels, playbook, teacher.model_dump())
    return teacher, "teacher"


def _dir_seg(s: dict) -> dict:
    return {"transition": "cut", "hold": 0.0, "sticker": "none", "sticker_text": "", "sticker_pos": "tr", "sfx": "none",
            **{k: s.get(k) for k in ("visual", "product_index", "say", "transition", "hold", "sticker",
                                     "sticker_text", "sticker_pos", "sfx") if s.get(k) is not None}}


def _remember_director(message, segments, plan, teacher: llm.DirectorTake) -> int:
    t = teacher.model_dump()
    same_script = [(_dir_seg(s)["say"], _dir_seg(s)["visual"]) for s in segments] == \
                  [(s["say"], s["visual"]) for s in t["segments"]]
    delta = {k: v for k, v in t["edit"].items() if plan.get(k) != v}
    t.update(edit_only=bool(same_script and delta), delta=delta)
    return _save_example("director", {"instruction": message, "segments": segments, "edit": plan}, t,
                         key=_instruction_key(message))


def _shadow_director(ex_id, message, brief, segments, plan, labels, playbook, teacher: dict) -> None:
    student = _student_direct(message, brief, segments, plan, labels, playbook)
    if student is None:
        return
    score = director_agreement(plan, teacher, student.model_dump())
    _score_example(ex_id, student.model_dump(), score)
    _record_score("director", score)


# ------------------------------------------------------------------ skill: Learning
def _student_learn(current, fixed, evidence, max_lessons) -> llm.LearnResult | None:
    if settings.mock:
        return llm._mock_learn(current, evidence)
    user = (f"{_shots('learn', evidence, 2)}\n\nNOW DO THIS ONE.\nCURRENT LEARNED LESSONS: {json.dumps(current)[:1500]}\n"
            f"FIXED RULES: {json.dumps(fixed)}\nNEW EVIDENCE:\n{evidence[:2000]}")
    return _ask_student(llm.LEARN_SYSTEM.format(max_lessons=max_lessons), user, llm.LearnResult)


def learn(job_id, current, fixed, evidence, max_lessons) -> tuple[llm.LearnResult, str]:
    sk = state()["learn"]
    inp = {"current": [l.get("text") for l in current], "fixed": fixed, "evidence": evidence}
    if _use_student("learn"):
        student = _student_learn(current, fixed, evidence, max_lessons)
        if student is not None:
            if not _audit("learn"):
                _handled("learn", "apprentice")
                return student, "apprentice"
            teacher = _teacher(job_id, "learn", settings.prices.learn_per_call, "Learning from this video",
                               lambda: llm.learn(current, fixed, evidence, max_lessons))
            score = learn_agreement(teacher.model_dump(), student.model_dump())
            ex = _save_example("learn", inp, teacher.model_dump())
            _score_example(ex, student.model_dump(), score)
            _record_score("learn", score, audit=True)
            return (student, "apprentice") if score >= SKILLS["learn"]["trusted"] else (teacher, "teacher")
    teacher = _teacher(job_id, "learn", settings.prices.learn_per_call, "Learning from this video",
                       lambda: llm.learn(current, fixed, evidence, max_lessons))
    ex = _save_example("learn", inp, teacher.model_dump())
    if sk["enabled"]:
        _background(_shadow_learn, ex, current, fixed, evidence, max_lessons, teacher.model_dump())
    return teacher, "teacher"


def _shadow_learn(ex_id, current, fixed, evidence, max_lessons, teacher: dict) -> None:
    student = _student_learn(current, fixed, evidence, max_lessons)
    if student is not None:
        score = learn_agreement(teacher, student.model_dump())
        _score_example(ex_id, student.model_dump(), score)
        _record_score("learn", score)


# ------------------------------------------------------------------ skill: Script drafts
SCRIPT_STUDENT_NOTE = ("You can't see the photos; use their labels and the brief. Product photo indexes start at 0. "
                      "Return the full script object.")


def _student_script(brief, n_products, labels, target_seconds, notes, playbook) -> llm.Script | None:
    if settings.mock:
        return llm._mock_script(brief, n_products)
    system = llm.SYSTEM.format(words=int(target_seconds * 2.6)) + "\n" + SCRIPT_STUDENT_NOTE
    user = (f"{_shots('script', brief, 2, 1800)}\n\nNOW WRITE THIS ONE.\nTarget length: about {target_seconds} seconds.\n"
            f"Product photos: {json.dumps(labels[:n_products])}\nBrief: {brief[:1200]}\n"
            f"Research notes: {notes[:1200]}\n{playbook[:1200]}")
    out = _ask_student(system, user, llm.Script)
    if out is not None:
        for s in out.segments:
            if s.visual == "product" and not (0 <= s.product_index < n_products):
                s.visual, s.product_index = "avatar", 0
        if not out.segments:
            return None
    return out


def write_script(job_id, brief, products, presenter, target_seconds, notes, labels, playbook) -> tuple[llm.Script, str]:
    sk = state()["script"]
    if _use_student("script"):
        student = _student_script(brief, len(products), labels, target_seconds, notes, playbook)
        if student is not None:
            _handled("script", "apprentice")
            return student, "apprentice"
    teacher = _teacher(job_id, "script", settings.prices.llm_per_call, "Writing the script",
                       lambda: llm.write_script(brief, products, presenter, target_seconds, notes, labels, playbook))
    inp = {"brief": brief, "labels": labels, "target_seconds": target_seconds}
    ex = _save_example("script", inp, teacher.model_dump())
    if sk["enabled"] and sk["stage"] == "watching":
        _background(_shadow_script, ex, brief, len(products), labels, target_seconds, notes, playbook, teacher.model_dump())
    return teacher, "teacher"


def _shadow_script(ex_id, brief, n_products, labels, target_seconds, notes, playbook, teacher: dict) -> None:
    student = _student_script(brief, n_products, labels, target_seconds, notes, playbook)
    if student is not None:
        score = script_agreement(teacher, student.model_dump())
        _score_example(ex_id, student.model_dump(), score)
        _record_score("script", score)


def script_edit_amount(draft: dict, final: dict) -> float:
    """0 = approved as written, 1 = rewritten completely."""
    a = " / ".join(s["say"] for s in draft.get("segments", []))
    b = " / ".join(s["say"] for s in final.get("segments", []))
    return round(1 - _sim(a, b), 3)


def on_script_approved(data: dict) -> None:
    """Scripts graduate on *your* judgement: apprentice drafts must need about as little editing as the teacher's."""
    if data.get("draft_scored") or not data.get("first_draft") or not data.get("script"):
        return
    data["draft_scored"] = True
    amount = script_edit_amount(data["first_draft"], data["script"])
    s = state()
    sk = s["script"]
    key = "edits_student" if data.get("draft_by") == "apprentice" else "edits_teacher"
    sk[key] = (sk[key] + [amount])[-20:]
    st, te = sk["edits_student"], sk["edits_teacher"]
    base = _mean(te[-10:]) if te else 0.3
    if sk["stage"] == "trial" and len(st) >= 6 and _mean(st[-6:]) <= base * 1.25 + 0.05:
        sk["stage"] = "trusted"
        _event(s, "script", f"Promoted to Trusted: you edited its drafts about as much as the paid model's "
                            f"({_mean(st[-6:]):.0%} vs {base:.0%}).")
    elif sk["stage"] == "trusted" and len(st) >= 5 and _mean(st[-5:]) > base * 1.6 + 0.1:
        sk["stage"] = "trial"
        _event(s, "script", "Moved back to Trial: its recent drafts needed noticeably more editing.")
    _save_state(s)


# ------------------------------------------------------------------ skill: research memory
def _image_hash(paths: list[Path]) -> list[str]:
    out = []
    for p in paths[:3]:
        try:
            out.append(hashlib.sha1(Path(p).read_bytes()).hexdigest()[:16])
        except OSError:
            pass
    return out


def research(job_id, brief, products) -> tuple[research_mod.Research, str]:
    hashes = _image_hash(products)
    if state()["research"]["enabled"]:
        month = time.time() - 30 * 86400
        for e in _examples("research", 200):
            if e["at"] < month:
                continue
            same_photo = bool(set(hashes) & set(e["input"].get("images", [])))
            if same_photo or _jaccard(brief, e["input"]["brief"]) >= 0.7:
                t = e["teacher"]
                _handled("research", "memory")
                return research_mod.Research(notes=t["notes"], sources=t["sources"]), "memory"
    costs.check(settings.prices.research_per_call, "Researching the product", "anthropic")
    try:
        found = research_mod.research_product(brief, products)
    finally:  # web searches are billed even when the step fails part-way
        costs.charge(job_id, "research", settings.prices.research_per_call)
    if found.notes:
        _save_example("research", {"brief": brief, "images": hashes}, {"notes": found.notes, "sources": found.sources})
    return found, "teacher"
