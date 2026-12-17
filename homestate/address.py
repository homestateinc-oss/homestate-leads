"""Address normalization for deduplication (USPS Publication 28 style abbreviations)."""
from __future__ import annotations

import re

SUFFIX = {
    "STREET": "ST", "STR": "ST", "AVENUE": "AVE", "AV": "AVE", "ROAD": "RD", "DRIVE": "DR", "DRV": "DR",
    "LANE": "LN", "COURT": "CT", "CIRCLE": "CIR", "BOULEVARD": "BLVD", "PLACE": "PL", "TERRACE": "TER",
    "PARKWAY": "PKWY", "HIGHWAY": "HWY", "WAY": "WAY", "TRAIL": "TRL", "SQUARE": "SQ", "PIKE": "PIKE",
    "TURNPIKE": "TPKE", "HILL": "HL", "HILLS": "HLS", "RIDGE": "RDG", "RUN": "RUN", "GLEN": "GLN",
    "GROVE": "GRV", "LOOP": "LOOP", "MEWS": "MEWS", "POINT": "PT", "VIEW": "VW", "CROSSING": "XING",
    "CRESCENT": "CRES", "COVE": "CV", "KNOLL": "KNL", "MANOR": "MNR", "PATH": "PATH",
}
DIRECTIONAL = {"NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
               "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW"}
UNIT_RE = re.compile(r"\b(APT|APARTMENT|UNIT|STE|SUITE|#)\s*([A-Z0-9-]+)\b")


def zip5(z: str | int | None) -> str | None:
    if z is None:
        return None
    digits = re.sub(r"\D", "", str(z))
    return digits[:5].zfill(5) if digits else None


def normalize_street(line: str) -> tuple[str, str | None]:
    """Return (normalized street line, unit) e.g. '12 North Main Street Apt 4' -> ('12 N MAIN ST', '4')."""
    s = (line or "").upper().replace(".", " ").replace(",", " ")
    unit = None
    m = UNIT_RE.search(s)
    if m:
        unit = m.group(2)
        s = s[: m.start()] + s[m.end():]
    s = re.sub(r"[^A-Z0-9# ]", " ", s)
    words = s.split()
    out = []
    for i, w in enumerate(words):
        if w in DIRECTIONAL and (i == 1 or i == len(words) - 1):
            out.append(DIRECTIONAL[w])
        elif w in SUFFIX and i >= 2:
            out.append(SUFFIX[w])
        else:
            out.append(w)
    # strip leading zeros on house numbers, collapse ranges like 12-14 -> 12
    if out and re.fullmatch(r"\d+(-\d+)?", out[0]):
        out[0] = str(int(out[0].split("-")[0]))
    return " ".join(out), unit


def address_key(line: str, zip_code: str | int | None) -> str:
    street, unit = normalize_street(line)
    key = f"{street}|{zip5(zip_code) or ''}"
    return f"{key}|{unit}" if unit else key


def normalize_phone(p: str | None) -> str | None:
    if not p:
        return None
    d = re.sub(r"\D", "", p)
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    return f"+1{d}" if len(d) == 10 else None


def normalize_email(e: str | None) -> str | None:
    if not e:
        return None
    e = e.strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", e) else None
