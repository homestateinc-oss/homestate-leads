from fastapi.testclient import TestClient

from homestate.agent import sales
from homestate.compliance import lint_copy


def test_agent_templates_make_no_prohibited_claims():
    for text in list(sales.PROMPTS.values()) + list(sales.SENSITIVE_REPLY.values()):
        assert not lint_copy(text), text


def test_agent_conversation_flow():
    c, msg = sales.start()
    answers = ["Both please", "42 Demo Lane, Rockville MD 20850",
               "roof is about 25 years, gutters overflow and are 15 years old, quote guards too; we had a leak after the storm",
               "Pat Lee 301-555-0123"]
    for said in answers:
        c, msg = sales.handle(c, said)
    assert c.step == "done" and c.service == "both" and c.zip == "20850" and c.roof_age_years == 25
    assert c.leak and c.storm_damage_suspected and c.phone == "+13015550123" and c.sms_marketing_consent is False
    assert c.gutter_age_years == 15 and c.gutter_problem and c.gutter_guards and c.name == "Pat Lee"
    assert len([t for t in c.transcript if t["role"] == "user"]) == 4
    assert "reach out" in msg and "talk with you" in msg  # a call request, not a booked visit


def test_gutter_question_is_tailored_and_no_is_fine():
    c, _ = sales.start()
    c, _ = sales.handle(c, "just gutters")
    c, msg = sales.handle(c, "7 Demo Ct, Columbia 21044")
    assert c.step == "details" and "gutter guards" in msg and "roof" not in msg.lower()
    c, msg = sales.handle(c, "no")
    assert c.step == "contact" and c.gutter_problem is False and not c.leak


def test_contact_asks_again_when_only_a_name_is_given():
    c, _ = sales.start()
    for said in ["roof", "1 Demo Ct 20850", "no"]:
        c, _ = sales.handle(c, said)
    c, msg = sales.handle(c, "Sam")
    assert c.step == "contact" and c.name == "Sam" and "Thanks, Sam" in msg
    c, msg = sales.handle(c, "sam@example.com")
    assert c.step == "done" and c.email == "sam@example.com" and "Thank you, Sam" in msg


def test_agent_insurance_question_is_deflected():
    c, _ = sales.start()
    c, msg = sales.handle(c, "Will my insurance cover a new roof?")
    assert "can't promise" in msg and "insurance" in c.escalate
    assert c.step == "service" and c.service is None  # question is not taken as an answer


def test_question_at_contact_step_is_not_a_name():
    c, _ = sales.start()
    for said in ["roof", "1 Demo Ct 20850", "no"]:
        c, _ = sales.handle(c, said)
    c, msg = sales.handle(c, "How much does a new roof cost?")
    assert c.step == "contact" and c.name is None and "written estimate" in msg


def _client(s):
    from homestate.web.app import app
    return TestClient(app)


def test_dashboard_requires_auth_and_renders(s):
    from homestate.demo import load
    load(s, 60)
    c = _client(s)
    assert c.get("/dashboard").status_code == 401
    r = c.get("/dashboard", auth=("admin", "test-pass"))
    assert r.status_code == 200 and "Opportunity map" in r.text
    assert c.get("/leads?min_score=0", auth=("admin", "test-pass")).status_code == 200
    assert c.get("/leads/1", auth=("admin", "test-pass")).status_code == 200
    for path in ("/storms", "/neighborhoods", "/campaigns"):
        assert c.get(path, auth=("admin", "test-pass")).status_code == 200


def test_quote_form_creates_lead_with_consent_records(s):
    c = _client(s)
    assert c.get("/quote").status_code == 200
    r = c.post("/quote", data={"service": "roof", "address_line": "77 Test Ct", "zip": "22101", "name": "T",
                               "phone": "703-555-0111", "sms_consent": "1"})
    assert r.status_code == 200 and "HS-" in r.text
    from homestate.db import Consent
    kinds = {(x.channel, x.purpose, x.consent_type) for x in s.query(Consent).all()}
    assert ("sms", "marketing", "express_written") in kinds and ("phone", "transactional", "express") in kinds


def test_agent_api_end_to_end(s):
    c = _client(s)
    j = c.post("/api/agent", json={}).json()
    for said in ["roof", "9 Demo Way 22030", "no", "Sam sam@example.com"]:
        j = c.post("/api/agent", json={"state": j["state"], "text": said}).json()
    assert j["done"] and j["lead"].startswith("HS-")
    assert c.get("/l/24031/roof").status_code == 200 and c.get("/l/24027/gutter").status_code == 200
    assert c.get("/chat").status_code == 200


def test_quote_form_records_gutter_details(s):
    c = _client(s)
    r = c.post("/quote", data={"service": "gutter", "address_line": "5 Test Ct", "zip": "21044", "name": "G",
                               "email": "g@example.com", "gutter_problems": ["overflowing", "sagging"], "gutter_guards": "1"})
    assert r.status_code == 200
    from homestate.db import Evidence, Lead
    ev = s.query(Evidence).filter(Evidence.kind == "inbound_inquiry").one()
    assert ev.detail["gutter_problem"] is True and ev.detail["gutter_guards"] is True and "gutter guards" in ev.summary
    lead = s.query(Lead).one()
    assert "Active gutter inquiry" in lead.categories and lead.gutter_score >= 90 and "overflowing" in lead.notes
