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

# Four questions: what, where, what you have noticed (optional), and who/how to reach you.
STEPS = ["service", "address", "details", "contact", "done"]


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
    "details": ("Anything we should know? For example a leak, storm damage, or roughly how old the roof is. "
                "It's fine to say \"no\"."),
    "details_gutter": ("Anything we should know about the gutters? For example overflowing, sagging, leaking seams, "
                       "about how old they are, or if you'd like gutter guards quoted. It's fine to say \"no\"."),
    "details_both": ("Anything we should know? For example a leak, storm damage, overflowing or sagging gutters, "
                     "roughly how old the roof is, or if you'd like gutter guards quoted. It's fine to say \"no\"."),
    "contact": "Last step: your name and the best phone number or email to confirm a time.",
    "contact_more": "Thanks, {name}. What's the best phone number or email to confirm a time?",
    "done": ("Thank you, {name}! We've received your request for a {service_text} inspection at {address}. "
             "A member of our team will contact you shortly to set a time that works for you. "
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
    elif step == "details":
        out.update(_details(low))
    elif step == "contact":
        e = re.search(r"[^@\s,;]+@[^@\s,;]+\.\w+", t)
        if e:
            out["email"] = normalize_email(e.group(0))
        p = normalize_phone(t)
        if p:
            out["phone"] = p
        rest = re.sub(r"[^@\s,;]+@[^@\s,;]+\.\w+", " ", t)
        rest = re.sub(r"\+?\d[\d\s().-]{6,}\d", " ", rest)
        rest = re.sub(r"\b(my name is|name is|i'?m|this is|it'?s|phone|cell|email|e-mail|call me at|reach me at|at|and|or|is)\b",
                      " ", rest, flags=re.I)
        rest = " ".join(re.sub(r"[^A-Za-z' .-]", " ", rest).split()).strip(" .-")
        if rest and 1 < len(rest) <= 60 and len(rest.split()) <= 4:
            out["name"] = rest.title() if rest.islower() else rest
    return out


def _details(low: str) -> dict:
    """One free-text answer about the home: leaks, storm damage, gutter problems, guards and ages."""
    out: dict = {}
    nothing = re.fullmatch(r"\W*(no|nope|none|nothing|not really|no problems?|all good|fine|n/?a)\W*", low)
    out["leak"] = bool(re.search(r"\bleak|drip|water (stain|spot)|ceiling", low)) and "seam" not in low
    out["storm_damage_suspected"] = bool(re.search(r"storm|hail|wind|tree|blew|missing shingle", low))
    out["gutter_problem"] = False if nothing else bool(re.search(
        r"overflow|spill|sag|leaking seam|seams? leak|clog|block|pool|puddle|detach|pull(ing)? away|loose|ice dam|fascia|"
        r"basement|foundation|downspout", low))
    if re.search(r"guard|leaf ?filter|screen|cover", low):
        out["gutter_guards"] = not re.search(r"\b(no|don'?t|not)\b[^.]*guard", low)
    for m in re.finditer(r"(?:built (?:in )?)?\b(19[5-9]\d|20[0-2]\d)\b|\b(\d{1,2})\s*(?:\+|plus)?\s*(?:years?|yrs?)\b", low):
        from datetime import date
        years = date.today().year - int(m.group(1)) if m.group(1) else int(m.group(2))
        before = low[max(0, m.start() - 30):m.start()]
        after = low[m.end():m.end() + 15]
        g, r = before.rfind("gutter"), before.rfind("roof")
        is_gutter = g > r if (g >= 0 or r >= 0) else ("gutter" in after and "roof" not in after)
        if is_gutter:
            out.setdefault("gutter_age_years", years)
        else:
            out.setdefault("roof_age_years", years)
            out["roof_age_known"] = True
    if re.search(r"not sure|don'?t know|no idea|unsure", low) and "roof_age_years" not in out:
        out["roof_age_known"] = False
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
        "name": {"type": ["string", "null"]},
        "phone": {"type": ["string", "null"]},
        "email": {"type": ["string", "null"]},
    },
    "required": ["service", "address_line", "zip", "roof_age_years", "roof_age_known", "gutter_age_years",
                 "gutter_problem", "gutter_guards", "leak",
                 "storm_damage_suspected", "name", "phone", "email"],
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
    return {"service": ("service",), "address": ("address_line",), "details": (), "contact": ("phone", "email")}.get(step, ())


# ---------------- dialogue ----------------

def _render(step: str, c: Conversation) -> str:
    if step == "details" and c.service in ("gutter", "both"):
        step = f"details_{c.service}"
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
        if c.step == "details":
            pass  # optional answer: move on
        elif c.step == "contact" and c.name:
            reply = prefix + _render("contact_more", c)
            c.transcript.append({"role": "assistant", "text": reply})
            return c, reply
        else:
            reply = prefix + "Sorry, I didn't catch that. " + _render(c.step, c)
            c.transcript.append({"role": "assistant", "text": reply})
            return c, reply
    if c.step == "address" and c.address_line and not c.zip:
        reply = prefix + "Thanks - what's the ZIP code?"
        c.step = "address"
        c.transcript.append({"role": "assistant", "text": reply})
        return c, reply
    c.step = STEPS[STEPS.index(c.step) + 1]
    reply = prefix + _render(c.step, c)
    c.transcript.append({"role": "assistant", "text": reply})
    return c, reply


SMS_CONSENT_TEXT = ("By replying YES you agree that {company} may send you marketing text messages at the number provided, "
                    "including by automated means. Consent is not a condition of purchase. Msg & data rates may apply. "
                    "Reply STOP to opt out at any time.")
