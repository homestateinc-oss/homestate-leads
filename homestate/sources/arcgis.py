"""Generic ArcGIS REST FeatureServer/MapServer layer reader (used by most county GIS portals)."""
from __future__ import annotations

import time
from typing import Iterator

from . import client


def layer_info(url: str) -> dict:
    with client() as c:
        r = c.get(url, params={"f": "json"})
        r.raise_for_status()
        return r.json()


def query(url: str, where: str = "1=1", out_fields: str = "*", page_size: int = 1000,
          max_records: int | None = None, pause: float = 0.5) -> Iterator[dict]:
    """Yield feature attribute dicts (+ _lat/_lon when geometry is a point), paging with resultOffset."""
    offset, n = 0, 0
    with client() as c:
        while True:
            params = {"where": where, "outFields": out_fields, "f": "json", "outSR": 4326,
                      "returnGeometry": "true", "resultOffset": offset, "resultRecordCount": page_size}
            r = c.get(f"{url.rstrip('/')}/query", params=params)
            r.raise_for_status()
            data = r.json()
            if "error" in data:
                raise RuntimeError(f"ArcGIS error from {url}: {data['error']}")
            feats = data.get("features", [])
            for f in feats:
                attrs = dict(f.get("attributes") or {})
                g = f.get("geometry") or {}
                if "x" in g and "y" in g:
                    attrs["_lon"], attrs["_lat"] = g["x"], g["y"]
                yield attrs
                n += 1
                if max_records and n >= max_records:
                    return
            if not feats or not data.get("exceededTransferLimit", len(feats) == page_size):
                return
            offset += len(feats)
            time.sleep(pause)
