"""The `station` job: travel to a waypoint and stay there, or hand the ship over there (`then`)."""
from typing import Any

from pydantic import TypeAdapter

from actors.jobs.context import JobContext, ShipInfo
from actors.jobs.registry import JOBS
from actors.jump import jump_path, known_links, system_of
from actors.station import StationState
from actors.travel import TravelState
from runtime.state import BaseState, HandJob, Then

_THEN = TypeAdapter(Then)
_STAY = ("waypoint", "stay", "unique", "dock")


def station(ship: ShipInfo, params: dict[str, Any], context: JobContext | None = None) -> BaseState | None:
    """Keep a ship at `params["waypoint"]`: travel there unless it is there or on its way. With `params["stay"]`
    the ship is kept there until cancelled (`unique` declines when another ship stays there). A
    waypoint in another
    system needs `params["jump"]` (TravelTo `allow_jump`: through our gate, one jump; with `params["via"]`, the
    gates of a path of several jumps, in turn; without it they are taken from the cache's links; `stay` in another
    system takes `jump` too: a trip, then the stay). With `params["then"]`
    (`{job, params}` or `{hold: true}`, as for bought ships) the ship is handed over there when the trip ends."""
    waypoint, dock, jump = params["waypoint"], params.get("dock", True), bool(params.get("jump", False))
    then = params.get("then")
    if params.get("stay"):
        if not jump or system_of(waypoint) == ship.system:
            from actors.stay import stay_job  # here: actors.stay imports this package
            return stay_job(ship, params, context)
        then = {"job": "station", "params": {k: params[k] for k in _STAY if k in params}}  # get there, then stay
    via = [str(gate) for gate in params.get("via") or []]
    if jump and not via:
        via = _gates(ship.system, system_of(waypoint), context)
    if then is not None:
        return StationState(ship=ship.symbol, dest=waypoint, dock=dock, allow_jump=jump, via=via,
                            then=_then(then), info=ship.model_dump(mode="json", exclude={"can_survey"}))
    if ship.waypoint == waypoint:
        return None
    return TravelState(ship=ship.symbol, dest=waypoint, dock=dock, allow_jump=jump, via=via)


def _gates(here: str, there: str, context: JobContext | None) -> list[str]:
    """The gates of a path of several jumps the cache knows ([]: one jump, which the trip finds itself)."""
    reader = None if context is None else context.reader
    if reader is None or here == there or not hasattr(reader, "known_systems"):
        return []
    links = known_links(reader, reader.known_systems())
    path = jump_path(links, here, there, len(links))
    return [link.dest for link in path] if path and len(path) > 1 else []


def _then(raw: Any) -> Then:
    """`then` as a bought ship's: a job (of a registered kind) or a hold; a running actor is checked by the
    dispatcher (`planned_handovers`) before the job starts."""
    then = _THEN.validate_python(raw)
    if isinstance(then, HandJob) and then.job not in JOBS:
        raise ValueError(f"then: unknown job kind {then.job!r}")
    return then


JOBS.register("station", station, "travel to params.waypoint (dock: params.dock, default true; jump: true to go "
                                  "through the gate to another system) and stay there; then: {job, params} or "
                                  "{hold: true} hands the ship over there when the trip ends; stay: true keeps it "
                                  "there until cancelled (`unique`: one ship per waypoint)", wants_context=True)
