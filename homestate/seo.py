"""SEO: public service-area pages, sitemap/robots, structured data and an on-page audit.

Every page states only facts we can back up: the company's own details from settings, the services it
offers, and housing figures computed from public records already in the database. No invented reviews,
ratings, years in business or guarantees."""
from __future__ import annotations

import re
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings, territories_config
from .db import Property, TractStat

SERVICES = {
    "roofing": {"key": "roof", "name": "Roof Replacement", "short": "Roofing",
                "lede": "Complete tear-off and replacement with architectural and premium shingle systems, plus repairs "
                        "for leaks and storm wear.",
                "points": ["Free on-site inspection and written estimate", "Architectural and premium shingle systems",
                           "Ventilation, flashing and drip edge done to code", "Photos of what we find, explained plainly"],
                "faq": [("How do I know if my roof needs replacing?",
                         "Common signs are curling or missing shingles, granules in the gutters, daylight in the attic, "
                         "and leaks. Asphalt roofs often last roughly 20-30 years, but only an inspection tells you the "
                         "condition of your roof."),
                        ("Will my insurance pay for a new roof?",
                         "Coverage is decided by your insurer under your policy. We can document what our inspector finds; "
                         "we can't promise coverage or approval."),
                        ("Do you need a permit to replace a roof here?",
                         "Permit rules differ by county and city. We check the requirement for your address and pull any "
                         "permit that is needed.")]},
    "gutters": {"key": "gutter", "name": "Seamless Gutter Replacement", "short": "Gutters",
                "lede": "Custom seamless aluminum, oversized and copper gutters and downspouts that move water away "
                        "from your foundation.",
                "points": ["Seamless gutters formed on site", "Oversized 6\" gutters and downspouts for heavy rain",
                           "Repairs for sagging, leaking seams and overflow", "Fascia checks while we're up there"],
                "faq": [("When should gutters be replaced instead of repaired?",
                         "Repeated leaks at seams, sagging sections that won't hold, rust, and water damage to fascia are "
                         "common reasons. We inspect and tell you which applies."),
                        ("Are seamless gutters better?",
                         "Seamless gutters have joints only at corners and downspouts, so there are fewer places to leak."),
                        ("Can you replace gutters and the roof together?",
                         "Yes. Many homeowners do both at once so the drip edge, fascia and gutters are finished together.")]},
    "gutter-guards": {"key": "gutter", "name": "Gutter Guards", "short": "Gutter guards",
                      "lede": "Micro-mesh and solid-cover gutter guards that cut down on clogs from leaves and pine "
                              "needles.",
                      "points": ["Micro-mesh and solid-cover options", "Installed on new or existing gutters",
                                 "Fewer ladder trips in leaf season", "Free on-site estimate"],
                      "faq": [("Do gutter guards stop all cleaning?",
                               "No guard is maintenance-free. Good guards greatly reduce clogs, but they still need an "
                               "occasional check."),
                              ("Can guards go on my existing gutters?",
                               "Often yes, if the gutters are in good shape and pitched correctly. We check during the "
                               "estimate.")]},
    "storm-damage-inspection": {"key": "storm", "name": "Storm Damage Roof Inspection", "short": "Storm inspections",
                                "lede": "After hail or high winds, our inspectors check your roof and gutters and "
                                        "document what they find.",
                                "points": ["Free post-storm inspection", "Photo documentation of any damage found",
                                           "Honest answer if there's no damage", "Help understanding next steps"],
                                "faq": [("Does a storm in my area mean my roof is damaged?",
                                         "No. Many roofs come through storms fine. An inspection is the only way to know."),
                                        ("Will you handle my insurance claim?",
                                         "Your insurer decides coverage. We document our findings and can walk you "
                                         "through next steps, but we can't promise approval.")]}}


def slugify(name: str) -> str:
    name = name.replace("Washington, DC", "Washington DC")
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


def areas() -> list[dict]:
    out = []
    for t in territories_config()["territories"]:
        label = t["name"].replace(" County", "")
        out.append({**t, "slug": slugify(t["name"]), "label": label,
                    "full": t["name"] + ("" if t["state"] == "DC" else f", {t['state']}")})
    return out


def area_by_slug(slug: str) -> dict | None:
    return next((a for a in areas() if a["slug"] == slug), None)


def area_facts(s: Session, fips: str) -> dict:
    """Housing facts from public records already loaded; empty when there's too little data to say anything."""
    facts: dict = {}
    years = s.scalars(select(Property.year_built).where(Property.county_fips == fips, Property.year_built.is_not(None),
                                                         Property.property_class.in_(["single_family", "townhouse"]))
                      .limit(200000)).all()
    if len(years) >= 200:
        facts["homes"] = len(years)
        facts["median_year_built"] = int(median(years))
        facts["share_pre_1995"] = round(100 * sum(1 for y in years if y < 1995) / len(years))
    tr = s.execute(select(func.avg(TractStat.owner_occupied_rate), func.count()).where(TractStat.county_fips == fips)).one()
    if tr[1] and tr[0] is not None:
        facts["owner_occupied_pct"] = round(100 * tr[0])
    return facts


def page_meta(service: str, area: dict) -> dict:
    sv, co = SERVICES[service], settings().company_name
    place = f"{area['label']}, {area['state']}" if area["state"] != "DC" else "Washington, DC"
    title = f"{sv['name']} in {place} | {co}"
    if len(title) > 65:  # keep the keyword and place; drop the brand when it won't fit
        title = f"{sv['name']} in {place}"
    desc = f"{sv['name']} for {area['full']} homes. {sv['lede'].split('.')[0]}. Free on-site inspection and written estimate."
    return {"title": title, "description": desc[:158].rstrip() + ("…" if len(desc) > 158 else ""),
            "canonical": f"{settings().public_base_url}/{service}/{area['slug']}"}


def business_schema(area_names: list[str] | None = None) -> dict:
    cfg = settings()
    data = {"@context": "https://schema.org", "@type": "RoofingContractor", "name": cfg.company_name,
            "url": cfg.public_base_url + "/", "areaServed": area_names or [a["full"] for a in areas()]}
    if cfg.company_phone:
        data["telephone"] = cfg.company_phone
    if cfg.company_postal_address:
        data["address"] = cfg.company_postal_address
    return data


def faq_schema(faq: list[tuple[str, str]]) -> dict:
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]}


def sitemap_urls() -> list[str]:
    base = settings().public_base_url
    urls = [f"{base}/", f"{base}/quote", f"{base}/chat"]
    urls += [f"{base}/{svc}/{a['slug']}" for a in areas() for svc in SERVICES]
    return urls


def sitemap_xml() -> str:
    body = "".join(f"<url><loc>{u}</loc></url>" for u in sitemap_urls())
    return f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'


ADMIN_PATHS = ["/dashboard", "/leads", "/storms", "/neighborhoods", "/campaigns", "/finder", "/seo", "/marketing", "/api/"]


def robots_txt() -> str:
    lines = ["User-agent: *"] + [f"Disallow: {p}" for p in ADMIN_PATHS] + ["Disallow: /unsubscribe", "",
                                                                           f"Sitemap: {settings().public_base_url}/sitemap.xml"]
    return "\n".join(lines) + "\n"


# ---------------- audit ----------------

def audit_html(url: str, html: str) -> dict:
    """On-page checks a search engine cares about. Returns the issues found (empty list = passes)."""
    issues = []
    title = re.search(r"<title>(.*?)</title>", html, re.S)
    import html as _html
    t = _html.unescape(title.group(1).strip()) if title else ""
    if not t:
        issues.append("Missing <title>")
    elif not 30 <= len(t) <= 65:
        issues.append(f"Title is {len(t)} characters (aim for 30-65)")
    d = re.search(r'<meta name="description" content="([^"]*)"', html)
    if not d:
        issues.append("Missing meta description")
    elif not 70 <= len(d.group(1)) <= 160:
        issues.append(f"Meta description is {len(d.group(1))} characters (aim for 70-160)")
    h1 = len(re.findall(r"<h1[\s>]", html))
    if h1 != 1:
        issues.append(f"{h1} <h1> headings (should be exactly 1)")
    if 'rel="canonical"' not in html:
        issues.append("Missing canonical link")
    if "application/ld+json" not in html:
        issues.append("No structured data (schema.org)")
    if 'name="viewport"' not in html:
        issues.append("Missing mobile viewport tag")
    words = len(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S)).split())
    if words < 250:
        issues.append(f"Thin content: about {words} words (aim for 300+)")
    return {"url": url, "title": t, "issues": issues, "words": words}


def setup_checks() -> list[dict]:
    """Business-level SEO and tracking setup that can't be fixed in code."""
    cfg = settings()
    base_ok = not cfg.public_base_url.startswith("http://localhost")
    return [
        {"item": "Public web address", "ok": base_ok,
         "fix": "Set PUBLIC_BASE_URL to your own domain (Render sets a default onrender.com address)."},
        {"item": "Own domain (not onrender.com)", "ok": base_ok and "onrender.com" not in cfg.public_base_url,
         "fix": "Add a custom domain in Render, then set PUBLIC_BASE_URL. Rankings build on your own domain."},
        {"item": "Company phone (NAP)", "ok": bool(cfg.company_phone),
         "fix": "Set COMPANY_PHONE exactly as it appears on your Google Business Profile."},
        {"item": "Company address (NAP)", "ok": bool(cfg.company_postal_address),
         "fix": "Set COMPANY_POSTAL_ADDRESS exactly as on your Google Business Profile."},
        {"item": "License numbers shown", "ok": bool(cfg.company_licenses),
         "fix": "Set COMPANY_LICENSES (MD requires the MHIC number in advertising)."},
        {"item": "Google Search Console verification", "ok": bool(cfg.google_site_verification),
         "fix": "Add the site in Search Console, choose the HTML tag method and set GOOGLE_SITE_VERIFICATION to the code."},
        {"item": "Google Analytics 4", "ok": bool(cfg.ga4_id), "fix": "Set GA4_MEASUREMENT_ID (G-XXXXXXX)."},
        {"item": "Google Ads conversion tracking", "ok": bool(cfg.google_ads_id and cfg.google_ads_conversion_label),
         "fix": "Set GOOGLE_ADS_ID (AW-XXXX) and GOOGLE_ADS_CONVERSION_LABEL to count booked inspections."},
        {"item": "Meta (Facebook) Pixel", "ok": bool(cfg.meta_pixel_id), "fix": "Optional: set META_PIXEL_ID."},
        {"item": "Google review link", "ok": bool(cfg.google_review_url),
         "fix": "Set GOOGLE_REVIEW_URL to your Business Profile's 'Ask for reviews' link."},
    ]


GBP_CHECKLIST = [
    "Claim and verify your Google Business Profile; primary category 'Roofing contractor', add 'Gutter service'.",
    "Set your service areas to the counties you work (no more than 20), and hide the address if you don't serve customers there.",
    "Use the same business name, phone and address everywhere (site, Google, Bing Places, Yelp, BBB, Angi, Nextdoor).",
    "Add your website link as your homepage URL and a booking link to /quote.",
    "Upload real job photos every week (before/after, crew at work); never stock photos of other companies' work.",
    "Ask every finished customer for a review (Marketing > Review requests) and reply to every review.",
    "Post an update twice a month: seasonal tips, a finished project, a storm-inspection offer after severe weather.",
    "List services with prices or 'free estimate': roof replacement, roof repair, seamless gutters, gutter guards, storm inspection.",
    "Add Q&A from the FAQ on each service page.",
    "Submit the sitemap in Google Search Console and Bing Webmaster Tools.",
]
