"""Where a bought ship is first needed (from `then` or `deliver_to`), and getting it there: a `station` trip first."""
from collections import Counter
from typing import Any

from actors.buy_ships.models import Target
from actors.buy_ships.state import Spot
from actors.jump import JumpLink, jump_path, system_of
from runtime.leases import SHIP_PREFIX
from runtime.state import HandActor, HandJob, Then


def order_targets(then: Then | list[Then] | None, deliver_to: str | None, supervisor: Any,
                  fleet: dict[str, Spot]) -> list[Target | None]:
    """One target per `then` entry (one for a single entry or none): `deliver_to` if given, else the entry's own."""
    entries = then if isinstance(then, list) else [then]
    if deliver_to is not None:
        return [Target(system=system_of(deliver_to), waypoint=deliver_to)] * len(entries)
    return [then_target(entry, supervisor, fleet) for entry in entries]


def then_target(then: Then | None, supervisor: Any, fleet: dict[str, Spot]) -> Target | None:
    """A job's `waypoint` param (a station's) or its first site's, an extraction role's `site`, a pool's system (where
    most of its ships are); None for a hold, no `then`, or a job that names no place."""
    if isinstance(then, HandJob):
        return _at(then.params.get("waypoint") or _first_site(then.params))
    if isinstance(then, HandActor):
        return _at(then.site) if then.site else _pool_system(then.actor, supervisor, fleet)
    return None


def delivered(then: Then | None, target: Target | None, yard: str, links: list[JumpLink], max_jumps: int,
              explicit: bool) -> Then | None:
    """`then` for a ship bought at `yard`: as is where its receiver is in the yard's system (it travels there itself),
    else a `station` job through the gates (`via`) to the target that hands the ship on to `then` on arrival (a
    station `then` just gets the gates). With `deliver_to` (`explicit`) also within the yard's system."""
    if target is None or target.waypoint == yard or (target.system == system_of(yard) and not explicit):
        return then
    path = jump_path(links, system_of(yard), target.system, max_jumps)
    if path is None:
        return then  # no known way: the receiver gets the ship where it is
    trip = {"jump": True, "via": [link.dest for link in path]} if path else {}
    if isinstance(then, HandJob) and then.job == "station":
        return HandJob(job="station", params={**then.params, **trip})
    params = {"waypoint": target.waypoint or path[-1].dest, **trip}
    if then is not None:
        params["then"] = then.model_dump(mode="json")
    return HandJob(job="station", params=params)


def _at(waypoint: Any) -> Target | None:
    return Target(system=system_of(waypoint), waypoint=waypoint) if isinstance(waypoint, str) else None


def _first_site(params: dict[str, Any]) -> str | None:
    sites = params.get("sites") or []
    return sites[0].get("waypoint") if sites and isinstance(sites[0], dict) else None


def _pool_system(actor: str, supervisor: Any, fleet: dict[str, Spot]) -> Target | None:
    state = supervisor.get(actor) if supervisor is not None else None
    ships = [c[len(SHIP_PREFIX):] for c in (state.claims() if state is not None else ()) if c.startswith(SHIP_PREFIX)]
    systems = Counter(fleet[s].system for s in ships if s in fleet)
    return Target(system=systems.most_common(1)[0][0]) if systems else None
