"""Ingestion: turn source records into deduplicated properties + evidence, then score them."""
from __future__ import annotations

import csv
import re
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .address import address_key
from .config import county_state, sources_config
from .db import EvidenceKind, Property, StormEvent, TractStat, utcnow
from .leads import add_evidence, rescore, upsert_property
from .sources import arcgis, census, socrata, storms

# ---------------- parsing helpers ----------------

def parse_date(v) -> date | None:
    if v in (None, "", 0):
        return None
    if isinstance(v, (int, float)) and v > 10_000_000_000:  # ArcGIS epoch milliseconds
        return datetime.utcfromtimestamp(v / 1000).date()
    s = str(v).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        pass
    for fmt in ("%m/%d/%Y", "%Y%m%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(s.split(" ")[0], fmt).date()
        except ValueError:
            continue
    return None


def _int(v) -> int | None:
    try:
        x = int(float(v))
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def classify_property(land_use: str | None, residential_type: str | None = None) -> str:
    t = f"{land_use or ''} {residential_type or ''}".upper()
    if residential_type and residential_type.upper() == "SF":
        return "single_family"
    if re.search(r"TOWN ?HOUSE|\bTH\b|ROW", t):
        return "townhouse"
    if "CONDO" in t:
        return "condo"
    if re.search(r"APART|MULTI|DUPLEX|TRIPLEX", t):
        return "multi_family"
    if re.search(r"SINGLE|DETACHED|RESIDENTIAL|\bSFD\b|DWELLING", t):
        return "single_family"
    return "other" if t.strip() else "unknown"


def occupancy_from_md_ooi(code: str | None) -> tuple[str, str | None]:
    if not code:
        return "unknown", None
    c = str(code).strip().upper()
    if c == "H":
        return "owner_occupied", "MD SDAT owner-occupancy indicator = H (principal residence)"
    if c == "N":
        return "rental", "MD SDAT owner-occupancy indicator = N (not principal residence; may be rental/second home/vacant)"
    return "unknown", None


def map_parcel(rec: dict, src_name: str, fmap: dict, county_fips: str) -> dict | None:
    g = lambda k: rec.get(fmap[k]) if k in fmap else None  # noqa: E731
    addr = (g("address_line") or "").strip()
    if not addr:
        return None
    occ, basis = occupancy_from_md_ooi(g("owner_occupancy_code"))
    return {
        "parcel_id": str(g("parcel_id")).strip() if g("parcel_id") else None,
        "address_line": addr, "city": g("city"), "zip": g("zip"), "county_fips": county_fips,
        "state": county_state(county_fips), "year_built": _int(g("year_built")), "sqft": _int(g("sqft")),
        "property_class": classify_property(g("land_use"), g("residential_type")),
        "occupancy": occ, "occupancy_basis": basis, "last_sale_date": parse_date(g("last_sale_date")),
        "lat": rec.get("_lat") or _float(g("lat")), "lon": rec.get("_lon") or _float(g("lon")),
        "_source": src_name,
    }


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def ingest_parcel_records(s: Session, records, src_name: str, src_url: str, fmap: dict, county_fips: str,
                          only_classes=("single_family", "townhouse")) -> dict:
    stats = {"seen": 0, "created": 0, "updated": 0, "skipped": 0}
    for rec in records:
        stats["seen"] += 1
        d = map_parcel(rec, src_name, fmap, county_fips)
        if not d or d["property_class"] not in only_classes:
            stats["skipped"] += 1
            continue
        p, created = upsert_property(s, d)
        stats["created" if created else "updated"] += 1
        if d["year_built"]:
            add_evidence(s, p, kind=EvidenceKind.construction_year, summary=f"Year built {d['year_built']} per {src_name}",
                         source_name=src_name, source_url=src_url, source_ref=f"{d['parcel_id'] or p.address_key}:yb",
                         verified=True, confidence=0.9, detail={"year_built": d["year_built"]})
        if d["last_sale_date"]:
            add_evidence(s, p, kind=EvidenceKind.sale, summary=f"Deed transfer {d['last_sale_date']} per {src_name}",
                         source_name=src_name, source_url=src_url, source_ref=f"{d['parcel_id'] or p.address_key}:sale:{d['last_sale_date']}",
                         observed_on=d["last_sale_date"], verified=True, confidence=0.9)
        if stats["seen"] % 500 == 0:
            s.commit()
    s.commit()
    return stats


def ingest_parcels(s: Session, county_fips: str, adapter: str, max_records: int | None = None) -> dict:
    cfg = sources_config()[adapter]
    where = "1=1"
    if cfg.get("county_field"):
        where = f"{cfg['county_field']} = '{cfg['county_values'][county_fips]}'"
    if cfg.get("where_extra"):
        where += f" AND {cfg['where_extra']}"
    recs = arcgis.query(cfg["url"], where=where, max_records=max_records)
    return ingest_parcel_records(s, recs, cfg["description"], cfg["url"], cfg["field_map"], county_fips)


# ---------------- permits ----------------
ROOF_RE = re.compile(r"\bRE-?ROOF|\bROOF(ING)?\b.*\b(REPLAC|NEW|TEAR|INSTALL|SHINGLE)|\bSHINGLE", re.I)
GUTTER_RE = re.compile(r"\bGUTTER|DOWNSPOUT", re.I)
NEWCON_RE = re.compile(r"NEW (SINGLE|SFD|DWELLING|HOUSE|HOME|CONSTRUCTION)", re.I)
RENO_RE = re.compile(r"\b(ADDITION|ALTERATION|RENOVAT|REMODEL|DECK|KITCHEN|BASEMENT|INTERIOR)", re.I)


def classify_permit(description: str, work_type: str | None = None) -> str | None:
    t = f"{description or ''} {work_type or ''}"
    if ROOF_RE.search(t):
        return "roof"
    if GUTTER_RE.search(t):
        return "gutter"
    if NEWCON_RE.search(t):
        return "new_construction"
    if RENO_RE.search(t):
        return "renovation"
    return None


def ingest_permit_records(s: Session, records, src_name: str, src_url: str, fmap: dict, county_fips: str) -> dict:
    stats = {"seen": 0, "matched": 0, "unmatched": 0, "ignored": 0}
    now = utcnow()
    for rec in records:
        stats["seen"] += 1
        g = lambda k: rec.get(fmap[k]) if k in fmap else None  # noqa: E731
        kind = classify_permit(g("description") or "", g("work_type"))
        if not kind:
            stats["ignored"] += 1
            continue
        key = address_key(g("address_line") or "", g("zip"))
        p = s.scalar(select(Property).where(Property.address_key == key))
        issued = parse_date(g("issued_date"))
        if not p:
            stats["unmatched"] += 1
            if kind != "new_construction":
                continue
            p, _ = upsert_property(s, {"address_line": g("address_line"), "zip": g("zip"), "county_fips": county_fips,
                                       "state": county_state(county_fips), "property_class": "single_family",
                                       "year_built": issued.year if issued else None})
        stats["matched"] += 1
        ek = {"roof": EvidenceKind.roof_permit, "gutter": EvidenceKind.gutter_permit,
              "new_construction": EvidenceKind.new_construction_permit, "renovation": EvidenceKind.renovation_permit}[kind]
        add_evidence(s, p, kind=ek, summary=f"{kind.replace('_', ' ').title()} permit {g('permit_id')} issued {issued}: {(g('description') or '')[:120]}",
                     source_name=src_name, source_url=src_url, source_ref=str(g("permit_id")), observed_on=issued,
                     verified=True, confidence=0.95, detail={"description": g("description")})
        if kind == "roof" and issued and (not p.last_roof_permit or issued > p.last_roof_permit):
            p.last_roof_permit = issued
        if kind == "gutter" and issued and (not p.last_gutter_permit or issued > p.last_gutter_permit):
            p.last_gutter_permit = issued
        p.permits_checked_at = now
    s.commit()
    return stats


def ingest_permits(s: Session, source: str, since: date | None = None, max_records: int | None = None) -> dict:
    cfg = sources_config()[source]
    fm = cfg["field_map"]
    if cfg["kind"] == "socrata":
        where = f"{fm['issued_date']} >= '{since.isoformat()}'" if since else None
        recs = socrata.query(cfg["domain"], cfg["dataset_id"], where=where, max_records=max_records)
        url = f"https://{cfg['domain']}/d/{cfg['dataset_id']}"
    else:
        where = f"{fm['issued_date']} >= DATE '{since.isoformat()}'" if since else "1=1"
        recs = arcgis.query(cfg["url"], where=where, max_records=max_records)
        url = cfg["url"]
    stats = ingest_permit_records(s, recs, cfg["description"], url, fm, cfg["county_fips"])
    # A full permit pull means "no roof permit found" is now meaningful for that county.
    if since is None:
        for p in s.scalars(select(Property).where(Property.county_fips == cfg["county_fips"])):
            p.permits_checked_at = p.permits_checked_at or utcnow()
        s.commit()
    return stats


# ---------------- storms ----------------

def save_storm_events(s: Session, events: list[dict]) -> int:
    n = 0
    for e in events:
        exists = s.scalar(select(StormEvent).where(StormEvent.source == e["source"], StormEvent.source_ref == e["source_ref"]))
        if exists:
            continue
        s.add(StormEvent(**{k: v for k, v in e.items() if hasattr(StormEvent, k)}))
        n += 1
    s.commit()
    return n


def ingest_storms_for_day(s: Session, day: date) -> int:
    return save_storm_events(s, storms.fetch_spc_day(day))


# ---------------- census ----------------

def save_tracts(s: Session, tracts: list[dict]) -> int:
    for t in tracts:
        row = s.get(TractStat, t["geoid"]) or TractStat(geoid=t["geoid"])
        for k, v in t.items():
            setattr(row, k, v)
        row.collected_at = utcnow()
        s.add(row)
    s.commit()
    return len(tracts)


def ingest_census(s: Session, county_fips: str, year: int = 2023) -> int:
    return save_tracts(s, census.fetch_tracts(county_fips, year))


# ---------------- CSV import (licensed provider exports, manual research lists) ----------------
CSV_FIELDS = ["address_line", "city", "state", "zip", "county_fips", "parcel_id", "year_built", "sqft",
              "property_class", "occupancy", "last_sale_date", "lat", "lon"]


def import_properties_csv(s: Session, path: Path, source_name: str, source_url: str | None = None) -> dict:
    stats = {"rows": 0, "created": 0, "updated": 0}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            stats["rows"] += 1
            d = {k: (row.get(k) or None) for k in CSV_FIELDS}
            d["year_built"], d["sqft"] = _int(d["year_built"]), _int(d["sqft"])
            d["lat"], d["lon"] = _float(d["lat"]), _float(d["lon"])
            d["last_sale_date"] = parse_date(d["last_sale_date"])
            d["property_class"] = d["property_class"] or "unknown"
            d["occupancy"] = d["occupancy"] or "unknown"
            if d["occupancy"] != "unknown":
                d["occupancy_basis"] = f"provided by {source_name}"
            p, created = upsert_property(s, d)
            stats["created" if created else "updated"] += 1
            ref = d["parcel_id"] or p.address_key
            if d["year_built"]:
                add_evidence(s, p, kind=EvidenceKind.construction_year, summary=f"Year built {d['year_built']} per {source_name}",
                             source_name=source_name, source_url=source_url, source_ref=f"{ref}:yb", verified=True,
                             confidence=0.8, detail={"year_built": d["year_built"]})
            if d["last_sale_date"]:
                add_evidence(s, p, kind=EvidenceKind.sale, summary=f"Sale {d['last_sale_date']} per {source_name}",
                             source_name=source_name, source_url=source_url, source_ref=f"{ref}:sale:{d['last_sale_date']}",
                             observed_on=d["last_sale_date"], verified=True, confidence=0.8)
    s.commit()
    return stats


def score_all(s: Session) -> int:
    n = 0
    for p in s.scalars(select(Property)).all():
        rescore(s, p)
        n += 1
    s.commit()
    return n


def check_sources() -> list[dict]:
    """Probe each configured ArcGIS source and compare its fields with our field map."""
    out = []
    for name, cfg in sources_config().items():
        if cfg.get("kind") != "arcgis":
            continue
        try:
            info = arcgis.layer_info(cfg["url"])
            fields = {f["name"] for f in info.get("fields", [])}
            missing = [v for v in cfg["field_map"].values() if v not in fields]
            out.append({"source": name, "ok": not missing and bool(fields), "missing_fields": missing,
                        "layer": info.get("name")})
        except Exception as e:  # noqa: BLE001 - report, don't crash the check
            out.append({"source": name, "ok": False, "error": str(e)[:200]})
    return out
