"""Marketing engine: campaign drafts (always status=draft until a person approves), keyword plans,
ad copy, direct-mail lists, neighborhood plans and storm-event reports."""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .compliance import check_contact, lint_copy
from .config import county_name, settings, territories_config
from .db import Campaign, Contact, Lead, Property, Stage, StormEvent, TractStat, utcnow
from .seo import slugify

KEYWORDS = {
    "roof": ["roof replacement {area}", "roofing contractor {area}", "roofing company {area}", "new roof cost {area}",
             "roof replacement near me", "architectural shingle roof replacement", "roof replacement estimate",
             "residential roofer {area}", "roof leak repair {area}"],
    "gutter": ["gutter replacement {area}", "seamless gutters {area}", "gutter installation {area}",
               "gutter guards {area}", "leaf guard gutters {area}", "copper gutters {area}", "downspout replacement",
               "gutter installation near me"],
    "storm": ["storm damage roof inspection {area}", "hail damage roof inspection", "wind damage roof repair {area}",
              "roof inspection after storm"],
}
NEGATIVES = ["jobs", "salary", "career", "diy", "how to", "commercial", "flat roof", "metal building", "rv", "shed",
             "home depot", "lowes", "free roof", "grant"]

AD_COPY = {
    "roof": {"headlines": ["{area} Roof Replacement", "Free Roof Inspection", "Licensed & Insured Roofers",
                           "Architectural Shingle Roofs", "Written Estimates, No Pressure"],
             "descriptions": ["Local {area} roofing team. Complete tear-off and replacement. Book a free inspection.",
                              "Aging roof? Get an honest inspection and a written estimate from licensed pros."]},
    "gutter": {"headlines": ["Seamless Gutters in {area}", "Gutter Guards Installed", "Free Gutter Estimate",
                             "Oversized & Copper Gutters", "Protect Your Fascia"],
               "descriptions": ["Custom seamless aluminum and copper gutters for {area} homes. Free on-site estimate.",
                                "Replace leaking, sagging gutters. Gutter guards and downspout upgrades available."]},
    "storm": {"headlines": ["Storm Inspection in {area}", "Free Post-Storm Roof Check", "Hail & Wind Inspections"],
              "descriptions": ["Severe weather was reported near {area}. Book a free roof inspection; we document what we find.",
                               "Not every storm damages a roof. Our inspectors check and give you an honest answer."]},
}


REQUIRED_DISCLOSURES = {
    "MD": ["Maryland Home Improvement Commission (MHIC) license number in the ad/landing page"],
    "VA": ["Virginia DPOR contractor license number on landing page and contracts"],
    "DC": ["DC home improvement contractor license (DLCP) on landing page and contracts"],
}


def draft_search_campaigns(s: Session, tiers=(1,)) -> list[Campaign]:
    out = []
    for t in territories_config()["territories"]:
        if t["tier"] not in tiers:
            continue
        area = t["name"].replace(" County", "")
        for svc in ("roof", "gutter"):
            name = f"Search | {t['name']} | {svc.title()}"
            c = s.scalar(select(Campaign).where(Campaign.name == name)) or Campaign(name=name)
            if c.status not in (None, "draft"):
                continue  # never overwrite an approved/active campaign
            copy = {k: [x.format(area=area) for x in v] for k, v in AD_COPY[svc].items()}
            issues = lint_copy(" ".join(sum(copy.values(), [])))
            c.channel, c.service, c.county_fips, c.status = "google_search", svc, t["fips"], "draft"
            c.content = {
                "geo_target": f"{t['name']}, {t['state']} (location presence: people IN the area, not 'interested in')",
                "keywords": {"phrase": [k.format(area=area) for k in KEYWORDS[svc]],
                             "exact": [k.format(area=area) for k in KEYWORDS[svc][:4]]},
                "negatives": NEGATIVES, "ads": copy,
                "landing_page": tracked_url(f"/{'roofing' if svc == 'roof' else 'gutters'}/{slugify(t['name'])}",
                                            "google", "cpc", f"search-{slugify(t['name'])}-{svc}"),
                "lint_issues": issues, "bid_strategy": "Maximize conversions with target CPA after 30 conversions",
                "conversion_actions": ["quote form submit", "AI assistant booking", "calls >= 60s"],
                "required_disclosures": REQUIRED_DISCLOSURES.get(t["state"], []),
            }
            s.add(c)
            out.append(c)
    s.commit()
    return out


def draft_storm_campaign(s: Session, ev_day: date, zips: list[str]) -> Campaign:
    name = f"Storm | {ev_day.isoformat()} | {len(zips)} ZIPs"
    c = s.scalar(select(Campaign).where(Campaign.name == name)) or Campaign(name=name)
    c.channel, c.service, c.status = "meta", "storm", c.status or "draft"
    copy = {k: [x.format(area="your neighborhood") for x in v] for k, v in AD_COPY["storm"].items()}
    c.content = {"zips": zips, "ads": copy, "lint_issues": lint_copy(" ".join(sum(copy.values(), []))),
                 "note": "Meta Special Ad Category rules: housing-related ads may restrict ZIP targeting - "
                         "use radius targeting around storm reports if ZIP targeting is unavailable.",
                 "channels": ["meta", "google_search", "direct_mail"]}
    s.add(c)
    s.commit()
    return c


def approve_campaign(s: Session, campaign_id: int, approver: str) -> Campaign:
    c = s.get(Campaign, campaign_id)
    if c.content.get("lint_issues"):
        raise ValueError(f"Fix prohibited claims first: {c.content['lint_issues']}")
    c.status, c.approved_by, c.approved_at = "approved", approver, utcnow()
    s.commit()
    return c


def export_mailing_list(s: Session, path: Path, min_score: int = 60, county_fips: str | None = None,
                        campaign: Campaign | None = None) -> int:
    """Direct-mail list (addresses only, 'Current Resident' addressing). Applies mail suppression."""
    q = select(Lead).join(Property).where(Lead.score >= min_score)
    if county_fips:
        q = q.where(Property.county_fips == county_fips)
    rows = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lead_id", "recipient", "address", "city", "state", "zip", "score", "category", "offer"])
        for lead in s.scalars(q.order_by(Lead.score.desc())):
            if not check_contact(s, lead, None, "mail", campaign=campaign).allowed:
                continue
            p = lead.property
            cat = lead.categories[0] if lead.categories else ""
            offer = "storm_inspection" if "Storm-related inspection opportunity" in lead.categories else (
                "roof_gutter_bundle" if "both" in cat else "roof" if "roof" in cat.lower() else "gutter")
            w.writerow([lead.code, "Current Resident", p.address_line, p.city or "", p.state or "", p.zip, lead.score, cat, offer])
            rows += 1
    return rows


def neighborhood_plans(s: Session, county_fips: str | None = None, top: int = 15) -> list[dict]:
    """Rank tracts (neighborhoods) by ACS area score blended with discovered lead density."""
    tracts = s.scalars(select(TractStat).where(TractStat.county_fips == county_fips) if county_fips
                       else select(TractStat)).all()
    lead_by_zip = defaultdict(list)
    for lead in s.scalars(select(Lead).where(Lead.score >= 40)):
        lead_by_zip[lead.property.zip].append(lead.score)
    plans = []
    for t in sorted(tracts, key=lambda x: x.area_score or 0, reverse=True)[:top]:
        tactics = ["Targeted direct mail (score >= 60 homes)", "Local SEO page for the neighborhood"]
        if (t.single_family_detached_share or 0) > 0.6:
            tactics.append("Yard signs at completed jobs (with customer permission)")
            tactics.append("Door hangers / canvassing after license check")
        if (t.owner_occupied_rate or 0) > 0.75:
            tactics.append("Referral offer to past customers in the area")
        if t.median_year_built and t.median_year_built < 1995:
            tactics.append("Gutter + roof bundle offer (older housing stock)")
        plans.append({"tract": t.geoid, "name": t.name, "county": county_name(t.county_fips), "area_score": t.area_score,
                      "median_year_built": t.median_year_built, "owner_occupied_rate": t.owner_occupied_rate,
                      "sfd_share": t.single_family_detached_share, "median_home_value": t.median_home_value,
                      "tactics": tactics})
    return plans


def storm_report(s: Session, days: int = 14) -> list[dict]:
    since = date.today() - timedelta(days=days)
    out = []
    for ev in s.scalars(select(StormEvent).where(StormEvent.event_date >= since).order_by(StormEvent.event_date.desc())):
        affected = [e for e in ev_props(s, ev)]
        zips = sorted({p.zip for p in affected if p.zip})
        out.append({
            "date": ev.event_date.isoformat(), "type": ev.event_type, "magnitude": ev.magnitude,
            "location": f"{ev.location}, {ev.county} {ev.state}", "verified": ev.verified, "severe": ev.severe,
            "source": ev.source, "source_url": ev.source_url, "zips": zips, "properties_nearby": len(affected),
            "recommended_territory": f"{len(zips)} ZIPs within 3 mi" if zips else "No tracked properties nearby yet",
            "caution": "Storm report confirms weather, not damage to any specific home.",
        })
    return out


def ev_props(s: Session, ev: StormEvent) -> list[Property]:
    from .db import Evidence
    ids = s.scalars(select(Evidence.property_id).where(Evidence.source_ref == f"{ev.source}:{ev.source_ref}")).all()
    return list(s.scalars(select(Property).where(Property.id.in_(ids)))) if ids else []


# ---------------- tracking links, QR codes, reviews, referrals ----------------

CHANNEL_PRESETS = {  # label -> (utm_source, utm_medium)
    "Google Ads": ("google", "cpc"), "Google Business Profile": ("google", "business_profile"),
    "Facebook / Instagram ads": ("meta", "paid_social"), "Facebook / Nextdoor post": ("social", "organic_social"),
    "Direct mail postcard": ("mailer", "print"), "Door hanger": ("door_hanger", "print"),
    "Yard sign": ("yard_sign", "print"), "Truck wrap": ("truck", "print"), "Email newsletter": ("newsletter", "email"),
}


def tracked_url(path: str, source: str, medium: str, campaign: str, absolute: bool = False) -> str:
    from urllib.parse import urlencode
    q = urlencode({"utm_source": source, "utm_medium": medium, "utm_campaign": campaign})
    return f"{settings().public_base_url if absolute else ''}{path}?{q}"


def campaign_label(utm_source: str | None, utm_medium: str | None, utm_campaign: str | None, fallback: str | None = None) -> str | None:
    """How a visit's campaign is stored on the lead, so Reports > Lead sources can compare channels."""
    parts = [p for p in (utm_source, utm_medium, utm_campaign) if p]
    return "/".join(x[:40] for x in parts) if parts else (fallback or None)


def qr_svg(url: str, scale: int = 6) -> str:
    """QR code as inline SVG for print (yard signs, door hangers, postcards)."""
    import io

    import segno
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=scale, border=2, xmldecl=False, svgns=True)
    return buf.getvalue().decode()


def review_requests(s: Session) -> list[dict]:
    """Finished jobs whose homeowner gave us a phone or email, with a ready-to-send message.
    Nothing is sent automatically: the owner sends it from their own phone or email."""
    cfg = settings()
    out = []
    for lead in s.scalars(select(Lead).where(Lead.stage == Stage.won).order_by(Lead.id.desc()).limit(200)):
        c = s.scalar(select(Contact).where(Contact.lead_id == lead.id))
        if not c or not (c.phone or c.email):
            continue
        first = (c.name or "").split(" ")[0] or "there"
        link = cfg.google_review_url or "[set GOOGLE_REVIEW_URL]"
        msg = (f"Hi {first}, thank you for choosing {cfg.company_name}! If you have a minute, a quick Google review "
               f"helps neighbors find us: {link} - Thank you!")
        out.append({"lead": lead, "contact": c, "message": msg,
                    "referral_link": f"{cfg.public_base_url}/quote?ref={lead.code}"})
    return out


# Seasonal plan for the DC metro (what to push, when). Reviewed yearly by a person.
CALENDAR = [
    ("Jan-Feb", "Ice dams and winter leaks", "Roof repair / inspection search ads; GBP posts on ice-dam warning signs."),
    ("Mar-Apr", "Spring storm season starts", "Storm-inspection readiness: set up storm alert campaigns; mail older-home ZIPs."),
    ("May-Jul", "Peak hail and thunderstorm months", "Run storm campaigns within days of verified reports; roof replacement ads."),
    ("Aug-Sep", "Hurricane remnants and heavy rain", "Gutter overflow / downspout messaging; seamless gutter ads."),
    ("Oct-Nov", "Leaf season", "Gutter guards push: ads, door hangers, GBP offer; bundle with fall roof checks."),
    ("Dec", "Year-end planning", "Ask the year's customers for reviews and referrals; plan next year's budget."),
]
