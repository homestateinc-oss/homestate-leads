from datetime import date
from pathlib import Path

from homestate.ingest import classify_permit, classify_property, ingest_parcel_records, ingest_permit_records, save_storm_events
from homestate.leads import match_storms_to_properties, rescore
from homestate.sources.census import parse_rows
from homestate.sources.storms import is_severe, parse_spc_csv

FIX = Path(__file__).parent / "fixtures"


def test_spc_parse_filters_to_service_area():
    evs = parse_spc_csv((FIX / "spc_hail.csv").read_text(), "hail", date(2026, 5, 1))
    assert [e["county"] for e in evs] == ["Montgomery", "Howard"]
    assert evs[0]["magnitude"] == 1.25 and is_severe(evs[0])


def test_permit_classifier():
    assert classify_permit("RE-ROOF SFD tear off and replace shingles") == "roof"
    assert classify_permit("Install new seamless gutters") == "gutter"
    assert classify_permit("Kitchen remodel") == "renovation"
    assert classify_permit("Electrical service upgrade") is None


def test_property_classifier():
    assert classify_property("Residential", "SF") == "single_family"
    assert classify_property("Townhouse") == "townhouse"
    assert classify_property("Condominium") == "condo"


def test_parcels_permits_storms_pipeline(s):
    fmap = {"parcel_id": "ACCTID", "address_line": "ADDRESS", "zip": "ZIPCODE", "year_built": "YEARBLT",
            "sqft": "SQFTSTRC", "land_use": "DESCLU", "residential_type": "RESITYP", "owner_occupancy_code": "OOI",
            "last_sale_date": "TRADATE"}
    recs = [{"ACCTID": "A1", "ADDRESS": "100 Oak Street", "ZIPCODE": "20850", "YEARBLT": 1972, "SQFTSTRC": 2200,
             "DESCLU": "Residential", "RESITYP": "SF", "OOI": "H", "TRADATE": "20250301", "_lat": 39.11, "_lon": -77.16},
            {"ACCTID": "A2", "ADDRESS": "102 Oak St", "ZIPCODE": "20850", "YEARBLT": 1972, "RESITYP": "CN",
             "DESCLU": "Condominium"},
            {"ACCTID": "A1", "ADDRESS": "100 OAK ST", "ZIPCODE": "20850", "YEARBLT": 1972, "RESITYP": "SF"}]  # duplicate
    st = ingest_parcel_records(s, recs, "SDAT test", "http://x", fmap, "24031")
    assert st == {"seen": 3, "created": 1, "updated": 1, "skipped": 1}
    pm = {"permit_id": "no", "address_line": "addr", "zip": "zip", "issued_date": "d", "description": "desc"}
    ingest_permit_records(s, [{"no": "P1", "addr": "100 OAK ST", "zip": "20850", "d": "2010-05-01", "desc": "Reroof"}],
                          "permits", "http://p", pm, "24031")
    save_storm_events(s, parse_spc_csv((FIX / "spc_hail.csv").read_text(), "hail", date.today()))
    assert match_storms_to_properties(s, 3.0) == 1
    from homestate.db import Property
    p = s.query(Property).one()
    assert p.occupancy == "owner_occupied" and p.last_roof_permit == date(2010, 5, 1)
    lead = rescore(s, p)
    kinds = {e.kind.value for e in p.evidence}
    assert {"construction_year", "sale", "roof_permit", "storm_verified"} <= kinds
    assert lead.score <= 74 and "Storm-related inspection opportunity" in lead.categories


def test_census_parse():
    rows = [["NAME", "B25001_001E", "B25035_001E", "B25003_001E", "B25003_002E", "B25024_001E", "B25024_002E",
             "B25077_001E", "state", "county", "tract"],
            ["Tract 1", "2000", "1968", "1900", "1600", "2000", "1500", "650000", "24", "031", "700100"],
            ["Tract 2", "10", "-666666666", "0", "0", "0", "0", "-666666666", "24", "031", "700200"]]
    t = parse_rows(rows, "24031", 2023)
    assert t[0]["geoid"] == "24031700100" and t[0]["owner_occupied_rate"] == 0.842 and t[0]["area_score"] > 60
    assert t[1]["median_year_built"] is None
