"""States saved when sites had a store ship: the store leaves the extraction, selling what it holds first."""
from typing import Any


def drop_stores(data: Any) -> Any:
    """A stored extraction with stores: each store (and retiring ship) becomes a leaving transport in `selling_off`,
    so it sells its cargo once and is then free. Nothing is jettisoned."""
    if not isinstance(data, dict):
        return data
    sites = [s for s in data.get("sites") or [] if isinstance(s, dict) and ("store" in s or "want_store" in s)]
    ships = [x for s in sites for x in [s.get("store"), *(s.get("retiring") or [])] if x]
    if not ships:
        return data
    sites_now = [{k: v for k, v in s.items() if k not in ("store", "want_store", "retiring")} if s in sites else s
                 for s in data["sites"]]
    return {**data, "sites": sites_now, "transports": [*(data.get("transports") or []), *ships],
            "leaving": {**(data.get("leaving") or {}), **{ship: None for ship in ships}},
            "selling_off": [*(data.get("selling_off") or []), *ships]}
