"""Contact-permission gate. Every outbound action must pass `check_contact` first.

This encodes conservative operating policy, not legal advice. Counsel should confirm the rules
(TCPA, TSR/National DNC, CAN-SPAM, Maryland Stop the Spam Calls Act, Virginia Telephone Privacy
Protection Act, DC rules) before any phone/SMS marketing is switched on.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .address import normalize_email, normalize_phone
from .config import settings, territories_config
from .db import Campaign, Consent, Contact, ContactAttempt, Lead, Stage, Suppression, utcnow

TZ = ZoneInfo("America/New_York")
CHANNELS = ("phone", "sms", "email", "mail", "canvass")


@dataclass
class Decision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    requirements: list[str] = field(default_factory=list)  # things the sender must include/do


def _suppressed(s: Session, channel: str, value: str | None) -> Suppression | None:
    if not value:
        return None
    chans = [channel, "all"] + (["phone", "sms"] if channel in ("phone", "sms") else [])
    return s.scalar(select(Suppression).where(Suppression.value == value, Suppression.channel.in_(chans)))


def _active_consent(contact: Contact, channel: str, purpose: str) -> Consent | None:
    for c in contact.consents:
        if c.channel == channel and c.revoked_at is None and (c.purpose == purpose or c.purpose == "marketing"):
            return c
    return None


def calling_window(state: str | None) -> dict:
    rules = territories_config()["calling_rules"]
    return rules.get(state or "", rules["default"])


def check_contact(s: Session, lead: Lead, contact: Contact | None, channel: str, purpose: str = "marketing",
                  now: datetime | None = None, campaign: Campaign | None = None) -> Decision:
    """purpose: 'marketing' (promotional) or 'transactional' (reply to the person's own request,
    appointment confirmation, estimate follow-up they asked for)."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    d = Decision(True)
    prop = lead.property

    if channel not in CHANNELS:
        return Decision(False, [f"Unknown channel {channel}"])
    if lead.stage == Stage.do_not_contact:
        return Decision(False, ["Lead is in 'Do not contact' stage"])
    if campaign is not None and purpose == "marketing" and campaign.status not in ("approved", "active"):
        d.allowed = False
        d.reasons.append(f"Campaign '{campaign.name}' is {campaign.status}; a person must approve it first")

    if channel in ("mail", "canvass"):
        if _suppressed(s, "mail" if channel == "mail" else "canvass", prop.address_key) or _suppressed(s, "all", prop.address_key):
            d.allowed = False
            d.reasons.append("Address is on the internal do-not-mail/do-not-knock list")
        if channel == "canvass":
            verified = territories_config().get("canvassing_license_verified") or {}
            if not verified.get(prop.county_fips):
                d.allowed = False
                d.reasons.append("Local solicitation/peddler license check not recorded for this jurisdiction")
            d.requirements.append("Respect 'No Soliciting' signs; leave immediately when asked; log the visit")
        if channel == "mail":
            d.requirements.append("Include company name, return address and a way to opt out of future mail")
        return d

    if contact is None:
        return Decision(False, ["No contact record obtained through an authorized source"])

    value = normalize_phone(contact.phone) if channel in ("phone", "sms") else normalize_email(contact.email)
    if not value:
        return Decision(False, [f"No valid {channel} value on contact"])
    sup = _suppressed(s, channel, value)
    if sup:
        return Decision(False, [f"{channel} value suppressed ({sup.reason})"])

    consent = _active_consent(contact, channel, purpose)
    if channel in ("phone", "sms"):
        if purpose == "marketing":
            if not consent or consent.consent_type != "express_written":
                d.allowed = False
                d.reasons.append("Marketing calls/texts require documented prior express written consent")
            d.requirements += ["Identify the company at the start", "Honor opt-out immediately (STOP / verbal)"]
        else:
            if not consent and lead.source not in ("inbound_form", "ai_agent", "phone_inbound"):
                d.allowed = False
                d.reasons.append("Transactional contact requires the person to have initiated the request")
        rule = calling_window(prop.state)
        if not (rule["start_hour"] <= now.hour < rule["end_hour"]):
            d.allowed = False
            d.reasons.append(f"Outside permitted hours {rule['start_hour']}:00-{rule['end_hour']}:00 ({prop.state or 'default'})")
        since = utcnow() - timedelta(hours=24)
        n = s.scalar(select(func.count()).select_from(ContactAttempt).where(
            ContactAttempt.lead_id == lead.id, ContactAttempt.channel.in_(["phone", "sms"]),
            ContactAttempt.allowed.is_(True), ContactAttempt.at >= since)) or 0
        if n >= rule["max_attempts_per_24h"]:
            d.allowed = False
            d.reasons.append(f"Frequency cap reached ({n} attempts in 24h)")
    elif channel == "email":
        if purpose == "marketing" and not consent:
            # CAN-SPAM itself is opt-out, but company policy is opt-in for marketing email.
            d.allowed = False
            d.reasons.append("Policy: marketing email requires opt-in consent or an existing customer relationship")
        cfg = settings()
        if purpose == "marketing" and not cfg.company_postal_address:
            d.allowed = False
            d.reasons.append("COMPANY_POSTAL_ADDRESS not configured (CAN-SPAM requires it)")
        d.requirements += ["Accurate From/Subject lines", "Physical postal address in footer",
                           "Working one-click unsubscribe honored within 10 business days (we honor immediately)"]
    if d.allowed:
        d.reasons.append("All checks passed")
    return d


def record_attempt(s: Session, lead: Lead, channel: str, purpose: str, decision: Decision, by: str = "system",
                   outcome: str | None = None) -> ContactAttempt:
    a = ContactAttempt(lead_id=lead.id, channel=channel, purpose=purpose, allowed=decision.allowed,
                       decision_reasons=decision.reasons, outcome=outcome, by=by)
    s.add(a)
    s.flush()
    return a


def opt_out(s: Session, channel: str, value: str, reason: str = "opt_out", note: str | None = None) -> Suppression:
    """Suppress a phone/email/address and revoke matching consents."""
    norm = normalize_phone(value) if channel in ("phone", "sms") else normalize_email(value) if channel == "email" else value
    norm = norm or value
    existing = s.scalar(select(Suppression).where(Suppression.channel == channel, Suppression.value == norm))
    if existing:
        return existing
    sup = Suppression(channel=channel, value=norm, reason=reason, note=note)
    s.add(sup)
    if channel in ("phone", "sms", "email"):
        for c in s.scalars(select(Contact)).all():
            cv = normalize_email(c.email) if channel == "email" else normalize_phone(c.phone)
            if cv != norm:
                continue
            # A phone opt-out covers both calls and texts.
            revoke = ("email",) if channel == "email" else ("phone", "sms")
            for cons in c.consents:
                if cons.channel in revoke and cons.revoked_at is None:
                    cons.revoked_at, cons.revoked_via = utcnow(), reason
    s.flush()
    return sup


FORBIDDEN_CLAIMS = [
    "guaranteed insurance", "insurance will pay", "insurance will cover", "guarantee approval",
    "your roof is damaged", "your roof has damage", "we found damage", "free roof", "no cost to you",
    "guaranteed savings", "we guarantee coverage", "deductible waived", "waive your deductible",
]


def lint_copy(text: str) -> list[str]:
    """Flag marketing or agent copy that makes claims the business must not make."""
    low = text.lower()
    return [p for p in FORBIDDEN_CLAIMS if p in low]
