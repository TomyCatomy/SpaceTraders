"""From ships by role to the params of the kind's job factory (pure): the factory takes one ship and the others by
name in its params (`buyers`, `probes`, `transports`, the sites' extractors), so a start is one state."""
from typing import Any

from actors.operations.plan import Slot
from runtime.state.members import AllocationError

Slots = dict[str, list[Slot]]


def job_params(kind: str, params: dict[str, Any], slots: Slots) -> tuple[str, dict[str, Any]]:
    """The ship to offer the job factory and the params that name every other ship, for a kind that is not a pool."""
    names = {role: [slot.ship for slot in found] for role, found in slots.items()}
    out = dict(params)
    if kind == "extraction":
        return _extraction(out, slots)
    if kind in ("contract", "supply_market"):
        out["buyers"] = [*params.get("buyers", []), *names.get("buyer", [])]
        return names["command"][0], out
    for role, key in (("buyer", "buyers"), ("probe", "probes")):  # gate buyers, explore probes: the first leads
        if role in names and kind in ("gate", "explore"):
            out[key] = [*params.get(key, []), *names[role][1:]]
            return names[role][0], out
    only = next(iter(names.values()))  # survey, station: one ship
    return only[0], out


def _extraction(params: dict[str, Any], slots: Slots) -> tuple[str, dict[str, Any]]:
    """Sites: the operator's specs (and a spec for any `site` only a ship names), each with its extractors, store and
    surveyor from the roles; sites left with no extractor wait for the ships bought for them."""
    specs = [dict(spec) for spec in params.get("sites", [])]
    for role in ("extractor", "store", "surveyor"):
        for slot in slots.get(role, []):
            spec = _spec(specs, slot)
            if role == "extractor":
                spec["extractors"] = [*_named(spec), slot.ship]
            else:
                spec[role] = spec.get(role) or slot.ship
    kept = [spec for spec in specs if _named(spec)]
    if not kept:
        raise AllocationError("an extraction needs an extractor at a site: list one with its `site`")
    lead = _named(kept[0])[0]
    return lead, {**params, "sites": kept,
                  "transports": [*params.get("transports", []), *(s.ship for s in slots.get("transport", []))]}


def _named(spec: dict[str, Any]) -> list[str]:
    return list(spec.get("extractors") or ([spec["extractor"]] if spec.get("extractor") else []))


def _spec(specs: list[dict[str, Any]], slot: Slot) -> dict[str, Any]:
    """The site spec a ship belongs to: its `site` (with several specs of one waypoint, such as two `auto` sites, its
    `mode` tells them apart), or the only spec; a new one for a site nobody described."""
    if slot.site is None:
        if len(specs) != 1:
            raise AllocationError(f"{slot.ship} needs a `site`: the operation has {len(specs)} sites")
        return specs[0]
    same = [spec for spec in specs if spec.get("waypoint", "auto") == slot.site]
    if len(same) > 1 and slot.mode:
        same = [spec for spec in same if spec.get("mode") == slot.mode] or same
    if same:
        return same[0]
    specs.append({"waypoint": slot.site, **({"mode": slot.mode} if slot.mode else {})})
    return specs[-1]
