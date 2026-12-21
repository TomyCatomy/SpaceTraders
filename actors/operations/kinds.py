"""The operation kinds: which actor kinds make which operation kind, and each kind's roles and limits (design 3)."""
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from actors.operations.params import (
    ContractParams,
    ExploreParams,
    ExtractionParams,
    GateParams,
    ScoutParams,
    StationParams,
    SupplyMarketParams,
    SurveyParams,
    TradeParams,
    live_fields,
)
from runtime.state import BaseState


@dataclass(frozen=True)
class RoleInfo:
    min: int = 0
    max: int | None = None
    live: bool = False  # ships may join and leave while it runs (the members protocol, `BaseState.roles()`)
    prerequisites: dict[str, Any] = field(default_factory=dict)  # `ShipPrerequisites` as JSON: what a ship needs


@dataclass(frozen=True)
class KindInfo:
    name: str
    description: str
    roles: dict[str, RoleInfo] = field(default_factory=dict)
    limits: tuple[dict[str, str], ...] = ()
    run_mode: str = "coordinated"  # `copies`: a pool of independent copies, one per ship
    internal: bool = False
    params: type[BaseModel] | None = None  # the kind's params (a model: JSON Schema, validation, `x-live` fields)
    startable: bool = True  # `POST /operations` starts it (internal kinds and `purchase` are not)

    def view(self) -> dict[str, Any]:
        schema = self.params.model_json_schema() if self.params else None
        return {"kind": self.name, "title": self.name.replace("_", " ").capitalize(), "description": self.description,
                "roles": {n: {"min": r.min, "max": r.max, "live": r.live, "prerequisites": r.prerequisites}
                          for n, r in self.roles.items()},
                "limits": list(self.limits), "run_mode": self.run_mode, "internal": self.internal,
                "startable": self.startable and not self.internal, "params_schema": schema,
                "live_params": sorted(live_fields(self.params))}


def _kind(name: str, description: str, roles: dict[str, RoleInfo], *limits: dict[str, str], **kw: Any) -> KindInfo:
    return KindInfo(name, description, roles, tuple(limits), **kw)


_ONE = {"code": "limit_one_running"}
OPERATION_KINDS: dict[str, KindInfo] = {k.name: k for k in [
    _kind("trade", "Buy low, sell high from cached prices until no route pays (a copy on each ship).",
          {"ship": RoleInfo(1, live=True, prerequisites={"min_cargo_capacity": 1})}, run_mode="copies",
          params=TradeParams),
    _kind("scout", "Keep market prices fresh with probes, each scouting a fair share of its system.",
          {"probe": RoleInfo(1, live=True, prerequisites={"roles": ["SATELLITE"]})}, run_mode="copies",
          params=ScoutParams),
    _kind("extraction", "Mine or siphon at sites, store and haul the yield to market.",
          {"extractor": RoleInfo(1, live=True), "store": RoleInfo(live=True), "surveyor": RoleInfo(live=True),
           "transport": RoleInfo(live=True)}, params=ExtractionParams),
    _kind("contract", "Negotiate, supply and fulfill procurement contracts.",
          {"command": RoleInfo(1, 1), "buyer": RoleInfo(live=True)}, _ONE, params=ContractParams),
    _kind("supply_market", "Supply a market with a good: buy it or divert extraction, sell it there (loss cap). "
          "With source=extract the `command` ship stays idle (it only holds the operation). "
          "`GET /supply-chain` shows which imports a market's exports need (the `market` tool marks them).",
          {"command": RoleInfo(1, 1), "buyer": RoleInfo(live=True)}, params=SupplyMarketParams),
    _kind("gate", "Supply a jump gate's construction site.", {"buyer": RoleInfo(1, live=True)},
          {"code": "limit_one_per_site", "per": "params.gate"}, params=GateParams),
    _kind("explore", "Expand through the jump gates with probes, buying more on arrival.",
          {"probe": RoleInfo(1, live=True)}, _ONE, params=ExploreParams),
    _kind("survey", "Survey an asteroid with a surveyor until enough surveys are cached.",
          {"surveyor": RoleInfo(1, 1)}, params=SurveyParams),
    _kind("station", "Take a ship to a waypoint, and with `stay` keep it there until stopped.",
          {"ship": RoleInfo(1, 1)}, params=StationParams),
    _kind("purchase", "Buy ships and hand each to what it is for (`POST /ships/buy`).", {}, startable=False),
    _kind("mine", "Extract ore at an asteroid (internal).", {"ship": RoleInfo(1)}, internal=True),
    _kind("deliver", "Deliver contract goods (internal).", {"ship": RoleInfo(1)}, internal=True),
]}

_BY_ACTOR = {"trade": "trade", "scout_markets": "scout", "scout_probe": "scout", "extraction": "extraction",
             "contract_plan": "contract", "supply_plan": "supply_market",
             "build_gate": "gate", "explore": "explore", "survey": "survey",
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
    return OPERATION_KINDS.get(name) or KindInfo(name, f"actor of kind {name}", internal=True)


_BY_JOB = {"buy_ships": "purchase", "survey_sites": "survey"}


def job_kind(job: str) -> str | None:
    """The operation kind of a dispatcher job (the `station` job runs a plain travel), None for a job of no kind."""
    name = _BY_JOB.get(job, job)
    return name if name in OPERATION_KINDS else None
