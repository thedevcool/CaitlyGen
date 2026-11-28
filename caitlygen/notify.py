"""Email notifications over plain SMTP (a Gmail app password works, and costs nothing)."""
from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from .config import settings

log = logging.getLogger("caitlygen.notify")


def send(subject: str, body: str) -> bool:
    if not (settings.notify_email and settings.smtp_user and settings.smtp_password):
        log.info("Email not configured; would have sent: %s", subject)
        return False
    msg = EmailMessage()
    msg["From"] = settings.smtp_user
    msg["To"] = settings.notify_email
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as s:
            s.starttls()
            s.login(settings.smtp_user, settings.smtp_password)
            s.send_message(msg)
        return True
    except Exception:  # never let email break a finished render
        log.exception("Email failed")
        return False


def wallet_link() -> str:
    return f"{settings.base_url.rstrip('/')}/wallet"


def job_link(job_id: str) -> str:
    return f"{settings.base_url.rstrip('/')}/jobs/{job_id}"
