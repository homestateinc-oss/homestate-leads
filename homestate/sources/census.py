"""US Census ACS 5-year tract statistics -> neighborhood (tract) opportunity scores.

Variables:
  B25001_001E housing units          B25035_001E median year structure built
  B25003_001E occupied units         B25003_002E owner-occupied units
  B25024_001E units in structure     B25024_002E 1-unit detached
  B25077_001E median home value
"""
from __future__ import annotations

from . import client
from ..config import settings

VARS = ["NAME", "B25001_001E", "B25035_001E", "B25003_001E", "B25003_002E", "B25024_001E", "B25024_002E", "B25077_001E"]


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x < 0 else x  # ACS uses large negative sentinels for missing values


def fetch_tracts(county_fips: str, year: int = 2023) -> list[dict]:
    key = settings().census_api_key
    if not key:
        raise RuntimeError("CENSUS_API_KEY is not set (the Census API now requires a free key).")
    st, co = county_fips[:2], county_fips[2:]
    params = {"get": ",".join(VARS), "for": "tract:*", "in": f"state:{st} county:{co}", "key": key}
    with client() as c:
        r = c.get(f"https://api.census.gov/data/{year}/acs/acs5", params=params)
        r.raise_for_status()
        rows = r.json()
    return parse_rows(rows, county_fips, year)


def parse_rows(rows: list[list[str]], county_fips: str, year: int) -> list[dict]:
    header, out = rows[0], []
    for raw in rows[1:]:
        d = dict(zip(header, raw))
        units, occ, own = _num(d["B25001_001E"]), _num(d["B25003_001E"]), _num(d["B25003_002E"])
        tot, sfd = _num(d["B25024_001E"]), _num(d["B25024_002E"])
        myb = _num(d["B25035_001E"])
        out.append({
            "geoid": d["state"] + d["county"] + d["tract"], "county_fips": county_fips, "name": d["NAME"],
            "acs_year": year, "housing_units": int(units) if units else None,
            "median_year_built": int(myb) if myb else None,
            "owner_occupied_rate": round(own / occ, 3) if own is not None and occ else None,
            "single_family_detached_share": round(sfd / tot, 3) if sfd is not None and tot else None,
            "median_home_value": int(_num(d["B25077_001E"])) if _num(d["B25077_001E"]) else None,
        })
    for t in out:
        t["area_score"] = area_score(t, current_year=year + 2)
    return out


def area_score(t: dict, current_year: int) -> int:
    """0-100 neighborhood replacement-demand index (marketing targeting, NOT a property lead score).
    Housing stock age 45, single-family share 25, owner occupancy 20, density of homes 10."""
    s = 0.0
    if t.get("median_year_built"):
        age = current_year - t["median_year_built"]
        s += 45 * max(0.0, min(1.0, (age - 15) / 30))  # 15y -> 0, 45y+ -> full
    s += 25 * (t.get("single_family_detached_share") or 0)
    s += 20 * (t.get("owner_occupied_rate") or 0)
    s += 10 * min(1.0, (t.get("housing_units") or 0) / 2500)
    return int(round(s))
