import re

from fastapi.testclient import TestClient

from homestate import seo
from homestate.compliance import lint_copy

AUTH = ("admin", "test-pass")


def _client(s):
    from homestate.web.app import app
    return TestClient(app)


def test_home_and_service_pages_are_seo_ready(s):
    c = _client(s)
    home = c.get("/")
    assert home.status_code == 200 and "application/ld+json" in home.text and "/roofing/howard-county" in home.text
    r = c.get("/gutters/howard-county")
    assert r.status_code == 200
    audit = seo.audit_html("/gutters/howard-county", r.text)
    assert audit["issues"] == [], audit
    assert "Seamless Gutter Replacement in Howard" in r.text and '"@type": "FAQPage"' in r.text
    assert c.get("/roofing/washington-dc").status_code == 200
    assert c.get("/roofing/nowhere").status_code == 404


def test_public_pages_make_no_prohibited_claims(s):
    c = _client(s)
    for path in ["/", "/roofing/fairfax-county", "/gutter-guards/arlington-county", "/storm-damage-inspection/montgomery-county"]:
        text = re.sub(r"<[^>]+>", " ", c.get(path).text)
        assert not lint_copy(text), (path, lint_copy(text))


def test_sitemap_robots_and_noindex(s):
    c = _client(s)
    xml = c.get("/sitemap.xml").text
    assert xml.count("<loc>") == 3 + len(seo.areas()) * len(seo.SERVICES)
    robots = c.get("/robots.txt").text
    assert "Disallow: /dashboard" in robots and "Sitemap:" in robots
    assert c.get("/dashboard", auth=AUTH).headers["X-Robots-Tag"].startswith("noindex")
    assert "X-Robots-Tag" not in c.get("/roofing/howard-county").headers


def test_old_landing_urls_redirect_with_tracking(s):
    r = _client(s).get("/l/24027/gutter?utm_source=mailer", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/gutters/howard-county?utm_source=mailer"


def test_tracked_and_referral_leads_keep_their_campaign(s):
    c = _client(s)
    page = c.get("/quote?utm_source=yard_sign&utm_medium=print&utm_campaign=spring").text
    assert 'value="yard_sign/print/spring"' in page
    assert 'value="referral/HS-000007"' in c.get("/quote?ref=HS-000007").text
    c.post("/quote", data={"service": "roof", "address_line": "3 Test Ct", "zip": "20850", "name": "R",
                           "email": "r@example.com", "campaign": "yard_sign/print/spring"})
    j = c.post("/api/agent", json={}).json()
    for said in ["gutters", "9 Demo Way 22030", "fine", "Sam, sam@example.com"]:
        j = c.post("/api/agent", json={"state": j["state"], "text": said, "campaign": "google/cpc/x"}).json()
    from homestate.db import Lead
    camps = {l.campaign for l in s.query(Lead).all()}
    assert {"yard_sign/print/spring", "google/cpc/x"} <= camps


def test_admin_tool_pages(s):
    c = _client(s)
    assert c.get("/finder", auth=AUTH).status_code == 200
    seo_page = c.get("/seo", auth=AUTH)
    assert seo_page.status_code == 200 and "Setup checklist" in seo_page.text
    m = c.get("/marketing?channel=Yard+sign&service=gutters&area=howard-county", auth=AUTH)
    assert m.status_code == 200 and "<svg" in m.text and "utm_source=yard_sign" in m.text
    csv = c.get("/marketing/mailing.csv", auth=AUTH)
    assert csv.status_code == 200 and csv.text.startswith("lead_id,recipient")
    assert c.post("/marketing/draft-search", data={"tier": "1"}, auth=AUTH).status_code == 200
    from homestate.db import Campaign
    camp = s.query(Campaign).first()
    assert camp.content["landing_page"].startswith("/roofing/") or camp.content["landing_page"].startswith("/gutters/")
    assert "utm_source=google" in camp.content["landing_page"]


def test_discover_runs_every_step_and_records_the_run(s, monkeypatch):
    from homestate import jobs
    calls = []
    monkeypatch.setattr(jobs, "ingest_parcels", lambda sess, f, a: calls.append(("parcels", f)) or {"added": 0})
    monkeypatch.setattr(jobs, "ingest_permits", lambda sess, src, since=None: calls.append(("permits", src)) or {})
    monkeypatch.setattr(jobs, "ingest_storms_for_day", lambda sess, d: calls.append(("storm", d)) or 0)
    out = jobs.discover(["24027"], storm_days=3)
    assert ("parcels", "24027") in calls and ("permits", "howard_permits") in calls
    assert sum(1 for c in calls if c[0] == "storm") == 3 and "montgomery_permits" not in str(calls)
    assert out["storms_spc"] == {"events": 0, "days_skipped": 0} and "scoring" in out


def test_chat_bubble_script_and_embed_mode(s):
    c = _client(s)
    js = c.get("/widget.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("application/javascript")
    assert "/chat?embed=1&utm_source=website&utm_medium=chat_widget" in js.text
    emb = c.get("/chat?embed=1&utm_source=website&utm_medium=chat_widget&utm_campaign=example.com")
    assert emb.status_code == 200 and emb.headers.get("X-Robots-Tag") == "noindex"
    assert '<header class="hero"' not in emb.text and '<footer class="sitefoot"' not in emb.text
    assert '"website/chat_widget/example.com"' in emb.text
    full = c.get("/chat")
    assert '<header class="hero"' in full.text and "X-Robots-Tag" not in full.headers
    m = c.get("/marketing", auth=AUTH)
    assert "Website chat bubble" in m.text and "/widget.js" in m.text
    assert c.get("/widget-preview", auth=AUTH).status_code == 200
