"""Cost estimates, the prepaid wallet, and low-balance alerts.

You pay once (e.g. $10 of credit on fal.ai + Anthropic). CaitlyGen keeps its own
wallet of that amount, takes every paid step out of it, blocks anything that
would overdraw it, and emails you as the balance goes down.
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
def ensure_wallet() -> None:
    """First start: load the starting credit (CG_STARTING_CREDIT_USD, default $10)."""
    if not db.has_credits() and settings.starting_credit_usd > 0:
        db.add_credit(settings.starting_credit_usd, "Starting credit")


def balance() -> float:
    return round(db.total_credit() - db.total_spent(), 4)


def credit() -> float:
    return db.total_credit()


def check(amount: float, what: str) -> None:
    if settings.mock:
        return
    if amount > settings.max_job_usd:
        raise BudgetExceeded(f"{what} would cost ~${amount:.2f}, over the per-video cap of ${settings.max_job_usd:.2f}.")
    left = balance()
    if amount > left:
        notify.send("CaitlyGen: out of credit",
                    f"{what} needs ~${amount:.2f} but only ${left:.2f} is left.\n"
                    f"Top up on fal.ai / Anthropic, then record it here: {notify.wallet_link()}")
        raise BudgetExceeded(f"{what} would cost ~${amount:.2f}, but only ${left:.2f} credit is left. Top up to continue.")


def charge(job_id: str, step: str, usd: float) -> None:
    """Take a paid step out of the wallet and send an alert if a threshold was crossed."""
    if settings.mock or usd <= 0:
        return
    before = balance()
    db.record_spend(job_id, step, usd)
    after = balance()
    total = credit()
    if total <= 0:
        return
    for level in ALERT_LEVELS:
        mark = total * level
        if before > mark >= after:
            notify.send(f"CaitlyGen: {int(level * 100)}% of your credit left",
                        f"Your CaitlyGen balance is now ${after:.2f} of ${total:.2f}.\n"
                        f"Spending so far: ${total - after:.2f}. Details: {notify.wallet_link()}")
            break
