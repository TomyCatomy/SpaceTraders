"""The TradeRoute actor and the `trade` job."""
from typing import Any

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.trade.lean import lean_profit
from actors.trade.plan import TradePlan, plan_trades
from actors.trade.quotes import DEFAULT_SPEED, TradeError, cached_quotes
from actors.trade.state import MUTATING, TradePhase, TradeState, recently_idle
from actors.trade.steps import (
    arrived,
    buy,
    fetch_credits,
    fetch_market,
    fetch_ship,
    plan,
    saw_credits,
    saw_market,
    saw_ship,
    saw_waypoints,
    sell,
)
from actors.trade.systems import sell_only, trade_coords, trade_reach
from actors.trade.unload import holds_goods
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, StepContext

FREIGHT_HOLD = 80  # cargo units: haulers and freighters; shuttles and the command frigate hold 40


class TradeRoute(Actor[TradeState]):
    State = TradeState
    steps = {
        TradePhase.SHIP: fetch_ship,
        TradePhase.SAW_SHIP: saw_ship,
        TradePhase.SAW_WAYPOINTS: saw_waypoints,
        TradePhase.CREDITS: fetch_credits,
        TradePhase.SAW_CREDITS: saw_credits,
        TradePhase.PLAN: plan,
        TradePhase.ARRIVED: arrived,
        TradePhase.MARKET: fetch_market,
        TradePhase.SAW_MARKET: saw_market,
        TradePhase.BUY: buy,
        TradePhase.SELL: sell,
    }
    priority = Priority.INCOME

    @classmethod
    def priority_for(cls, state: TradeState) -> int:
        return Priority.AHEAD if state.cargo_capacity >= FREIGHT_HOLD else cls.priority

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, TradeError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: TradeState, ctx: StepContext) -> None:
        """
        A finished sub-actor (a fetch or a trip) waiting to be consumed is the truth already, and the read-only phases
        change nothing (this actor holds the ship). After a purchase or sale the server may have applied it unseen:
        start over from SHIP, which re-reads the ship (and forgets the market price and credits, so both are read
        again before the next transaction); `_next` continues from the cargo.
        """
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = TradePhase.SHIP


def trade_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> TradeState | None:
    """
    Trade with this ship. Params (all optional): `min_profit` (DEFAULT_MIN_PROFIT), 
    `price_max_age` (seconds, default 1 h), `rounds` (1; null: until no route clears min_profit), `burn` (true:
    legs are priced in BURN too and trips may fly it where the round's profit per second pays for the fuel; false:
    CRUISE only), `cross_system` (false; true: what is bought where the ship is may also be sold in a system
    reached through built jump gates, `max_jumps` (2) of them, `jump_margin` (0.1) off its cached sell price),
    `lookahead` (5: with cross_system the trade is chosen by the sequence of trades it starts, lookahead.py),
    `max_batches` (MAX_BATCHES transactions per side and round),
    `jump_cooldown` (seconds a jump costs: the observed cooldown, else DEFAULT_JUMP_COOLDOWN),
    `lean_margin` (LEAN_MARGIN; null:
    off: below this the round is lean, lean.py).
    A ship with goods aboard always gets one (it delivers or sells them first, unload.py).
    Declines ships without a hold, without a cache to plan from, when the cache knows no route that clears
    `min_profit` for this ship (its free hold, the cached agent's credits, prices within `price_max_age`), and for
    NO_TRADE_COOLDOWN after a run of this ship found nothing to trade.
    """
    reader = context.reader
    if ship.cargo_capacity <= 0 or recently_idle(ship.symbol) is not None or not hasattr(reader, "system_prices"):
        return None
    params = {k: params[k] for k in _PARAMS if k in params}
    state = TradeState(ship=ship.symbol, **params)
    return state if holds_goods(reader, ship) or _known_routes(state, ship, context) else None


def _known_routes(state: TradeState, ship: ShipInfo, context: JobContext) -> list[TradePlan]:
    """The routes the cache knows for this ship: its free hold, the cached agent's credits, recent prices."""
    reader, since = context.reader, context.now - state.price_max_age
    agent, cached = reader.agent(), reader.ship(ship.symbol)
    credits = None if agent is None else agent.value.credits
    min_profit = lean_profit(credits, state.min_profit, state.lean_margin)
    reach = trade_reach(reader, ship.system, state.cross_system, state.max_jumps, state.jump_cooldown)
    systems = reach.systems(ship.system)
    quotes = [q for system in systems for q in cached_quotes(reader, system, since)]
    return plan_trades(sell_only(quotes, ship.system, state.jump_margin) if reach.links else quotes,
                       trade_coords(reader, systems, {}), ship.waypoint,
                       free_cargo=ship.cargo_capacity - ship.cargo_units,
                       credits=credits, speed=DEFAULT_SPEED if cached is None else cached.value.engine.speed,
                       fuel_capacity=ship.fuel_capacity, min_profit=min_profit,
                       max_batches=state.max_batches, burn=state.burn, jumps=reach.links or None)


_PARAMS = ("min_profit", "price_max_age", "rounds", "burn", "cross_system", "max_jumps", "jump_margin",
           "lookahead", "jump_cooldown", "max_batches", "lean_margin")


JOBS.register("trade", trade_job, "buy low in the ship's system, sell there (cross_system: or a few jumps away) "
                                  "from known prices (params: " + ", ".join(_PARAMS) + ")", wants_context=True)
