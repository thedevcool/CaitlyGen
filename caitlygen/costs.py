"""Cost estimates, the prepaid wallet, and low-balance alerts.

You prepay two providers, so the wallet has two pots:
  fal        fal.ai: voice, lip-sync, photo animation, images, music, cut-outs, voice notes
  anthropic  Anthropic: scripts, online research, the Director, learning updates
Every paid step comes out of the pot that pays for it, anything that would overdraw that pot
is blocked, and you get an email as each pot runs down (50%, 25%, 10%).

A pot you haven't set a balance for yet (e.g. Anthropic on an older install) is counted but
not enforced, and the Credit page asks you to set it.
"""
from __future__ import annotations

import logging

from . import db, notify
from .config import settings

log = logging.getLogger("caitlygen.costs")
WORDS_PER_SECOND = 2.6  # typical casual UGC delivery
ALERT_LEVELS = (0.50, 0.25, 0.10)  # email when the balance drops below these shares of your credit


class BudgetExceeded(RuntimeError):
    pass


def speech_seconds(text: str) -> float:
    return max(1.0, len(text.split()) / WORDS_PER_SECOND)


def lipsync_cost(seconds: float, mode: str) -> float:
    p = settings.prices
    if mode == "video":
        return p.lipsync_flat_upto_40s + max(0.0, seconds - 40) * p.lipsync_per_sec_over_40
    return seconds * p.photo_avatar_per_sec


def tts_cost(chars: int) -> float:
    return chars / 1000 * settings.prices.tts_per_1k_chars


def estimate_render(script: dict, mode: str) -> dict[str, float]:
    """Estimate the render cost for an approved script (LLM cost already spent)."""
    segments = script.get("segments", [])
    all_text = " ".join(s["say"] for s in segments)
    talk_seconds = sum(speech_seconds(s["say"]) for s in segments if s["visual"] == "avatar")
    parts = {
        "voice": tts_cost(len(all_text)),
        "avatar": lipsync_cost(talk_seconds, mode),
        "edit": 0.0,  # ffmpeg, runs locally for free
    }
    parts["total"] = round(sum(parts.values()), 3)
    return parts


# ------------------------------------------------------------------ wallet
POTS = {"fal": "fal.ai", "anthropic": "Anthropic"}
ANTHROPIC_STEPS = {"script", "research", "learn", "director", "captions", "assistant"}


def pot_of(step: str) -> str:
    return "anthropic" if step in ANTHROPIC_STEPS else "fal"


def ensure_wallet() -> None:
    """First start: load the starting credit for each pot.

    CG_STARTING_CREDIT_FAL / CG_STARTING_CREDIT_ANTHROPIC; without them, CG_STARTING_CREDIT_USD
    (default $10) goes to fal.ai, which is the pot that limits how many videos you can make.
    """
    if db.has_credits():
        return
    fal = settings.starting_credit_fal if settings.starting_credit_fal is not None else settings.starting_credit_usd
    if fal > 0:
        db.add_credit(fal, "Starting credit", "fal")
    if settings.starting_credit_anthropic:
        db.add_credit(settings.starting_credit_anthropic, "Starting credit", "anthropic")


def tracked(pot: str) -> bool:
    return db.has_credits(pot)


def pot_balance(pot: str) -> float:
    return round(db.total_credit(pot) - db.total_spent(pot), 4)


def pot_credit(pot: str) -> float:
    return db.total_credit(pot)


def summary() -> list[dict]:
    out = []
    for key, label in POTS.items():
        total, left = pot_credit(key), pot_balance(key)
        out.append({"key": key, "label": label, "tracked": tracked(key), "credit": total, "remaining": left,
                    "spent": round(db.total_spent(key), 4),
                    "share": max(0.0, min(1.0, left / total)) if total > 0 else 0.0})
    return out


def _counted() -> list[dict]:
    """The pots with a balance set (or fal.ai alone, before anything is set)."""
    return [p for p in summary() if p["tracked"]] or summary()[:1]


def balance() -> float:
    """What the top bar shows: everything left across both pots."""
    return round(sum(p["remaining"] for p in _counted()), 4)


def credit() -> float:
    return round(sum(p["credit"] for p in _counted()), 4)


def low_pots() -> list[str]:
    """Pots under 25% of their credit: the top bar flags them even when the total looks healthy."""
    return [p["label"] for p in summary() if p["tracked"] and p["credit"] > 0 and p["share"] < 0.25]


def balance_text() -> str:
    """Both pots in one line, for emails and the guide chat."""
    parts = []
    for p in summary():
        parts.append(f"{p['label']} ${p['remaining']:.2f} of ${p['credit']:.2f}" if p["tracked"] else f"{p['label']} not set")
    return " · ".join(parts)


def check(amount: float, what: str, pot: str = "fal") -> None:
    if settings.mock:
        return
    if amount > settings.max_job_usd:
        raise BudgetExceeded(f"{what} would cost ~${amount:.2f}, over the per-video cap of ${settings.max_job_usd:.2f}.")
    if not tracked(pot):
        return  # no balance set for this pot yet: counted, not enforced
    left = pot_balance(pot)
    name = POTS.get(pot, pot)
    if amount > left:
        notify.send(f"CaitlyGen: {name} credit used up",
                    f"{what} needs ~${amount:.2f} of {name} credit but only ${left:.2f} is left.\n"
                    f"Top up on {name}, then record it here: {notify.wallet_link()}")
        raise BudgetExceeded(f"{what} would cost ~${amount:.2f}, but only ${left:.2f} of {name} credit is left. "
                             f"Top up on {name} and record it on the Credit page to continue.")


def charge(job_id: str, step: str, usd: float) -> None:
    """Take a paid step out of its pot and send an alert if that pot crossed a threshold."""
    if settings.mock or usd <= 0:
        return
    pot = pot_of(step)
    before = pot_balance(pot)
    db.record_spend(job_id, step, usd, pot)
    after = pot_balance(pot)
    total = pot_credit(pot)
    if total <= 0:
        return
    name = POTS[pot]
    for level in ALERT_LEVELS:
        mark = total * level
        if before > mark >= after:
            notify.send(f"CaitlyGen: {int(level * 100)}% of your {name} credit left",
                        f"Your {name} balance is now ${after:.2f} of ${total:.2f}.\n"
                        f"Spent there so far: ${total - after:.2f}. Details: {notify.wallet_link()}")
            break
