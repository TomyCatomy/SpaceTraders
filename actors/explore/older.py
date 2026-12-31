"""An exploration stored by an earlier version, brought up to date (before validation)."""
from typing import Any


def upgraded(data: Any) -> Any:
    """No `max_probes`, or a state from before probes per system were sized (no `reread_age`): updated."""
    if isinstance(data, dict) and data.get("max_probes", 0) is None:
        data = {key: value for key, value in data.items() if key != "max_probes"}
    if not isinstance(data, dict) or "status" not in data or {"probe_refresh", "reread_age"} & data.keys():
        return data
    fleet = dict(data.get("fleet") or {})
    if (ship := data.get("buying")) in fleet:
        rec = fleet[ship] if isinstance(fleet[ship], dict) else fleet[ship].model_dump()
        fleet[ship] = {**rec, "ordering": rec.get("supply") or 1}
    if data.get("max_probes") == 4:
        data = {key: value for key, value in data.items() if key != "max_probes"}
    return {**data, "fleet": fleet}
