"""The params of each operation kind as pydantic models: `GET /operations/kinds` serves their JSON Schema, `POST
/operations` validates against them, and `PATCH` may change those marked live (`x-live`: the state reads them again
at its next decision, so a change applies at once). Defaults documented here are those of the kind's job factory;
only what the operator gave is passed on (`model_dump(exclude_unset=True)`)."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _live(**kw: Any) -> Any:
    return Field(json_schema_extra={"x-live": True}, **kw)


class TradeParams(_Params):
    min_profit: int | None = _live(default=None, ge=0, description="least estimated profit per round (kind default)")
    price_max_age: float | None = _live(default=None, gt=0, description="seconds a cached price may be old")
    burn: bool = _live(default=True, description="price legs in BURN too where it pays")
    cross_system: bool = _live(default=False, description="also sell, what is bought where the ship is, in systems "
                                "reached through built jump gates, when that pays more per hour")
    max_jumps: int = _live(default=2, ge=1, le=3, description="jumps between buying and selling (cross_system)")
    jump_margin: float = _live(default=0.1, ge=0, lt=1, description="share of another system's cached sell price not "
                               "counted on (cross_system)")
    lookahead: int = _live(default=5, ge=1, le=8, description="cross_system: choose each trade by the sequence of this "
                           "many trades it starts, per hour (1: by itself)")
    jump_cooldown: int | None = _live(default=None, ge=0, description="seconds a jump is assumed to cost")
    max_batches: int = _live(default=3, ge=1, le=20, description="most tradeVolume transactions per side and round")


class ScoutParams(_Params):
    system: str | None = Field(default=None, description="the system to scout (default: the first probe's)")
    refresh: float | None = _live(default=None, gt=0, description="seconds between rounds (default 900)")


class ExtractionParams(_Params):
    route_trade: bool = _live(default=False, description="trade along trips: buy and sell at the markets flown past")
    sites: list[dict[str, Any]] = Field(default=[], description="sites: {waypoint|auto, mode, sale, drift, ...}; "
                                        "their ships come from the roles' entries (`site`)")
    transports: list[str] = []
    transports_wanted: int = 0
    burn: bool = True
    time_value: float | None = None
    max_trips: int | None = None
    hauler_speed: int | None = None
    hauler_capacity: int | None = None
    min_value_share: float | None = None


class ContractParams(_Params):
    route_trade: bool = _live(default=False, description="trade along trips: buy and sell at the markets flown past")
    contract_id: str | None = None
    negotiate: bool = True
    max_unit_price: int | None = None
    buyers: list[str] = []
    extraction: Literal["auto", "never"] = Field(default="auto", description="auto: running extraction operations "
                                                 "may carry part of the goods; never: buy only")
    borrow: int = Field(default=3, ge=0)
    burn: bool = True
    time_value: float | None = Field(default=20, description="credits per second (null: the fastest route)")


class SupplyMarketParams(_Params):
    route_trade: bool = _live(default=False, description="trade along trips: buy and sell at the markets flown past")
    market: str = Field(description="the marketplace waypoint to supply (in the command ship's system)")
    good: str
    units: int = Field(gt=0, description="the total to sell at the market")
    source: Literal["auto", "buy", "extract"] = Field(default="auto", description="auto: buy or divert running "
                                                      "extraction by the sourcing rule; buy; extract: only divert")
    max_unit_price: int | None = _live(default=None, ge=0, description="hard limit on a purchase price")
    max_loss_per_unit: int = _live(default=0, ge=0, description="stop buying once buy price + fuel per unit passes "
                                   "the market's sell price by more than this")
    max_total_loss: int | None = _live(default=None, ge=0, description="stop once the operation's ledger loss "
                                       "exceeds this")
    wind_down: bool = _live(default=False, description="stop: buy no more, sell what is aboard, end")
    buyers: list[str] = []
    borrow: int = Field(default=3, ge=0)
    burn: bool = True
    time_value: float | None = Field(default=20, description="credits per second (null: the fastest route)")


class GateParams(_Params):
    route_trade: bool = _live(default=False, description="trade along trips: buy and sell at the markets flown past")
    gate: str | None = Field(default=None, description="the gate waypoint (default: our system's)")
    max_unit_price: int | dict[str, int] | None = _live(default=None)
    max_spend: int | None = _live(default=None, ge=0, description="buy nothing that would take `spent` above this")
    buyers: list[str] = []
    borrow: int = _live(default=3, ge=0)
    burn: bool = True
    time_value: float | None = Field(default=20)
    price_max_age: float | None = Field(default=None, gt=0)


class ExploreParams(_Params):
    probes: list[str] = []
    max_spend: int | None = _live(default=None, ge=0, description="order no probe that would take `spent` above this")
    max_probe_price: int | None = _live(default=None, ge=0)
    probe_time_value: float | None = _live(default=None, ge=0,
                                           description="credits a second sooner, choosing a probe's yard")
    probes_per_system: int | None = Field(default=None, ge=1)
    max_probes: int | None = _live(default=None, ge=1)
    max_systems: int | None = _live(default=None, ge=1)
    max_depth: int | None = _live(default=None, ge=0)
    reread_age: float | None = _live(default=None, gt=0, description="seconds a market's prices may "
                                     "age (default 3600): sets the probes per system and their rounds")
    market_ages: dict[str, float] | None = _live(default=None, description="market -> seconds its prices may age "
                                                 "(refresh tiers; a market not listed: market_age_default)")
    market_age_default: float | None = _live(default=None, ge=0, description="seconds a market not in market_ages may "
                                             "age (0: no tiers, every market reread_age)")
    spare_after: float | None = _live(default=None, ge=0, description="seconds a system must have done without a "
                                      "probe before it is taken from it (default 7200; 0: at once)")
    claim_order: Literal["goods", "markets"] | None = _live(default=None, description="goods or markets")
    goods_reads_per_minute: float | None = _live(default=None, ge=0, le=60, description="listing reads (6; 0: none)")
    keep_scouting: bool | None = None
    handover: Any = None
    poll: float | None = Field(default=None, gt=0)


class SurveyParams(_Params):
    waypoint: str | None = None
    goods: list[str] = []
    target: int | None = None
    max_surveys: int | None = None
    min_validity: float | None = None
    drift: bool = Field(default=True, description="far site: DRIFT escape, as extraction's")
    one_way: bool | None = Field(default=None, description="old name of drift")


class StationParams(_Params):
    waypoint: str
    dock: bool = True
    jump: bool = Field(default=False, description="go through our gate to another system")
    via: list[str] = []
    then: dict[str, Any] | None = Field(default=None, description="on arrival: {job, params} or {hold: true}")
    stay: bool = Field(default=False, description="keep the ship there until stopped (a probe at a shipyard)")
    unique: bool = Field(default=False, description="with stay: decline if another ship already stays there")

    @model_validator(mode="after")
    def _stay_alone(self) -> "StationParams":
        if self.stay and (self.then is not None or self.jump or self.via):
            raise ValueError("`stay` keeps the ship in its own system: no `then`, `jump` or `via`")
        return self


def live_fields(model: type[BaseModel] | None) -> frozenset[str]:
    """The params that may change while the operation runs (`x-live`)."""
    return frozenset(name for name, f in (model.model_fields if model else {}).items()
                     if (f.json_schema_extra or {}).get("x-live"))
