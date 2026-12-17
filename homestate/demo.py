"""Synthetic demo data so the dashboard can be explored before real sources are connected.

Every demo row is clearly marked: addresses use fictional 'Demo' street names, the source is
'DEMO DATA (synthetic)', and no real person's name or contact details are used. Never load demo
data into the production database.
"""
from __future__ import annotations

import random
from datetime import date, timedelta

from .db import EvidenceKind, Stage
from .intake import Inquiry, create_inbound_lead
from .leads import add_evidence, match_storms_to_properties, move_stage, rescore, sync_territories, upsert_property
from .ingest import save_storm_events, save_tracts

DEMO_SRC = "DEMO DATA (synthetic)"
COUNTIES = {  # fips: (state, zips, center lat, lon)
    "24031": ("MD", ["20850", "20852", "20854", "20878", "20906", "20817"], 39.10, -77.17),
    "24027": ("MD", ["21042", "21044", "21045", "21043"], 39.24, -76.87),
    "51059": ("VA", ["22030", "22031", "22101", "22152", "20171"], 38.84, -77.30),
    "51013": ("VA", ["22201", "22203", "22205", "22207"], 38.88, -77.11),
    "24033": ("MD", ["20715", "20716", "20772"], 38.90, -76.83),
    "51107": ("VA", ["20147", "20148", "20176"], 39.05, -77.55),
}
STREETS = ["Demo Oak", "Demo Maple", "Demo Birch", "Demo Cedar", "Demo Laurel", "Demo Hickory", "Demo Willow", "Demo Chestnut"]
SUFFIX = ["Dr", "Ln", "Ct", "Rd", "Way", "Pl"]


def load(s, n_properties: int = 400, seed: int = 7) -> dict:
    rnd = random.Random(seed)
    sync_territories(s)
    today = date.today()
    props = []
    for i in range(n_properties):
        fips = rnd.choices(list(COUNTIES), weights=[30, 18, 30, 12, 5, 5])[0]
        st, zips, lat0, lon0 = COUNTIES[fips]
        yb = rnd.choices([rnd.randint(1955, 1979), rnd.randint(1980, 1999), rnd.randint(2000, 2012), rnd.randint(2013, 2024)],
                         weights=[25, 40, 25, 10])[0]
        sale = today - timedelta(days=rnd.randint(30, 8000)) if rnd.random() < 0.9 else None
        roof_permit = None
        if yb < 2004 and rnd.random() < 0.35:
            roof_permit = today - timedelta(days=rnd.randint(365, 365 * 18))
        d = {"address_line": f"{rnd.randint(100, 9999)} {rnd.choice(STREETS)} {rnd.choice(SUFFIX)}", "zip": rnd.choice(zips),
             "county_fips": fips, "state": st, "parcel_id": f"DEMO-{fips}-{i:05d}", "year_built": yb,
             "sqft": rnd.randint(1200, 4800), "property_class": rnd.choices(["single_family", "townhouse"], [75, 25])[0],
             "occupancy": rnd.choices(["owner_occupied", "rental", "unknown"], [75, 15, 10])[0],
             "occupancy_basis": DEMO_SRC, "last_sale_date": sale, "last_roof_permit": roof_permit,
             "lat": lat0 + rnd.uniform(-0.12, 0.12), "lon": lon0 + rnd.uniform(-0.12, 0.12),
             "permits_checked_at": None}
        p, _ = upsert_property(s, d)
        p.permits_checked_at = p.created_at if fips in ("24031", "11001") else None
        add_evidence(s, p, kind=EvidenceKind.construction_year, summary=f"Year built {yb} ({DEMO_SRC})",
                     source_name=DEMO_SRC, source_ref=f"{d['parcel_id']}:yb", verified=True, confidence=0.9)
        if roof_permit:
            add_evidence(s, p, kind=EvidenceKind.roof_permit, summary=f"Roof permit issued {roof_permit} ({DEMO_SRC})",
                         source_name=DEMO_SRC, source_ref=f"{d['parcel_id']}:roof", observed_on=roof_permit, verified=True)
        if sale:
            add_evidence(s, p, kind=EvidenceKind.sale, summary=f"Deed transfer {sale} ({DEMO_SRC})", source_name=DEMO_SRC,
                         source_ref=f"{d['parcel_id']}:sale", observed_on=sale, verified=True)
        props.append(p)
    s.commit()

    # Two demo storm reports (Montgomery hail, Fairfax wind).
    storms = [
        {"event_date": today - timedelta(days=12), "event_type": "hail", "magnitude": 1.25, "lat": 39.09, "lon": -77.18,
         "location": "Demo hail point", "county": "MONTGOMERY", "state": "MD", "verified": True, "severe": True,
         "source": DEMO_SRC, "source_ref": "demo-hail-1", "source_url": None, "comments": "Synthetic demo report"},
        {"event_date": today - timedelta(days=40), "event_type": "wind", "magnitude": 65, "lat": 38.85, "lon": -77.29,
         "location": "Demo wind point", "county": "FAIRFAX", "state": "VA", "verified": True, "severe": True,
         "source": DEMO_SRC, "source_ref": "demo-wind-1", "source_url": None, "comments": "Synthetic demo report"},
        {"event_date": today - timedelta(days=5), "event_type": "warning", "magnitude": None, "lat": 39.23, "lon": -76.88,
         "location": "Demo warning area", "county": "HOWARD", "state": "MD", "verified": False, "severe": False,
         "source": DEMO_SRC, "source_ref": "demo-warn-1", "source_url": None, "comments": "Synthetic demo warning"},
    ]
    save_storm_events(s, storms)
    match_storms_to_properties(s, 3.0)
    for p in props:
        rescore(s, p)
    s.commit()

    # Inbound requests (fictional people, 555-01xx numbers reserved for fiction).
    inbound = [("roof", "Demo Homeowner A", "3015550101", True), ("both", "Demo Homeowner B", "7035550102", False),
               ("gutter", "Demo Homeowner C", "2405550103", False), ("roof", "Demo Homeowner D", "5715550104", True)]
    for i, (svc, name, phone, leak) in enumerate(inbound):
        p = props[(i * 37) % len(props)]
        create_inbound_lead(s, Inquiry(service=svc, address_line=p.address_line, zip=p.zip, name=name, phone=phone,
                                       email=f"demo{i}@example.com", source="inbound_form", campaign="Demo landing page",
                                       leak=leak, preferred_date="Weekday mornings", capture_url="demo"))
    # Some outcomes so financial KPIs have values.
    leads = sorted((p.lead for p in props if p.lead), key=lambda l: -l.score)
    for j, l in enumerate(leads[:24]):
        for st in (Stage.validated, Stage.permission_verified, Stage.contacted, Stage.interested, Stage.inspection_scheduled):
            move_stage(s, l, st, by="demo")
        if j % 3 == 0:
            move_stage(s, l, Stage.inspection_completed, by="demo")
            move_stage(s, l, Stage.estimate_delivered, by="demo")
            won = j % 2 == 0
            move_stage(s, l, Stage.won if won else Stage.lost, by="demo")
            if won:
                l.actual_value, l.service_won = rnd.choice([14800, 17200, 21500, 3600]), "roof"
    s.commit()

    tracts = []
    for fips, (st, zips, lat0, lon0) in COUNTIES.items():
        for k in range(6):
            t = {"geoid": f"{fips}{900000 + k:06d}", "county_fips": fips, "name": f"Demo Tract {k + 1}, {fips} (synthetic)",
                 "acs_year": 2023, "housing_units": rnd.randint(900, 3200), "median_year_built": rnd.randint(1958, 2008),
                 "owner_occupied_rate": round(rnd.uniform(0.45, 0.95), 2),
                 "single_family_detached_share": round(rnd.uniform(0.2, 0.92), 2),
                 "median_home_value": rnd.randint(380, 1400) * 1000}
            from .sources.census import area_score
            t["area_score"] = area_score(t, 2025)
            tracts.append(t)
    save_tracts(s, tracts)
    return {"properties": len(props), "storms": len(storms), "inbound": len(inbound), "tracts": len(tracts)}
