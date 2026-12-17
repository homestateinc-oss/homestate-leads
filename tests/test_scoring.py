from datetime import date, timedelta

from homestate.scoring import Ev, Facts, score_property

TODAY = date(2026, 6, 1)


def old_house(**kw):
    base = dict(year_built=1970, property_class="single_family", occupancy="owner_occupied", sqft=2400, permits_checked=True)
    base.update(kw)
    return Facts(**base)


def test_age_alone_never_high():
    r = score_property(old_house(), TODAY)
    assert r.roof.score <= 59
    assert r.confidence == "low"
    assert "Unknown condition / requires inspection" in r.categories


def test_unverified_storm_alone_capped():
    ev = Ev(1, "storm_unverified", False, TODAY - timedelta(days=10), {"event_type": "hail", "magnitude": 2.0}, "warning")
    r = score_property(old_house(evidence=[ev]), TODAY)
    assert r.roof.score <= 59
    assert "Storm-related inspection opportunity" not in r.categories


def test_verified_storm_moderate_but_not_90():
    ev = Ev(1, "storm_verified", True, TODAY - timedelta(days=10), {"event_type": "hail", "magnitude": 1.75}, "1.75in hail 1 mi")
    r = score_property(old_house(last_sale_date=TODAY - timedelta(days=200), evidence=[ev]), TODAY)
    assert 60 <= r.roof.score <= 89          # verified storm can make it strong, never 90+ without intent
    assert "Storm-related inspection opportunity" in r.categories
    assert "New homeowner opportunity" in r.categories


def test_recent_roof_permit_penalizes():
    r = score_property(old_house(last_roof_permit=TODAY - timedelta(days=365 * 4)), TODAY)
    assert r.roof.score < 20
    assert any(f.factor == "recent_replacement" for f in r.roof.factors)


def test_inbound_request_is_top_priority():
    ev = Ev(1, "inbound_inquiry", True, TODAY, {"service": "both", "leak": True}, "asked for quote")
    r = score_property(old_house(evidence=[ev]), TODAY)
    assert r.roof.score >= 90 and r.gutter.score >= 90
    assert r.confidence == "high"
    assert "Potential roof and gutter replacement" in r.categories
    assert "Active roofing inquiry" in r.categories and "Active gutter inquiry" in r.categories


def test_gutter_only_inquiry_does_not_inflate_roof():
    ev = Ev(1, "inbound_inquiry", True, TODAY, {"service": "gutter"}, "gutter quote")
    r = score_property(old_house(year_built=2015, evidence=[ev]), TODAY)
    assert r.gutter.score >= 82
    assert r.roof.score < 60


def test_every_score_explained():
    r = score_property(old_house(), TODAY)
    ex = r.explanation()
    assert ex["roof"]["factors"] and all("reason" in f for f in ex["roof"]["factors"])
    assert "not inspection findings" in ex["disclaimer"]
