"""Opportunity scoring engine.

Pure functions: given property facts + evidence, return roof/gutter scores (0-100), a
classification, categories, a confidence level, and a factor-by-factor explanation that
cites evidence ids. Guardrails (caps) guarantee that weak signals - house age alone, or an
unverified storm - can never produce a high-confidence lead.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .config import scoring_config

INTENT_KINDS = {"inbound_inquiry", "public_request", "referral", "inspection_finding"}


@dataclass
class Ev:
    id: int | None
    kind: str
    verified: bool = False
    observed_on: date | None = None
    detail: dict = field(default_factory=dict)
    summary: str = ""


@dataclass
class Facts:
    year_built: int | None = None
    property_class: str = "unknown"
    occupancy: str = "unknown"
    sqft: int | None = None
    last_sale_date: date | None = None
    last_roof_permit: date | None = None
    last_gutter_permit: date | None = None
    permits_checked: bool = False
    evidence: list[Ev] = field(default_factory=list)


@dataclass
class Factor:
    factor: str
    points: float
    max: int
    reason: str
    evidence: list[int | None] = field(default_factory=list)
    verified: bool = False

    def as_dict(self):
        return {"factor": self.factor, "points": round(self.points, 1), "max": self.max,
                "reason": self.reason, "evidence": [e for e in self.evidence if e is not None],
                "verified": self.verified}


@dataclass
class ServiceScore:
    score: int
    raw: float
    factors: list[Factor]
    caps: list[str]
    has_intent: bool
    has_verified_storm: bool


@dataclass
class ScoreResult:
    roof: ServiceScore
    gutter: ServiceScore
    score: int
    classification: str
    categories: list[str]
    confidence: str

    def explanation(self) -> dict:
        return {
            "roof": {"score": self.roof.score, "factors": [f.as_dict() for f in self.roof.factors], "caps": self.roof.caps},
            "gutter": {"score": self.gutter.score, "factors": [f.as_dict() for f in self.gutter.factors], "caps": self.gutter.caps},
            "confidence": self.confidence,
            "disclaimer": "Scores estimate likelihood of need from available records. They are not inspection findings.",
        }


def _years_between(d: date, today: date) -> float:
    return (today - d).days / 365.25


def _ramp(value: float, start: float, full: float) -> float:
    if value <= start:
        return 0.0
    return min(1.0, (value - start) / max(1e-9, full - start))


def classify(score: int) -> str:
    for c in scoring_config()["classes"]:
        if score >= c["min"]:
            return c["label"]
    return "Low priority"


def _age_factor(cfg: dict, facts: Facts, today: date, permit: date | None, label: str) -> tuple[Factor, Factor | None, bool]:
    """Returns (age factor, recent-replacement penalty factor or None, age_is_verified)."""
    mx = cfg["max_points"]["age"]
    if permit:
        age = _years_between(permit, today)
        pts = mx * _ramp(age, cfg["age_starts_at"], cfg["age_full_points_at"])
        f = Factor("age", pts, mx, f"{label} permit on record {permit.isoformat()} (~{age:.0f} yrs old)", verified=True)
        penalty = None
        if age < cfg["recent_replacement_years"]:
            penalty = Factor("recent_replacement", -cfg["recent_replacement_penalty"], 0,
                             f"{label} replaced ~{age:.0f} yrs ago per permit; unlikely to need replacement", verified=True)
        return f, penalty, True
    if facts.year_built:
        age = today.year - facts.year_built
        disc = cfg["inferred_age_discount_permits_checked"] if facts.permits_checked else cfg["inferred_age_discount"]
        pts = mx * _ramp(age, cfg["age_starts_at"], cfg["age_full_points_at"]) * disc
        why = f"Built {facts.year_built} (~{age} yrs). {label} age inferred from construction year"
        why += "; no replacement permit found" if facts.permits_checked else "; permit history not yet checked"
        return Factor("age", pts, mx, why + " (unverified)."), None, False
    return Factor("age", 0, mx, "Construction year unknown."), None, False


def _storm_factor(mx: int, facts: Facts, today: date, cfg: dict) -> tuple[Factor, bool, bool]:
    best, best_ev, verified_any, unverified_any = 0.0, None, False, False
    lookback = cfg["lookback_days"]
    for e in facts.evidence:
        if e.kind not in ("storm_verified", "storm_unverified") or not e.observed_on:
            continue
        if (today - e.observed_on).days > lookback:
            continue
        d = e.detail or {}
        strength = 0.0
        if d.get("event_type") == "hail" and d.get("magnitude"):
            strength = 1.0 if d["magnitude"] >= 1.75 else 0.75 if d["magnitude"] >= cfg["verified_hail_inches"] else 0.3
        elif d.get("event_type") in ("wind", "tornado"):
            mag = d.get("magnitude") or 0
            strength = 1.0 if d["event_type"] == "tornado" or mag >= 75 else 0.6 if mag >= cfg["verified_wind_mph"] else 0.3
        else:
            strength = 0.4
        if e.kind == "storm_verified" and e.verified:
            verified_any = True
        else:
            strength *= cfg["unverified_discount"]
            unverified_any = True
        if strength > best:
            best, best_ev = strength, e
    if not best_ev:
        return Factor("storm", 0, mx, "No storm reports near this property in the lookback window."), False, False
    v = best_ev.kind == "storm_verified" and best_ev.verified
    reason = best_ev.summary + (" (verified storm report - property damage NOT verified)" if v
                                else " (unverified: warning area only)")
    return Factor("storm", mx * best, mx, reason, [best_ev.id], verified=v), verified_any, unverified_any


def _intent_factor(mx: int, facts: Facts, service: str) -> Factor:
    best, best_ev, why = 0.0, None, ""
    for e in facts.evidence:
        if e.kind not in INTENT_KINDS:
            continue
        svc = (e.detail or {}).get("service", "both")
        match = svc in (service, "both", "unsure")
        if e.kind == "inbound_inquiry":
            s = 1.0 if match else 0.25
        elif e.kind == "referral":
            s = 0.75 if match else 0.2
        elif e.kind == "public_request":
            s = (0.65 if match else 0.15) * (1.0 if e.verified else 0.8)
        else:  # inspection_finding entered by qualified staff
            cond = (e.detail or {}).get(f"{service}_condition")
            s = {"failing": 1.0, "poor": 0.85, "fair": 0.4, "good": 0.0}.get(cond, 0.0)
        if s > best:
            best, best_ev = s, e
            why = e.summary or e.kind
    if not best_ev:
        return Factor("intent", 0, mx, "No active homeowner inquiry or request on record.")
    f = Factor("intent", mx * best, mx, why, [best_ev.id], verified=best_ev.verified)
    f.kind = best_ev.kind  # type: ignore[attr-defined]
    f.matched = best >= 0.5  # type: ignore[attr-defined]
    f.detail = best_ev.detail or {}  # type: ignore[attr-defined]
    return f


def _fit_factor(mx: int, facts: Facts) -> Factor:
    pts, why = 0.0, []
    if facts.property_class == "single_family":
        pts += 6; why.append("single-family detached")
    elif facts.property_class == "townhouse":
        pts += 4; why.append("townhouse")
    elif facts.property_class in ("condo", "multi_family"):
        pts += 1; why.append(facts.property_class.replace("_", " ") + " (HOA/association may control roof)")
    if facts.occupancy == "owner_occupied":
        pts += 3; why.append("owner-occupied per public record")
    elif facts.occupancy == "rental":
        pts += 2; why.append("rental/investment (owner maintains)")
    if facts.sqft and facts.sqft >= 1500:
        pts += 1; why.append(f"{facts.sqft:,} sq ft")
    return Factor("property_fit", min(pts, mx), mx, ", ".join(why) or "Property characteristics unknown.")


def _life_event_factor(mx: int, facts: Facts, today: date) -> Factor:
    if facts.last_sale_date:
        yrs = _years_between(facts.last_sale_date, today)
        if yrs <= 1.5:
            return Factor("life_event", mx, mx, f"Purchased {facts.last_sale_date.isoformat()} (new homeowner)", verified=True)
        if yrs <= 3:
            return Factor("life_event", mx * 0.4, mx, f"Purchased {facts.last_sale_date.isoformat()}", verified=True)
    return Factor("life_event", 0, mx, "No recent sale on record.")


def _apply_caps(cfg_caps: dict, raw: float, has_intent: bool, has_verified_storm: bool,
                corroborated: bool, unverified_storm: bool) -> tuple[int, list[str]]:
    score = max(0.0, min(100.0, raw))
    caps = []
    if not has_intent and not has_verified_storm:
        limit = cfg_caps["no_intent_no_verified_storm"] if corroborated else (
            cfg_caps["unverified_storm_only"] if unverified_storm else cfg_caps["age_only"])
        if score > limit:
            caps.append(f"Capped at {limit}: no active inquiry or verified storm"
                        + ("" if corroborated else " and no corroborating record (age/unverified signals only)"))
            score = limit
    if cfg_caps.get("strong_requires_intent_for_90") and not has_intent and score > 89:
        caps.append("Capped at 89: 90+ requires an active homeowner inquiry or staff inspection finding")
        score = 89
    return int(round(score)), caps


def _score_service(service: str, facts: Facts, today: date, roof_score_for_bundle: int | None = None) -> ServiceScore:
    full = scoring_config()
    cfg = full[service]
    mx = cfg["max_points"]
    permit = facts.last_roof_permit if service == "roof" else facts.last_gutter_permit
    age, penalty, age_verified = _age_factor(cfg, facts, today, permit, service.capitalize())
    storm, verified_storm, unverified_storm = _storm_factor(mx["storm"], facts, today, full["storm"])
    intent = _intent_factor(mx["intent"], facts, service)
    factors = [age, storm, intent, _fit_factor(mx["property_fit"], facts), _life_event_factor(mx["life_event"], facts, today)]
    if service == "roof":
        reno = [e for e in facts.evidence if e.kind == "renovation_permit" and e.observed_on
                and _years_between(e.observed_on, today) <= 3]
        factors.append(Factor("renovation", mx["renovation"] if reno else 0, mx["renovation"],
                              reno[0].summary if reno else "No recent renovation permit.",
                              [reno[0].id] if reno else [], verified=bool(reno)))
    if service == "gutter" and roof_score_for_bundle is not None:
        b = mx["bundle"] * (1.0 if roof_score_for_bundle >= 75 else 0.66 if roof_score_for_bundle >= 60
                            else 0.33 if roof_score_for_bundle >= 40 else 0)
        factors.append(Factor("bundle", b, mx["bundle"], f"Roof opportunity score {roof_score_for_bundle}: gutters usually replaced with the roof"))
    if penalty:
        factors.append(penalty)
    raw = sum(f.points for f in factors)
    has_intent = intent.points >= 0.5 * mx["intent"]
    life_verified = any(f.factor == "life_event" and f.points > 0 for f in factors)
    corroborated = age_verified or life_verified
    score, caps = _apply_caps(full["caps"], raw, has_intent, verified_storm, corroborated, unverified_storm)
    # Active purchase intent outranks property characteristics: a homeowner who asked us for this
    # service is never ranked below the configured floor.
    floors = full.get("intent_floors", {})
    if getattr(intent, "matched", False):
        floor = floors.get(getattr(intent, "kind", ""), 0)
        d = getattr(intent, "detail", {})
        floor += floors.get("reported_problem_bonus", 0) if (d.get("leak") or d.get("storm_damage_suspected")
                                                                 or (service == "gutter" and d.get("gutter_problem"))) else 0
        if score < floor:
            caps.append(f"Raised to {floor}: active {intent.kind.replace('_', ' ')} for this service")  # type: ignore[attr-defined]
            score = min(100, floor)
    return ServiceScore(score, raw, factors, caps, has_intent, verified_storm)


def score_property(facts: Facts, today: date | None = None) -> ScoreResult:
    today = today or date.today()
    roof = _score_service("roof", facts, today)
    gutter = _score_service("gutter", facts, today, roof_score_for_bundle=roof.score)
    score = max(roof.score, gutter.score)

    cats: list[str] = []
    if roof.score >= 60 and gutter.score >= 60:
        cats.append("Potential roof and gutter replacement")
    elif roof.score >= 60:
        cats.append("Potential roof replacement")
    elif gutter.score >= 60:
        cats.append("Potential gutter replacement")
    if any(e.kind == "storm_verified" for e in facts.evidence):
        cats.append("Storm-related inspection opportunity")
    for e in facts.evidence:
        if e.kind in ("inbound_inquiry", "public_request", "referral"):
            svc = (e.detail or {}).get("service", "both")
            if svc in ("roof", "both", "unsure") and "Active roofing inquiry" not in cats:
                cats.append("Active roofing inquiry")
            if svc in ("gutter", "both") and "Active gutter inquiry" not in cats:
                cats.append("Active gutter inquiry")
    if facts.last_sale_date and _years_between(facts.last_sale_date, today) <= 1.5:
        cats.append("New homeowner opportunity")
    if not any(e.kind == "inspection_finding" for e in facts.evidence):
        cats.append("Unknown condition / requires inspection")

    intent = roof.has_intent or gutter.has_intent
    storm = roof.has_verified_storm
    verified_age = facts.last_roof_permit is not None or facts.permits_checked
    if intent and (verified_age or storm):
        confidence = "high"
    elif intent or storm or facts.last_roof_permit:
        confidence = "medium"
    else:
        confidence = "low"
    return ScoreResult(roof, gutter, score, classify(score), cats, confidence)
