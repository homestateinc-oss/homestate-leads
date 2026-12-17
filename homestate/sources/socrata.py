"""Socrata (SODA) reader, used by dataMontgomery and several other public portals."""
from __future__ import annotations

import os
from typing import Iterator

from . import client


def query(domain: str, dataset_id: str, where: str | None = None, order: str | None = None,
          page_size: int = 5000, max_records: int | None = None) -> Iterator[dict]:
    headers = {}
    if os.environ.get("SOCRATA_APP_TOKEN"):
        headers["X-App-Token"] = os.environ["SOCRATA_APP_TOKEN"]
    offset, n = 0, 0
    with client() as c:
        while True:
            params = {"$limit": page_size, "$offset": offset}
            if where:
                params["$where"] = where
            if order:
                params["$order"] = order
            r = c.get(f"https://{domain}/resource/{dataset_id}.json", params=params, headers=headers)
            r.raise_for_status()
            rows = r.json()
            for row in rows:
                yield row
                n += 1
                if max_records and n >= max_records:
                    return
            if len(rows) < page_size:
                return
            offset += page_size
