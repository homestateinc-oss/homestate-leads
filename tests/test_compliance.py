from datetime import datetime

from homestate.compliance import TZ, check_contact, lint_copy, opt_out
from homestate.db import Campaign, Consent, Contact
from homestate.intake import Inquiry, create_inbound_lead
from homestate.leads import rescore, upsert_property


def _lead(s, sms=False):
    return create_inbound_lead(s, Inquiry(service="roof", address_line="10 Test Rd", zip="20850", name="Test Person",
                                          phone="301-555-0199", email="t@example.com", sms_marketing_consent=sms,
                                          consent_text_sms="I agree to marketing texts..." if sms else None))


NOON = datetime(2026, 6, 2, 12, 0, tzinfo=TZ)


def test_discovered_property_mail_only(s):
    p, _ = upsert_property(s, {"address_line": "5 Elm St", "zip": "20850", "county_fips": "24031", "state": "MD"})
    lead = rescore(s, p)
    assert check_contact(s, lead, None, "mail", now=NOON).allowed
    assert not check_contact(s, lead, None, "phone", now=NOON).allowed
    canvass = check_contact(s, lead, None, "canvass", now=NOON)
    assert not canvass.allowed and "license" in " ".join(canvass.reasons)


def test_transactional_ok_marketing_needs_written_consent(s):
    lead = _lead(s, sms=False)
    c = lead.contacts[0]
    assert check_contact(s, lead, c, "sms", "transactional", now=NOON).allowed
    d = check_contact(s, lead, c, "sms", "marketing", now=NOON)
    assert not d.allowed and "written consent" in d.reasons[0]


def test_marketing_sms_with_consent_and_quiet_hours(s):
    lead = _lead(s, sms=True)
    c = lead.contacts[0]
    assert check_contact(s, lead, c, "sms", "marketing", now=NOON).allowed
    late_md = datetime(2026, 6, 2, 20, 30, tzinfo=TZ)  # MD window ends 20:00
    assert not check_contact(s, lead, c, "sms", "marketing", now=late_md).allowed


def test_opt_out_revokes_and_suppresses(s):
    lead = _lead(s, sms=True)
    c = lead.contacts[0]
    opt_out(s, "sms", "(301) 555-0199")
    s.commit()
    assert all(x.revoked_at for x in c.consents if x.channel in ("sms", "phone"))
    assert not check_contact(s, lead, c, "phone", "transactional", now=NOON).allowed


def test_unapproved_campaign_blocks(s):
    lead = _lead(s, sms=True)
    camp = Campaign(name="x", channel="sms", service="roof", status="draft")
    assert not check_contact(s, lead, lead.contacts[0], "sms", "marketing", now=NOON, campaign=camp).allowed


def test_lint_copy():
    assert lint_copy("Insurance will pay for your new roof!")
    assert not lint_copy("Book a free inspection with licensed roofers.")
