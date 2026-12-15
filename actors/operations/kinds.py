"""The operation kinds: which actor kinds make which operation kind, and each kind's roles and limits (design 3)."""
from dataclasses import dataclass, field
from typing import Any

from runtime.state import BaseState


@dataclass(frozen=True)
class RoleInfo:
    min: int = 0
    max: int | None = None
    live: bool = False  # can change while running (the members protocol, step 3; None of it exists yet)


@dataclass(frozen=True)
class KindInfo:
    name: str
    description: str
    roles: dict[str, RoleInfo] = field(default_factory=dict)
    limits: tuple[dict[str, str], ...] = ()
    run_mode: str = "coordinated"  # `copies`: a pool of independent copies, one per ship
    internal: bool = False

    def view(self) -> dict[str, Any]:
        return {"kind": self.name, "title": self.name.replace("_", " ").capitalize(), "description": self.description,
                "roles": {n: {"min": r.min, "max": r.max, "live": r.live} for n, r in self.roles.items()},
                "limits": list(self.limits), "run_mode": self.run_mode, "internal": self.internal}


def _kind(name: str, description: str, roles: dict[str, RoleInfo], *limits: dict[str, str], **kw: Any) -> KindInfo:
    return KindInfo(name, description, roles, tuple(limits), **kw)


_ONE = {"code": "limit_one_running"}
KINDS: dict[str, KindInfo] = {k.name: k for k in [
    _kind("trade", "Buy low, sell high from cached prices until no route pays.", {"ship": RoleInfo(1, live=True)},
          run_mode="copies"),
    _kind("scout", "Keep market prices fresh with probes, each scouting a fair share of its system.",
          {"probe": RoleInfo(1, live=True)}, run_mode="copies"),
    _kind("extraction", "Mine or siphon at sites, store and haul the yield to market.",
          {"extractor": RoleInfo(1, live=True), "store": RoleInfo(live=True), "surveyor": RoleInfo(live=True),
           "transport": RoleInfo(live=True)}),
    _kind("contract", "Negotiate, supply and fulfill procurement contracts.",
          {"command": RoleInfo(1, 1), "buyer": RoleInfo(live=True), "miner": RoleInfo(live=True),
           "hauler": RoleInfo(live=True)}, _ONE),
    _kind("gate", "Supply a jump gate's construction site.", {"buyer": RoleInfo(1, live=True)},
          {"code": "limit_one_per_site", "per": "params.gate"}),
    _kind("explore", "Expand through the jump gates with probes, buying more on arrival.",
          {"probe": RoleInfo(1, live=True)}, _ONE),
    _kind("survey", "Survey an asteroid with a surveyor until enough surveys are cached.", {"surveyor": RoleInfo(1)}),
    _kind("station", "Take a ship to a waypoint (and keep it there with `stay`).", {"ship": RoleInfo(1)}),
    _kind("purchase", "Buy ships and hand each to what it is for.", {}),
    _kind("mine", "Extract ore at an asteroid (internal).", {"ship": RoleInfo(1)}, internal=True),
    _kind("deliver", "Deliver contract goods (internal).", {"ship": RoleInfo(1)}, internal=True),
]}

_BY_ACTOR = {"trade": "trade", "scout_markets": "scout", "scout_probe": "scout", "extraction": "extraction",
             "contract_plan": "contract", "build_gate": "gate", "explore": "explore", "survey": "survey",
             "station": "station", "stay": "station", "buy_ships": "purchase", "acquire_mine": "mine",
             "contract_deliver": "deliver"}
POOL_KINDS = ("multi_ship", "multi_ship_cyclical")


def operation_kind(state: BaseState) -> str:
    """The operation kind of a top-level actor: a pool takes its template's; unknown actor kinds are their own."""
    kind = state.kind
    if kind in POOL_KINDS:
        kind = state.template.kind
    return _BY_ACTOR.get(kind, kind)


def kind_info(name: str) -> KindInfo:
    """The kind's table entry; kinds the table lacks (any actor started by `POST /actors`) are internal."""
    return KINDS.get(name) or KindInfo(name, f"actor of kind {name}", internal=True)


_BY_JOB = {"mine_contract": "contract", "buy_ships": "purchase", "stay": "station", "survey_sites": "survey"}


def job_kind(job: str) -> str | None:
    """The operation kind of a dispatcher job (the `station` job runs a plain travel), None for a job of no kind."""
    name = _BY_JOB.get(job, job)
    return name if name in KINDS else None
