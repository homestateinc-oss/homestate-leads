"""Inbound AI sales assistant.

Design: the conversation flow and every sentence the assistant says are deterministic templates,
so it can never promise insurance approval, savings, or a damage finding. Claude (optional) is
used only to *extract* structured answers from the homeowner's free text; when no API key is set,
a rule-based extractor is used instead. Anything technical (condition, price, insurance) is routed
to qualified staff.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from ..address import normalize_email, normalize_phone
from ..config import settings

STEPS = ["service", "address", "roof_age", "gutters", "issue", "preferred_date", "name", "contact", "consent", "done"]


@dataclass
class Conversation:
    step: str = "service"
    service: str | None = None          # roof|gutter|both|unsure
    address_line: str | None = None
    zip: str | None = None
    roof_age_years: int | None = None
    roof_age_known: bool | None = None
    gutter_age_years: int | None = None
    gutter_problem: bool | None = None
    gutter_guards: bool | None = None
    leak: bool | None = None
    storm_damage_suspected: bool | None = None
    preferred_date: str | None = None
    name: str | None = None
    phone: str | None = None
    email: str | None = None
    sms_marketing_consent: bool = False
    escalate: list[str] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, s: str | None) -> "Conversation":
        return cls(**json.loads(s)) if s else cls()


SENSITIVE = {
    "insurance": "insurance",
    "claim": "insurance",
    "adjuster": "insurance",
    "deductible": "insurance",
    "price": "pricing",
    "cost": "pricing",
    "how much": "pricing",
    "estimate": "pricing",
}

PROMPTS = {
    "service": "Thanks for reaching out to {company}! Are you interested in a roof replacement, gutters, or both?",
    "address": "Great. What's the address of the property (street and ZIP)?",
    "roof_age": "Do you know roughly how old the roof is? An estimate is fine, or say \"not sure\".",
    "gutters": ("Now the gutters: roughly how old are they, and have you seen any overflowing, sagging, leaking seams, "
                "clogged downspouts or water pooling near the foundation? Tell us too if you'd like gutter guards quoted."),
    "issue": "Have you noticed any leaks, missing shingles, overflowing gutters, or damage after a recent storm?",
    "issue_gutter": "Have you noticed water getting into the house or basement, or any damage after a recent storm?",
    "preferred_date": "What days or times work best for a free on-site inspection?",
    "name": "Who should our inspector ask for?",
    "contact": "What's the best phone number or email to confirm your appointment?",
    "consent": ("Last question (optional, not required to book): may {company} also text you about offers and "
                "seasonal maintenance? By replying YES you agree that {company} may send you marketing text messages "
                "at the number provided, including by automated means. Consent is not a condition of purchase. "
                "Msg & data rates may apply. Reply STOP to opt out at any time. Reply YES or NO."),
    "done": ("Thank you, {name}! We've received your request for a {service_text} inspection at {address}. "
             "A member of our team will confirm the time with you shortly. "
             "Our inspector will assess the roof and gutters in person; any findings, estimates or insurance "
             "questions are handled by our qualified staff after the inspection."),
}

SENSITIVE_REPLY = {
    "insurance": ("Good question. Insurance coverage is decided by your insurer, so we can't promise approval or coverage. "
                  "Our inspector can document what they find, and our team can walk you through next steps. "),
    "pricing": ("Pricing depends on the roof's size, materials and condition, so our team provides a written estimate "
                "after the free inspection. "),
}


# ---------------- extraction ----------------

def rule_extract(step: str, text: str) -> dict:
    t = text.strip()
    low = t.lower()
    out: dict = {}
    if step == "service":
        roof, gut = "roof" in low, ("gutter" in low or "downspout" in low)
        if "both" in low or (roof and gut):
            out["service"] = "both"
        elif roof:
            out["service"] = "roof"
        elif gut:
            out["service"] = "gutter"
        elif "not sure" in low or "inspect" in low:
            out["service"] = "unsure"
    elif step == "address":
        m = re.search(r"\b(\d{5})(?:-\d{4})?\b\s*$", t) or re.search(r"\b(\d{5})(?:-\d{4})?\b", t)
        if re.match(r"^\s*\d+\s+\w+", t):
            out["address_line"] = re.sub(r",?\s*\b(MD|VA|DC|Maryland|Virginia)\b.*$", "", t[: m.start()] if m else t, flags=re.I).strip(" ,")
            out["zip"] = m.group(1) if m else None
    elif step == "roof_age":
        m = re.search(r"(\d{1,2})\s*(\+|plus)?\s*(years?|yrs?)?", low)
        y = re.search(r"\b(19[5-9]\d|20[0-2]\d)\b", low)
        if y:
            from datetime import date
            out["roof_age_years"], out["roof_age_known"] = date.today().year - int(y.group(1)), True
        elif m:
            out["roof_age_years"], out["roof_age_known"] = int(m.group(1)), True
        elif any(w in low for w in ("not sure", "don't know", "dont know", "no idea", "unsure")):
            out["roof_age_known"] = False
    elif step == "gutters":
        y = re.search(r"\b(19[5-9]\d|20[0-2]\d)\b", low)
        m = re.search(r"\b(\d{1,2})\s*(\+|plus)?\s*(years?|yrs?)\b", low)
        if y:
            from datetime import date
            out["gutter_age_years"] = date.today().year - int(y.group(1))
        elif m:
            out["gutter_age_years"] = int(m.group(1))
        no_problem = re.search(r"\b(no|none|nothing|fine|good)\b", low) and not re.search(r"overflow|sag|leak|clog", low)
        out["gutter_problem"] = False if no_problem else bool(re.search(
            r"overflow|spill|sag|leak|drip|clog|block|pool|puddle|detach|pull(ing)? away|loose|rust|ice dam|fascia|basement|foundation", low))
        if re.search(r"guard|leaf ?filter|screen|cover|helmet", low):
            out["gutter_guards"] = not re.search(r"\b(no|don'?t|not)\b[^.]*guard", low)
    elif step == "issue":
        out["leak"] = bool(re.search(r"\bleak|drip|water (stain|spot)|ceiling", low))
        out["storm_damage_suspected"] = bool(re.search(r"storm|hail|wind|tree|blew|missing shingle", low))
    elif step == "preferred_date":
        if len(t) >= 2:
            out["preferred_date"] = t[:120]
    elif step == "name":
        if 1 < len(t) <= 80:
            out["name"] = t
    elif step == "contact":
        e = re.search(r"[^@\s]+@[^@\s]+\.\w+", t)
        if e:
            out["email"] = normalize_email(e.group(0))
        p = normalize_phone(t)
        if p:
            out["phone"] = p
    elif step == "consent":
        if re.search(r"\b(yes|y|sure|ok)\b", low):
            out["sms_marketing_consent"] = True
        elif re.search(r"\b(no|n|nope)\b", low):
            out["sms_marketing_consent"] = False
    return out


EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "service": {"type": ["string", "null"], "enum": ["roof", "gutter", "both", "unsure", None]},
        "address_line": {"type": ["string", "null"]},
        "zip": {"type": ["string", "null"]},
        "roof_age_years": {"type": ["integer", "null"]},
        "roof_age_known": {"type": ["boolean", "null"]},
        "gutter_age_years": {"type": ["integer", "null"]},
        "gutter_problem": {"type": ["boolean", "null"]},
        "gutter_guards": {"type": ["boolean", "null"]},
        "leak": {"type": ["boolean", "null"]},
        "storm_damage_suspected": {"type": ["boolean", "null"]},
        "preferred_date": {"type": ["string", "null"]},
        "name": {"type": ["string", "null"]},
        "phone": {"type": ["string", "null"]},
        "email": {"type": ["string", "null"]},
    },
    "required": ["service", "address_line", "zip", "roof_age_years", "roof_age_known", "gutter_age_years",
                 "gutter_problem", "gutter_guards", "leak",
                 "storm_damage_suspected", "preferred_date", "name", "phone", "email"],
    "additionalProperties": False,
}


def ai_extract(step: str, text: str) -> dict:
    """Extract structured fields with Claude. Returns {} on any failure so the rule path takes over."""
    try:
        import anthropic
    except ImportError:
        return {}
    client = anthropic.Anthropic()
    try:
        resp = client.beta.messages.create(
            model=settings().anthropic_model,
            max_tokens=1024,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": EXTRACT_SCHEMA}},
            system=("You extract fields from a homeowner's message to a roofing company's booking assistant. "
                    "Only fill a field when the homeowner actually stated it; otherwise null. Never infer roof condition."),
            messages=[{"role": "user", "content": f"Current question topic: {step}\nHomeowner message: {text}"}],
        )
    except anthropic.APIError:
        return {}
    if resp.stop_reason != "end_turn":
        return {}
    raw = next((b.text for b in resp.content if b.type == "text"), "{}")
    data = {k: v for k, v in json.loads(raw).items() if v is not None}
    if "phone" in data:
        data["phone"] = normalize_phone(data["phone"])
    if "email" in data:
        data["email"] = normalize_email(data["email"])
    return {k: v for k, v in data.items() if v is not None}


def extract(step: str, text: str) -> dict:
    out = rule_extract(step, text)
    needed = _step_satisfied_keys(step)
    if settings().ai_enabled and not any(k in out for k in needed):
        out = {**ai_extract(step, text), **out}
    return out


def _step_satisfied_keys(step: str) -> tuple[str, ...]:
    return {"service": ("service",), "address": ("address_line",), "roof_age": ("roof_age_years", "roof_age_known"),
            "gutters": ("gutter_age_years", "gutter_problem", "gutter_guards"),
            "issue": ("leak", "storm_damage_suspected"), "preferred_date": ("preferred_date",), "name": ("name",),
            "contact": ("phone", "email"), "consent": ("sms_marketing_consent",)}.get(step, ())


# ---------------- dialogue ----------------

def _applies(step: str, c: Conversation) -> bool:
    if step == "roof_age":
        return c.service != "gutter"
    if step == "gutters":
        return c.service != "roof"
    return True


def _next_step(c: Conversation) -> str:
    i = STEPS.index(c.step) + 1
    while not _applies(STEPS[i], c):
        i += 1
    return STEPS[i]


def _render(step: str, c: Conversation) -> str:
    if step == "issue" and c.service == "gutter":
        step = "issue_gutter"
    svc = {"roof": "roof", "gutter": "gutter", "both": "roof and gutter", "unsure": "roof and gutter"}.get(c.service or "", "roof")
    return PROMPTS[step].format(company=settings().company_name, name=c.name or "there", service_text=svc,
                                address=c.address_line or "your property")


def start() -> tuple[Conversation, str]:
    c = Conversation()
    msg = _render("service", c)
    c.transcript.append({"role": "assistant", "text": msg})
    return c, msg


def handle(c: Conversation, text: str) -> tuple[Conversation, str]:
    c.transcript.append({"role": "user", "text": text[:2000]})
    prefix = ""
    low = text.lower()
    for kw, topic in SENSITIVE.items():
        if kw in low and topic not in c.escalate:
            c.escalate.append(topic)
            prefix += SENSITIVE_REPLY[topic]
    if prefix and "?" in text and c.step != "done":
        # A question, not an answer: answer it and ask the current question again.
        reply = prefix + _render(c.step, c)
        c.transcript.append({"role": "assistant", "text": reply})
        return c, reply
    if c.step == "done":
        reply = prefix + "Thanks! Your request is with our team and someone will follow up shortly."
        c.transcript.append({"role": "assistant", "text": reply})
        return c, reply

    zip_only = re.fullmatch(r"\s*(\d{5})(?:-\d{4})?\s*", text)
    if c.step == "address" and c.address_line and not c.zip and zip_only:
        data = {"zip": zip_only.group(1), "address_line": c.address_line}
    else:
        data = extract(c.step, text)
    for k, v in data.items():
        if hasattr(c, k):
            setattr(c, k, v)
    if not any(k in data for k in _step_satisfied_keys(c.step)):
        if c.step in ("roof_age", "gutters", "issue", "preferred_date"):
            pass  # optional answers: move on
        elif c.step == "consent":
            c.sms_marketing_consent = False  # silence is NOT consent
        else:
            reply = prefix + "Sorry, I didn't catch that. " + _render(c.step, c)
            c.transcript.append({"role": "assistant", "text": reply})
            return c, reply
    if c.step == "address" and c.address_line and not c.zip:
        reply = prefix + "Thanks - what's the ZIP code?"
        c.step = "address"
        c.transcript.append({"role": "assistant", "text": reply})
        return c, reply
    c.step = _next_step(c)
    reply = prefix + _render(c.step, c)
    c.transcript.append({"role": "assistant", "text": reply})
    return c, reply


SMS_CONSENT_TEXT = ("By replying YES you agree that {company} may send you marketing text messages at the number provided, "
                    "including by automated means. Consent is not a condition of purchase. Msg & data rates may apply. "
                    "Reply STOP to opt out at any time.")
