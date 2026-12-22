"""FastAPI app: admin dashboard + CRM (HTTP Basic), public quote form, AI assistant, landing pages."""
from __future__ import annotations

import json
import secrets
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from .. import jobs
from ..agent import sales
from ..compliance import CHANNELS, check_contact, opt_out
from ..config import county_name, settings, territories_config
from .. import seo
from ..db import Campaign, EvidenceKind, JobRun, Lead, Property, SessionLocal, Stage, StormEvent, init_db
from ..intake import Inquiry, create_inbound_lead
from ..leads import add_evidence, move_stage, rescore
from ..marketing import (CALENDAR, CHANNEL_PRESETS, approve_campaign, campaign_label, draft_search_campaigns,
                         draft_storm_campaign, export_mailing_list, neighborhood_plans, qr_svg, review_requests,
                         storm_report, tracked_url)
from ..reports import by_county, by_zip, kpis, pipeline_counts, source_performance

@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="HomeState Leads", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals.update(county_name=county_name, company=lambda: settings().company_name, Stage=Stage,
                             settings=settings, seo_areas=seo.areas, SERVICES=seo.SERVICES)


@app.middleware("http")
async def noindex_admin(request: Request, call_next):
    resp = await call_next(request)
    if any(request.url.path.startswith(p) for p in seo.ADMIN_PATHS):
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp
security = HTTPBasic()

EMAIL_CONSENT_TEXT = "Yes, email me roofing and gutter tips and offers from {company}. Unsubscribe anytime."


def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def admin(creds: HTTPBasicCredentials = Depends(security)) -> str:
    cfg = settings()
    if not cfg.admin_password:
        raise HTTPException(503, "Set ADMIN_PASSWORD in .env to enable the dashboard")
    ok = secrets.compare_digest(creds.username, cfg.admin_user) and secrets.compare_digest(creds.password, cfg.admin_password)
    if not ok:
        raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Basic"})
    return creds.username


def page(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    faq = [f for svc in ("roofing", "gutters") for f in seo.SERVICES[svc]["faq"][:2]]
    cfg = settings()
    meta = {"title": f"Roofing & Gutters in the DC Metro | {cfg.company_name}",
            "description": "Roof replacement, seamless gutters, gutter guards and storm inspections across Maryland, "
                           "Northern Virginia and DC. Free on-site inspection and written estimate.",
            "canonical": cfg.public_base_url + "/"}
    return page(request, "home.html", meta=meta, faq=faq, schema=[seo.business_schema(), seo.faq_schema(faq)],
                qs=request.url.query)


def _service_page(request: Request | None, service: str, slug: str, s, qs: str = ""):
    area = seo.area_by_slug(slug)
    if not area or service not in seo.SERVICES:
        raise HTTPException(404, "Page not found")
    sv = seo.SERVICES[service]
    nearby = [a for a in seo.areas() if a["state"] == area["state"] and a["slug"] != slug][:6]
    return page(request, "service.html", meta=seo.page_meta(service, area), area=area, service=service, sv=sv,
                facts=seo.area_facts(s, area["fips"]), nearby=nearby, qs=qs,
                schema=[seo.business_schema([area["full"]]), seo.faq_schema(sv["faq"]),
                        {"@context": "https://schema.org", "@type": "Service", "serviceType": sv["name"],
                         "areaServed": area["full"], "provider": {"@type": "RoofingContractor", "name": settings().company_name}}])


for _svc in seo.SERVICES:
    def _route(slug: str, request: Request, s=Depends(db), _svc=_svc):
        return _service_page(request, _svc, slug, s, request.url.query)
    app.add_api_route(f"/{_svc}/{{slug}}", _route, methods=["GET"], response_class=HTMLResponse, name=f"service_{_svc}")


@app.get("/sitemap.xml")
def sitemap():
    return Response(seo.sitemap_xml(), media_type="application/xml")


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return seo.robots_txt()


# ---------------- admin: dashboard & CRM ----------------

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, user=Depends(admin), s=Depends(db)):
    leads = s.scalars(select(Lead).join(Property).where(Lead.score >= 40, Property.lat.is_not(None))
                      .order_by(Lead.score.desc()).limit(1500)).all()
    points = [{"lat": l.property.lat, "lon": l.property.lon, "score": l.score, "id": l.id, "code": l.code,
               "addr": f"{l.property.address_line} {l.property.zip}", "cat": (l.categories or [""])[0]} for l in leads]
    storms = s.scalars(select(StormEvent).order_by(StormEvent.event_date.desc()).limit(50)).all()
    storm_pts = [{"lat": e.lat, "lon": e.lon, "type": e.event_type, "mag": e.magnitude, "date": e.event_date.isoformat(),
                  "verified": e.verified} for e in storms if e.lat]
    top = s.scalars(select(Lead).where(Lead.stage.notin_([Stage.won, Stage.lost, Stage.not_qualified, Stage.do_not_contact]))
                    .order_by(Lead.score.desc()).limit(12)).all()
    counties = by_county(s)
    return page(request, "dashboard.html", k=kpis(s), counties=counties, zips=by_zip(s, 12), pipeline=pipeline_counts(s),
                sources=source_performance(s)[:8], top=top, points=json.dumps(points), storm_pts=json.dumps(storm_pts),
                max_county=max([c["qualified"] for c in counties] + [1]))


@app.get("/leads", response_class=HTMLResponse)
def leads_list(request: Request, county: str | None = None, min_score: int = 0, stage: str | None = None,
               category: str | None = None, q: str | None = None, user=Depends(admin), s=Depends(db)):
    stmt = select(Lead).join(Property).where(Lead.score >= min_score)
    if county:
        stmt = stmt.where(Property.county_fips == county)
    if stage:
        stmt = stmt.where(Lead.stage == Stage(stage))
    if q:
        stmt = stmt.where(Property.address_line.ilike(f"%{q.upper()}%") | (Property.zip == q))
    rows = s.scalars(stmt.order_by(Lead.score.desc()).limit(500)).all()
    if category:
        rows = [r for r in rows if category in (r.categories or [])]
    return page(request, "leads.html", rows=rows, territories=territories_config()["territories"],
                f={"county": county, "min_score": min_score, "stage": stage, "category": category, "q": q})


@app.get("/leads/{lead_id}", response_class=HTMLResponse)
def lead_detail(lead_id: int, request: Request, user=Depends(admin), s=Depends(db)):
    lead = s.get(Lead, lead_id) or _404()
    contact = lead.contacts[0] if lead.contacts else None
    checks = {ch: check_contact(s, lead, contact, ch, "marketing") for ch in CHANNELS}
    tchecks = {ch: check_contact(s, lead, contact, ch, "transactional") for ch in ("phone", "sms", "email")}
    return page(request, "lead.html", lead=lead, p=lead.property, contact=contact, checks=checks, tchecks=tchecks,
                stages=list(Stage))


def _404():
    raise HTTPException(404, "Not found")


@app.post("/leads/{lead_id}/stage")
def lead_stage(lead_id: int, stage: str = Form(...), note: str = Form(""), assigned_to: str = Form(""),
               follow_up_date: str = Form(""), actual_value: str = Form(""), user=Depends(admin), s=Depends(db)):
    lead = s.get(Lead, lead_id) or _404()
    try:
        move_stage(s, lead, Stage(stage), by=user, note=note or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if assigned_to:
        lead.assigned_to = assigned_to
    if follow_up_date:
        lead.follow_up_date = date.fromisoformat(follow_up_date)
    if actual_value:
        lead.actual_value = float(actual_value)
    if note:
        lead.notes = ((lead.notes or "") + f"\n[{date.today()} {user}] {note}").strip()
    s.commit()
    return RedirectResponse(f"/leads/{lead_id}", 303)


@app.post("/leads/{lead_id}/finding")
def lead_finding(lead_id: int, roof_condition: str = Form(...), gutter_condition: str = Form(...),
                 inspector: str = Form(...), note: str = Form(""), user=Depends(admin), s=Depends(db)):
    """Inspection results entered by qualified staff - the only path to a 'verified condition'."""
    lead = s.get(Lead, lead_id) or _404()
    add_evidence(s, lead.property, kind=EvidenceKind.inspection_finding,
                 summary=f"Inspection by {inspector}: roof {roof_condition}, gutters {gutter_condition}. {note}"[:300],
                 source_name=f"inspection:{inspector}", source_ref=f"inspection:{date.today()}:{inspector}",
                 observed_on=date.today(), verified=True, confidence=1.0,
                 detail={"roof_condition": roof_condition, "gutter_condition": gutter_condition, "entered_by": user})
    rescore(s, lead.property)
    if lead.stage in (Stage.inspection_scheduled, Stage.interested, Stage.contacted):
        move_stage(s, lead, Stage.inspection_completed, by=user)
    s.commit()
    return RedirectResponse(f"/leads/{lead_id}", 303)


@app.get("/storms", response_class=HTMLResponse)
def storms_page(request: Request, days: int = 30, user=Depends(admin), s=Depends(db)):
    return page(request, "storms.html", report=storm_report(s, days), days=days)


@app.get("/neighborhoods", response_class=HTMLResponse)
def neighborhoods_page(request: Request, county: str | None = None, user=Depends(admin), s=Depends(db)):
    return page(request, "neighborhoods.html", plans=neighborhood_plans(s, county, top=25),
                territories=territories_config()["territories"], county=county)


@app.get("/campaigns", response_class=HTMLResponse)
def campaigns_page(request: Request, user=Depends(admin), s=Depends(db)):
    return page(request, "campaigns.html", rows=s.scalars(select(Campaign).order_by(Campaign.created_at.desc())).all())


@app.post("/campaigns/{cid}/approve")
def campaigns_approve(cid: int, user=Depends(admin), s=Depends(db)):
    try:
        approve_campaign(s, cid, user)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return RedirectResponse("/campaigns", 303)


# ---------------- admin: lead finder, SEO, marketing ----------------

@app.get("/finder", response_class=HTMLResponse)
def finder(request: Request, user=Depends(admin), s=Depends(db)):
    from sqlalchemy import func
    counts = dict(s.execute(select(Property.county_fips, func.count()).group_by(Property.county_fips)).all())
    qualified = dict(s.execute(select(Property.county_fips, func.count()).join(Lead).where(Lead.score >= 60)
                               .group_by(Property.county_fips)).all())
    runs = s.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(12)).all()
    running = any(r.finished_at is None for r in runs)
    return page(request, "finder.html", terrs=territories_config()["territories"], counts=counts, qualified=qualified,
                runs=runs, running=running, checks=None)


@app.post("/finder/run")
def finder_run(bg: BackgroundTasks, counties: list[str] = Form([]), storm_days: int = Form(90), user=Depends(admin)):
    bg.add_task(jobs.discover, counties or None, max(1, min(storm_days, 540)))
    return RedirectResponse("/finder?started=1", 303)


@app.post("/finder/check", response_class=HTMLResponse)
def finder_check(request: Request, user=Depends(admin), s=Depends(db)):
    from ..ingest import check_sources
    resp = finder(request, user, s)
    resp.context["checks"] = check_sources()
    return templates.TemplateResponse(request, "finder.html", resp.context)


@app.get("/seo", response_class=HTMLResponse)
def seo_page(request: Request, user=Depends(admin), s=Depends(db)):
    audits = []
    for a in seo.areas()[:4]:
        for svc in seo.SERVICES:
            html = _service_page(request, svc, a["slug"], s).body.decode()
            audits.append(seo.audit_html(f"/{svc}/{a['slug']}", html))
    audits.insert(0, seo.audit_html("/", home(request).body.decode()))
    pages = [(f"/{svc}/{a['slug']}", seo.SERVICES[svc]["name"], a["full"]) for a in seo.areas() for svc in seo.SERVICES]
    from ..marketing import KEYWORDS
    keywords = {svc: [k.format(area="{area}") for k in ks] for svc, ks in KEYWORDS.items()}
    return page(request, "seo.html", audits=audits, setup=seo.setup_checks(), gbp=seo.GBP_CHECKLIST, pages=pages,
                keywords=keywords, base=settings().public_base_url)


@app.get("/marketing", response_class=HTMLResponse)
def marketing_page(request: Request, area: str = "", service: str = "roofing", channel: str = "", name: str = "",
                   user=Depends(admin), s=Depends(db)):
    link = qr = None
    if channel in CHANNEL_PRESETS:
        src, med = CHANNEL_PRESETS[channel]
        path = f"/{service}/{area}" if area and service in seo.SERVICES else "/quote"
        camp = seo.slugify(name or f"{channel} {area or 'all'} {service}")
        link = tracked_url(path, src, med, camp, absolute=True)
        qr = qr_svg(link)
    since = date.today().replace(day=1)
    storms = [r for r in storm_report(s, 14) if r["verified"] and r["zips"]]
    return page(request, "marketing.html", widget_src=f"{settings().public_base_url}/widget.js", link=link, qr=qr, channels=CHANNEL_PRESETS, f={"area": area, "service": service,
                "channel": channel, "name": name}, reviews=review_requests(s), calendar=CALENDAR, storms=storms,
                terrs=territories_config()["territories"], month=since)


@app.post("/marketing/draft-search")
def marketing_draft_search(tier: int = Form(1), user=Depends(admin), s=Depends(db)):
    draft_search_campaigns(s, tiers=(tier,))
    return RedirectResponse("/campaigns", 303)


@app.post("/marketing/draft-storm")
def marketing_draft_storm(day: str = Form(...), zips: str = Form(...), user=Depends(admin), s=Depends(db)):
    draft_storm_campaign(s, date.fromisoformat(day), [z for z in zips.split(",") if z][:200])
    return RedirectResponse("/campaigns", 303)


@app.get("/marketing/mailing.csv")
def marketing_mailing(min_score: int = 60, county: str = "", user=Depends(admin), s=Depends(db)):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "mailing.csv"
        export_mailing_list(s, p, min_score=min_score, county_fips=county or None)
        data = p.read_bytes()
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="mailing-{date.today()}.csv"'})


@app.post("/api/jobs/{name}")
def run_job(name: str, user=Depends(admin)):
    fn = {"daily": jobs.daily, "weekly": jobs.weekly, "monthly": jobs.monthly}.get(name) or _404()
    return JSONResponse(fn())


@app.get("/api/kpis")
def api_kpis(user=Depends(admin), s=Depends(db)):
    return kpis(s)


@app.get("/api/leads")
def api_leads(min_score: int = 60, limit: int = 200, user=Depends(admin), s=Depends(db)):
    rows = s.scalars(select(Lead).where(Lead.score >= min_score).order_by(Lead.score.desc()).limit(limit)).all()
    return [{"lead_id": l.code, "address": l.property.address_line, "zip": l.property.zip,
             "county": county_name(l.property.county_fips), "state": l.property.state, "parcel_id": l.property.parcel_id,
             "property_class": l.property.property_class, "year_built": l.property.year_built, "sqft": l.property.sqft,
             "roof_score": l.roof_score, "gutter_score": l.gutter_score, "score": l.score,
             "classification": l.classification, "categories": l.categories, "confidence": l.confidence,
             "stage": l.stage.value, "assigned_to": l.assigned_to,
             "evidence": [{"kind": e.kind.value, "summary": e.summary, "source": e.source_name, "url": e.source_url,
                           "collected_at": e.collected_at.isoformat(), "verified": e.verified} for e in l.property.evidence]}
            for l in rows]


# ---------------- public: quote form, AI assistant, landing pages, unsubscribe ----------------

@app.get("/quote", response_class=HTMLResponse)
def quote_form(request: Request, service: str = "roof", campaign: str | None = None, ref: str | None = None,
               utm_source: str | None = None, utm_medium: str | None = None, utm_campaign: str | None = None):
    cfg = settings()
    if ref:
        campaign = f"referral/{ref[:20]}"
    campaign = campaign_label(utm_source, utm_medium, utm_campaign, campaign)
    meta = {"title": f"Talk to a Roof & Gutter Specialist | {cfg.company_name}",
            "description": "Request a call from a roofing and gutter specialist; free on-site inspection if you want one. Serving Maryland, "
                           "Northern Virginia and Washington, DC.", "canonical": cfg.public_base_url + "/quote"}
    return page(request, "quote.html", service=service, campaign=campaign, meta=meta,
                sms_text=sales.SMS_CONSENT_TEXT.format(company=cfg.company_name).replace("By replying YES you agree", "By checking this box you agree"),
                email_text=EMAIL_CONSENT_TEXT.format(company=cfg.company_name))


@app.post("/quote", response_class=HTMLResponse)
def quote_submit(request: Request, service: str = Form(...), address_line: str = Form(...), zip: str = Form(...),
                 name: str = Form(...), phone: str = Form(""), email: str = Form(""), message: str = Form(""),
                 preferred_date: str = Form(""), sms_consent: str = Form(""), email_consent: str = Form(""),
                 campaign: str = Form(""), website: str = Form(""), gutter_problems: list[str] = Form([]),
                 gutter_guards: str = Form(""), s=Depends(db)):
    if website:  # honeypot field: bots fill it, people don't see it
        return page(request, "thanks.html", lead=None)
    if not phone and not email:
        raise HTTPException(400, "Please provide a phone number or email so we can confirm your appointment.")
    cfg = settings()
    sms_text = sales.SMS_CONSENT_TEXT.format(company=cfg.company_name).replace("By replying YES you agree", "By checking this box you agree")
    lead = create_inbound_lead(s, Inquiry(
        service=service, address_line=address_line, zip=zip, name=name, phone=phone, email=email, message=message,
        preferred_date=preferred_date, source="inbound_form", campaign=campaign or None,
        gutter_problem=(bool([g for g in gutter_problems if g != "none"]) if gutter_problems else None),
        gutter_guards=bool(gutter_guards) or None,
        sms_marketing_consent=bool(sms_consent), consent_text_sms=sms_text,
        email_marketing_consent=bool(email_consent), consent_text_email=EMAIL_CONSENT_TEXT.format(company=cfg.company_name),
        capture_url=str(request.url), ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent")))
    if gutter_problems:
        lead.notes = ((lead.notes or "") + "\nGutter issues reported: " + ", ".join(gutter_problems)).strip()
        s.commit()
    return page(request, "thanks.html", lead=lead)


WIDGET_JS = (Path(__file__).parent / "static" / "widget.js").read_text()


@app.get("/widget.js")
def widget_js():
    """Chat bubble for the company's existing website (one <script> tag; see Marketing > Website chat bubble)."""
    return Response(WIDGET_JS, media_type="application/javascript", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/widget-preview", response_class=HTMLResponse)
def widget_preview(user=Depends(admin)):
    """A stand-in page showing the chat bubble the way it appears on the company's website."""
    return HTMLResponse(f"""<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Chat bubble preview</title></head>
<body style="margin:0;font:16px/1.6 system-ui,sans-serif;background:#f4f1ec;color:#333">
<div style="max-width:760px;margin:0 auto;padding:48px 24px"><h1>Your website</h1>
<p>This stand-in page shows how the chat bubble looks on your existing site. Tap the bubble in the corner to try it.
Conversations here create real leads in your dashboard.</p></div>
<script src="/widget.js" async></script></body></html>""")


@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request, utm_source: str | None = None, utm_medium: str | None = None,
              utm_campaign: str | None = None, ref: str | None = None, embed: int = 0):
    cfg = settings()
    meta = {"title": f"Chat With a Roofing & Gutter Team | {cfg.company_name}",
            "description": "Tell us about your roof or gutters in four quick questions and our team will reach out to talk it through. "
                           "Serving Maryland, Northern Virginia and DC.", "canonical": cfg.public_base_url + "/chat"}
    campaign = campaign_label(utm_source, utm_medium, utm_campaign, f"referral/{ref[:20]}" if ref else None)
    resp = page(request, "chat.html", meta=meta, campaign=campaign, embed=bool(embed))
    if embed:  # shown inside other sites' chat bubble: keep it out of search results
        resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@app.post("/api/agent")
async def agent_message(request: Request, s=Depends(db)):
    body = await request.json()
    state, text = body.get("state"), (body.get("text") or "").strip()
    if not state:
        c, reply = sales.start()
        return {"state": c.to_json(), "reply": reply, "done": False}
    c = sales.Conversation.from_json(state)
    if len(c.transcript) > 60:
        return {"state": state, "reply": "Thanks! Please call us to continue.", "done": True}
    if text.upper() == "STOP":
        if c.phone:
            opt_out(s, "phone", c.phone, "opt_out", "STOP via assistant")
            s.commit()
        return {"state": c.to_json(), "reply": "You're opted out and won't receive marketing messages from us.", "done": True}
    c, reply = sales.handle(c, text)
    lead_code = None
    if c.step == "done" and c.address_line and (c.phone or c.email) and not body.get("submitted"):
        lead = create_inbound_lead(s, Inquiry(
            service=c.service or "unsure", address_line=c.address_line, zip=c.zip or "", name=c.name, phone=c.phone,
            email=c.email, preferred_date=c.preferred_date, roof_age_years=c.roof_age_years, leak=c.leak,
            gutter_age_years=c.gutter_age_years, gutter_problem=c.gutter_problem, gutter_guards=c.gutter_guards,
            storm_damage_suspected=c.storm_damage_suspected, source="ai_agent",
            sms_marketing_consent=c.sms_marketing_consent,
            consent_text_sms=sales.SMS_CONSENT_TEXT.format(company=settings().company_name),
            capture_url=str(request.url), ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            campaign=(str(body.get("campaign"))[:120] if body.get("campaign") else None),
            message=json.dumps({"escalate": c.escalate, "transcript": c.transcript[-20:]})))
        lead_code = lead.code
    return {"state": c.to_json(), "reply": reply, "done": c.step == "done", "lead": lead_code}


@app.get("/l/{fips}/{service}")
def landing(fips: str, service: str, request: Request):
    """Old campaign URLs: send them to the SEO page for the same area and service, keeping tracking."""
    area = next((a for a in seo.areas() if a["fips"] == fips), None) or _404()
    path = {"roof": "roofing", "gutter": "gutters", "storm": "storm-damage-inspection"}.get(service, "roofing")
    q = request.url.query
    return RedirectResponse(f"/{path}/{area['slug']}" + (f"?{q}" if q else ""), 301)


@app.get("/unsubscribe", response_class=HTMLResponse)
def unsubscribe_form(request: Request, email: str = ""):
    return page(request, "unsubscribe.html", email=email, done=False)


@app.post("/unsubscribe", response_class=HTMLResponse)
def unsubscribe(request: Request, value: str = Form(...), s=Depends(db)):
    channel = "email" if "@" in value else "phone"
    opt_out(s, channel, value, "opt_out", "self-service unsubscribe page")
    s.commit()
    return page(request, "unsubscribe.html", email="", done=True)
