"""Weather intelligence: NOAA SPC local storm reports (ground-truth) and NWS alerts (area warnings).

SPC CSV formats (filtered reports):
  hail:    Time,Size,Location,County,State,Lat,Lon,Comments   (Size in hundredths of an inch)
  wind:    Time,Speed,Location,County,State,Lat,Lon,Comments  (Speed mph or 'UNK')
  torn:    Time,F_Scale,Location,County,State,Lat,Lon,Comments
A storm REPORT confirms severe weather occurred near a point. It does NOT confirm damage to any
particular roof - downstream copy must say "inspection opportunity", never "your roof is damaged".
"""
from __future__ import annotations

import csv
import io
from datetime import date

from . import client

STATES = {"MD", "VA", "DC"}
# Bounding box around the DC metro service area (with margin).
BBOX = {"lat_min": 38.3, "lat_max": 39.8, "lon_min": -78.1, "lon_max": -76.2}
SPC_URL = "https://www.spc.noaa.gov/climo/reports/{yymmdd}_rpts_filtered_{kind}.csv"


def in_service_area(lat: float | None, lon: float | None) -> bool:
    return lat is not None and lon is not None and BBOX["lat_min"] <= lat <= BBOX["lat_max"] and \
        BBOX["lon_min"] <= lon <= BBOX["lon_max"]


def parse_spc_csv(text: str, kind: str, day: date) -> list[dict]:
    out = []
    reader = csv.DictReader(io.StringIO(text))
    for i, row in enumerate(reader):
        try:
            lat, lon = float(row["Lat"]), float(row["Lon"])
        except (KeyError, ValueError):
            continue
        if row.get("State") not in STATES or not in_service_area(lat, lon):
            continue
        mag = None
        if kind == "hail":
            try:
                mag = int(row["Size"]) / 100.0
            except (KeyError, ValueError):
                pass
            event_type = "hail"
        elif kind == "wind":
            sp = (row.get("Speed") or "").strip()
            mag = float(sp) if sp.isdigit() else None
            event_type = "wind"
        else:
            event_type = "tornado"
        out.append({
            "event_date": day, "event_type": event_type, "magnitude": mag, "lat": lat, "lon": lon,
            "location": row.get("Location"), "county": row.get("County"), "state": row.get("State"),
            "verified": True, "source": "NOAA SPC",
            "source_ref": f"{day:%Y%m%d}-{kind}-{row.get('Time')}-{lat:.3f},{lon:.3f}",
            "source_url": SPC_URL.format(yymmdd=f"{day:%y%m%d}", kind=kind),
            "comments": row.get("Comments"),
        })
    return out


def is_severe(ev: dict, hail_in: float = 1.0, wind_mph: float = 58) -> bool:
    if ev["event_type"] == "tornado":
        return True
    if ev["event_type"] == "hail":
        return (ev["magnitude"] or 0) >= hail_in
    if ev["event_type"] == "wind":
        # Reports without a measured speed are still severe-wind reports (damage-based estimates).
        return ev["magnitude"] is None or ev["magnitude"] >= wind_mph
    return False


def fetch_spc_day(day: date) -> list[dict]:
    events = []
    with client() as c:
        for kind in ("hail", "wind", "torn"):
            r = c.get(SPC_URL.format(yymmdd=f"{day:%y%m%d}", kind=kind))
            if r.status_code == 404:
                continue
            r.raise_for_status()
            events += parse_spc_csv(r.text, kind, day)
    for e in events:
        e["severe"] = is_severe(e)
    return events


def fetch_nws_alerts() -> list[dict]:
    """Active severe thunderstorm / tornado warnings for MD, VA, DC (area-level, unverified)."""
    with client() as c:
        r = c.get("https://api.weather.gov/alerts/active", params={"area": "MD,VA,DC"},
                  headers={"Accept": "application/geo+json"})
        r.raise_for_status()
        data = r.json()
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        if p.get("event") not in ("Severe Thunderstorm Warning", "Tornado Warning"):
            continue
        geom = f.get("geometry") or {}
        lat = lon = None
        if geom.get("type") == "Polygon":
            ring = geom["coordinates"][0]
            lon = sum(pt[0] for pt in ring) / len(ring)
            lat = sum(pt[1] for pt in ring) / len(ring)
        if not in_service_area(lat, lon):
            continue
        params = p.get("parameters") or {}
        hail = (params.get("maxHailSize") or [None])[0]
        wind = (params.get("maxWindGust") or [None])[0]
        out.append({
            "event_date": date.fromisoformat(p["sent"][:10]), "event_type": "warning",
            "magnitude": None, "lat": lat, "lon": lon, "location": p.get("areaDesc", "")[:120],
            "county": None, "state": None, "verified": False, "severe": False, "source": "NWS",
            "source_ref": p.get("id", f.get("id")), "source_url": f.get("id"),
            "comments": f"{p.get('event')}: hail {hail} wind {wind}",
        })
    return out
