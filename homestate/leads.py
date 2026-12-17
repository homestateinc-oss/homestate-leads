"""Lead service: deduplicated property upsert, evidence attachment, scoring, pipeline moves."""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .address import address_key, zip5
from .config import territories_config
from .db import Evidence, EvidenceKind, Lead, Property, Stage, StageHistory, StormEvent, Territory, utcnow
from .scoring import Ev, Facts, score_property

# Typical installed-price ranges used only for pipeline estimates (admin-adjustable later).
EST_VALUE = {"roof": 16000.0, "gutter": 3200.0, "both": 19500.0}


def sync_territories(s: Session) -> int:
    n = 0
    for t in territories_config()["territories"]:
        row = s.get(Territory, t["fips"]) or Territory(fips=t["fips"])
        row.name, row.state, row.tier = t["name"], t["state"], t["tier"]
        row.priority_weight = t.get("priority_weight", 1.0)
        row.zip_include, row.zip_exclude = t.get("zip_include"), t.get("zip_exclude")
        s.add(row)
        n += 1
    s.commit()
    return n


def find_property(s: Session, *, county_fips: str | None, parcel_id: str | None, key: str) -> Property | None:
    if parcel_id and county_fips:
        p = s.scalar(select(Property).where(Property.county_fips == county_fips, Property.parcel_id == parcel_id))
        if p:
            return p
    return s.scalar(select(Property).where(Property.address_key == key))


def upsert_property(s: Session, data: dict) -> tuple[Property, bool]:
    """Insert or merge a property. Dedup on (county, parcel id) first, then normalized address.
    Existing non-null values are only overwritten by non-null incoming values."""
    key = address_key(data["address_line"], data.get("zip"))
    p = find_property(s, county_fips=data.get("county_fips"), parcel_id=data.get("parcel_id"), key=key)
    created = p is None
    if created:
        p = Property(address_line=data["address_line"].strip().upper(), address_key=key)
        s.add(p)
    for f in ("parcel_id", "city", "state", "county_fips", "tract_geoid", "lat", "lon", "property_class",
              "year_built", "sqft", "occupancy", "occupancy_basis", "owner_name_public", "last_sale_date",
              "last_roof_permit", "last_gutter_permit", "permits_checked_at"):
        v = data.get(f)
        if v not in (None, "", "unknown"):
            setattr(p, f, v)
    if data.get("zip"):
        p.zip = zip5(data["zip"])
    s.flush()
    return p, created


def add_evidence(s: Session, prop: Property, *, kind: EvidenceKind, summary: str, source_name: str,
                 source_ref: str, source_url: str | None = None, observed_on: date | None = None,
                 verified: bool = False, confidence: float = 0.5, detail: dict | None = None) -> Evidence:
    existing = s.scalar(select(Evidence).where(Evidence.property_id == prop.id, Evidence.kind == kind,
                                               Evidence.source_ref == source_ref))
    if existing:
        existing.collected_at = utcnow()
        return existing
    e = Evidence(property=prop, kind=kind, summary=summary[:300], source_name=source_name, source_ref=source_ref,
                 source_url=source_url, observed_on=observed_on, verified=verified, confidence=confidence,
                 detail=detail or {})
    s.add(e)
    s.flush()
    return e


def reroof_permit_required(county_fips: str | None) -> bool:
    for t in territories_config()["territories"]:
        if t["fips"] == county_fips:
            return t.get("reroof_permit_required") is True
    return False


def facts_for(prop: Property) -> Facts:
    checked = prop.permits_checked_at is not None and reroof_permit_required(prop.county_fips)
    return Facts(
        year_built=prop.year_built, property_class=prop.property_class, occupancy=prop.occupancy, sqft=prop.sqft,
        last_sale_date=prop.last_sale_date, last_roof_permit=prop.last_roof_permit,
        last_gutter_permit=prop.last_gutter_permit, permits_checked=checked,
        evidence=[Ev(e.id, e.kind.value, e.verified, e.observed_on, e.detail or {}, e.summary) for e in prop.evidence],
    )


def rescore(s: Session, prop: Property, today: date | None = None, source: str = "discovery") -> Lead:
    r = score_property(facts_for(prop), today)
    lead = prop.lead
    if lead is None:
        lead = Lead(property=prop, source=source, stage=Stage.discovered)
        s.add(lead)
        s.flush()
        s.add(StageHistory(lead=lead, from_stage=None, to_stage=Stage.discovered.value, note="created by scoring"))
    lead.roof_score, lead.gutter_score, lead.score = r.roof.score, r.gutter.score, r.score
    lead.classification, lead.categories, lead.confidence = r.classification, r.categories, r.confidence
    lead.explanation = r.explanation()
    lead.last_scored_at = utcnow()
    svc = "both" if (r.roof.score >= 60 and r.gutter.score >= 60) else ("roof" if r.roof.score >= r.gutter.score else "gutter")
    if lead.estimated_value is None or lead.stage in (Stage.discovered, Stage.researched):
        lead.estimated_value = EST_VALUE[svc]
    if lead.stage == Stage.discovered and prop.evidence:
        move_stage(s, lead, Stage.researched, by="system", note="evidence collected and scored")
    return lead


def move_stage(s: Session, lead: Lead, to: Stage, by: str = "system", note: str | None = None) -> None:
    if lead.stage == to:
        return
    if lead.stage == Stage.do_not_contact and to not in (Stage.not_qualified,):
        raise ValueError("Lead is marked Do not contact; clear the suppression with a documented reason first.")
    s.add(StageHistory(lead=lead, from_stage=lead.stage.value if lead.stage else None, to_stage=to.value, by=by, note=note))
    lead.stage = to


# ---------------- storm matching ----------------

def haversine_miles(lat1, lon1, lat2, lon2) -> float:
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def match_storms_to_properties(s: Session, radius_miles: float = 3.0, since: date | None = None) -> int:
    """Attach storm evidence to every geocoded property within radius of a storm report.
    Uses a lat/lon bounding box first so it scales to county-sized property tables."""
    since = since or (date.today() - timedelta(days=540))
    storms = s.scalars(select(StormEvent).where(StormEvent.event_date >= since, StormEvent.lat.is_not(None))).all()
    dlat = radius_miles / 69.0
    attached = 0
    for ev in storms:
        dlon = radius_miles / (69.0 * max(0.2, math.cos(math.radians(ev.lat))))
        props = s.scalars(select(Property).where(
            Property.lat.between(ev.lat - dlat, ev.lat + dlat), Property.lon.between(ev.lon - dlon, ev.lon + dlon))).all()
        for p in props:
            dist = haversine_miles(ev.lat, ev.lon, p.lat, p.lon)
            if dist > radius_miles:
                continue
            mag = f'{ev.magnitude:.2f}" hail' if ev.event_type == "hail" and ev.magnitude else (
                f"{ev.magnitude:.0f} mph wind" if ev.magnitude else ev.event_type)
            add_evidence(
                s, p, kind=EvidenceKind.storm_verified if ev.verified else EvidenceKind.storm_unverified,
                summary=f"{ev.event_date.isoformat()} {mag} reported {dist:.1f} mi away ({ev.location or ev.county})",
                source_name=ev.source, source_ref=f"{ev.source}:{ev.source_ref}", source_url=ev.source_url,
                observed_on=ev.event_date, verified=ev.verified, confidence=0.9 if ev.verified else 0.4,
                detail={"event_type": ev.event_type, "magnitude": ev.magnitude, "distance_miles": round(dist, 2),
                        "storm_event_id": ev.id})
            attached += 1
    s.flush()
    return attached


def rescore_all(s: Session, today: date | None = None) -> int:
    n = 0
    for p in s.scalars(select(Property)).all():
        rescore(s, p, today)
        n += 1
    s.commit()
    return n
