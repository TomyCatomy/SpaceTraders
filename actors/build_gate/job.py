"""The `gate` job: supply our system's jump gate with this ship (and borrowed ones) until it is complete."""
from datetime import timedelta
from typing import Any

from actors.build_gate.state import DEFAULT_CREDIT_RESERVE, PRICE_MAX_AGE, BuildGateState
from actors.contract_plan import CONTRACT_TIME_VALUE
from actors.jobs import JOBS, JobContext, ShipInfo


def gate_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> BuildGateState | None:
    """
    Supply the construction of `gate` (default: the JUMP_GATE of the ship's system) until it is complete. Params (all
    optional): `gate`, `credit_reserve` (default DEFAULT_CREDIT_RESERVE), `max_unit_price` (one price for every
    material, or good -> price), `buyers` (more ship symbols), `borrow` (default 3), `burn` (default true),
    `time_value` (default CONTRACT_TIME_VALUE; null: the fastest route), `price_max_age` (seconds). Declines ships
    without a hold or listed as buyers, while another BuildGate runs, and once the cache shows the gate complete.
    """
    buyers = list(params.get("buyers") or [])
    if ship.cargo_capacity <= 0 or ship.symbol in buyers:
        return None
    if any(state.kind == "build_gate" and not state.finished for state in context.running()):
        return None
    gate = params.get("gate") or _cached_gate(context, ship.system)
    if gate is not None and _cached_complete(context, gate):
        return None
    value = params.get("time_value", CONTRACT_TIME_VALUE)
    age = params.get("price_max_age")
    return BuildGateState(ship=ship.symbol, system=ship.system, gate=gate, buyers=buyers,
                          credit_reserve=int(params.get("credit_reserve", DEFAULT_CREDIT_RESERVE)),
                          max_unit_price=params.get("max_unit_price"), borrow=int(params.get("borrow", 3)),
                          burn=bool(params.get("burn", True)), time_value=None if value is None else float(value),
                          price_max_age=PRICE_MAX_AGE if age is None else timedelta(seconds=float(age)))


def _cached_gate(context: JobContext, system: str) -> str | None:
    cached = context.reader.waypoints(system) if context.reader is not None else None
    return next((w.symbol for w in cached.value if w.type == "JUMP_GATE"), None) if cached else None


def _cached_complete(context: JobContext, gate: str) -> bool:
    cached = context.reader.construction(gate) if context.reader is not None else None
    return cached is not None and cached.value.isComplete


JOBS.register("gate", gate_job,
              "supply the construction of our system's jump gate (bought at the cheapest known sellers) until it is "
              "complete (params: gate, credit_reserve, max_unit_price, buyers, borrow, burn, time_value, "
              "price_max_age)", wants_context=True)
