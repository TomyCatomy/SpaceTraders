"""The `station` job: travel to a waypoint and stay there, or hand the ship over there (`then`)."""
from typing import Any

from pydantic import TypeAdapter

from actors.jobs.context import JobContext, ShipInfo
from actors.jobs.registry import JOBS
from actors.station import StationState
from actors.travel import TravelState
from runtime.state import BaseState, HandJob, Then

_THEN = TypeAdapter(Then)


def station(ship: ShipInfo, params: dict[str, Any], context: JobContext | None = None) -> BaseState | None:
    """Keep a ship at `params["waypoint"]`: travel there unless it is there or on its way. With `params["stay"]`
    the ship is kept there until cancelled (`unique` declines when another ship stays there). A
    waypoint in another
    system needs `params["jump"]` (TravelTo `allow_jump`: through our gate, one jump; with `params["via"]`, the
    gates of a path of several jumps, in turn). With `params["then"]`
    (`{job, params}` or `{hold: true}`, as for bought ships) the ship is handed over there when the trip ends."""
    if params.get("stay"):
        from actors.stay import stay_job  # here: actors.stay imports this package
        return stay_job(ship, params, context)
    waypoint, dock, jump = params["waypoint"], params.get("dock", True), bool(params.get("jump", False))
    via = [str(gate) for gate in params.get("via") or []]
    if params.get("then") is not None:
        return StationState(ship=ship.symbol, dest=waypoint, dock=dock, allow_jump=jump, via=via,
                            then=_then(params["then"]), info=ship.model_dump(mode="json", exclude={"can_survey"}))
    if ship.waypoint == waypoint:
        return None
    return TravelState(ship=ship.symbol, dest=waypoint, dock=dock, allow_jump=jump, via=via)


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
