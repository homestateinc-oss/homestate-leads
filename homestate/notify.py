"""Team notifications: Slack incoming webhook and/or SMTP email; console log fallback."""
from __future__ import annotations

import logging
import os
import smtplib
from email.message import EmailMessage

import httpx

from .config import settings

log = logging.getLogger("homestate.notify")


def notify_team(text: str, subject: str = "HomeState lead alert") -> None:
    sent = False
    url = settings().slack_webhook_url
    if url:
        try:
            httpx.post(url, json={"text": text}, timeout=10).raise_for_status()
            sent = True
        except httpx.HTTPError as e:
            log.warning("Slack notify failed: %s", e)
    host, to = os.environ.get("SMTP_HOST"), os.environ.get("SALES_TEAM_EMAILS")
    if host and to:
        try:
            msg = EmailMessage()
            msg["Subject"], msg["From"], msg["To"] = subject, os.environ.get("SMTP_USER", "noreply@localhost"), to
            msg.set_content(text)
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=15) as smtp:
                smtp.starttls()
                if os.environ.get("SMTP_USER"):
                    smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
                smtp.send_message(msg)
            sent = True
        except (OSError, smtplib.SMTPException) as e:
            log.warning("Email notify failed: %s", e)
    if not sent:
        log.warning("[notify] %s", text)
