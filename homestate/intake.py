"""Inbound lead intake (web form, AI assistant, phone log, referral) -> CRM records with consent."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from .address import normalize_email, normalize_phone, zip5
from .db import Consent, Contact, EvidenceKind, Lead, Stage, utcnow
from .leads import add_evidence, move_stage, rescore, upsert_property
from .notify import notify_team

ZIP_PREFIX_COUNTY = {  # coarse ZIP -> county hints; ingestion data overrides this.
    "208": "24031", "209": "24031", "210": "24027", "220": "51059", "221": "51059", "222": "51013",
    "200": "11001", "203": "11001", "207": "24033", "217": "24021", "214": "24003", "211": "24013",
    "201": "51107", "223": "51510",
}
STATE_BY_PREFIX = {"20": "DC", "21": "MD", "22": "VA"}


@dataclass
class Inquiry:
    service: str                 # roof|gutter|both|unsure
    address_line: str
    zip: str
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    message: str | None = None
    preferred_date: str | None = None
    roof_age_years: int | None = None
    gutter_age_years: int | None = None
    gutter_problem: bool | None = None
    gutter_guards: bool | None = None
    leak: bool | None = None
    storm_damage_suspected: bool | None = None
    source: str = "inbound_form"   # inbound_form|ai_agent|phone_inbound|referral
    campaign: str | None = None
    sms_marketing_consent: bool = False
    email_marketing_consent: bool = False
    consent_text_sms: str | None = None
    consent_text_email: str | None = None
    capture_url: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    referred_by: str | None = None


def _guess_state(z: str) -> str | None:
    if z.startswith("20") and z[:3] in ("206", "207", "208", "209"):
        return "MD"
    if z.startswith("20") and z[:3] in ("201", "220", "221", "222", "223"):
        return "VA"
    return STATE_BY_PREFIX.get(z[:2])


def create_inbound_lead(s: Session, q: Inquiry) -> Lead:
    z = zip5(q.zip) or ""
    prop, _ = upsert_property(s, {"address_line": q.address_line, "zip": z,
                                  "county_fips": ZIP_PREFIX_COUNTY.get(z[:3]), "state": _guess_state(z)})
    details = {"service": q.service, "roof_age_years": q.roof_age_years,
               "gutter_age_years": q.gutter_age_years, "gutter_problem": q.gutter_problem,
               "gutter_guards": q.gutter_guards, "leak": q.leak,
               "storm_damage_suspected": q.storm_damage_suspected, "preferred_date": q.preferred_date,
               "message": (q.message or "")[:1000]}
    kind = EvidenceKind.referral if q.source == "referral" else EvidenceKind.inbound_inquiry
    now = utcnow()
    add_evidence(s, prop, kind=kind,
                 summary=f"Homeowner asked to speak with us about {q.service} via {q.source}"
                         + (f"; reports a leak" if q.leak else "") + (f"; suspects storm damage" if q.storm_damage_suspected else "")
                         + ("; reports a gutter problem" if q.gutter_problem else "")
                         + ("; wants gutter guards quoted" if q.gutter_guards else ""),
                 source_name=q.source, source_ref=f"{q.source}:{now.isoformat()}", source_url=q.capture_url,
                 observed_on=now.date(), verified=True, confidence=1.0, detail=details)
    lead = rescore(s, prop, source=q.source)
    lead.source = q.source if lead.source == "discovery" else lead.source
    lead.campaign = q.campaign or lead.campaign
    lead.last_verified_at = now
    contact = Contact(lead=lead, name=q.name, phone=normalize_phone(q.phone), email=normalize_email(q.email),
                      source=q.source, source_detail=q.capture_url or q.referred_by)
    s.add(contact)
    s.flush()
    # Transactional permission: the person asked us to contact them about this request.
    for ch, val in (("phone", contact.phone), ("sms", contact.phone), ("email", contact.email)):
        if val:
            s.add(Consent(contact=contact, channel=ch, purpose="transactional", consent_type="express",
                          disclosure_text="Homeowner asked to speak with us and provided this contact to be reached about their request.",
                          capture_source=q.capture_url or q.source, ip_address=q.ip, user_agent=q.user_agent))
    if q.sms_marketing_consent and contact.phone and q.consent_text_sms:
        s.add(Consent(contact=contact, channel="sms", purpose="marketing", consent_type="express_written",
                      disclosure_text=q.consent_text_sms, capture_source=q.capture_url or q.source,
                      ip_address=q.ip, user_agent=q.user_agent))
    if q.email_marketing_consent and contact.email and q.consent_text_email:
        s.add(Consent(contact=contact, channel="email", purpose="marketing", consent_type="express",
                      disclosure_text=q.consent_text_email, capture_source=q.capture_url or q.source,
                      ip_address=q.ip, user_agent=q.user_agent))
    for st in (Stage.validated, Stage.permission_verified, Stage.interested):
        if lead.stage not in (Stage.inspection_scheduled, Stage.won, Stage.do_not_contact):
            move_stage(s, lead, st, by=q.source, note="inbound request")
    if q.preferred_date:
        lead.notes = ((lead.notes or "") + f"\nPreferred inspection time: {q.preferred_date}").strip()
    s.commit()
    notify_team(f"New inbound {q.service} request {lead.code} (score {lead.score}) - "
                f"{prop.address_line} {prop.zip}. Preferred: {q.preferred_date or 'n/a'}")
    return lead
