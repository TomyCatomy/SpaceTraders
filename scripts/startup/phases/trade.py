"""TRADE: buy cargo ships one at a time into one trade pool, up to `trade_ships`; then on to the extraction fleet."""
from datetime import datetime

from runtime.control import AddMembers, BuyDetail, BuyEntry, SlotEntry, StartOperation, StopOperation
from scripts.startup import cargo
from scripts.startup.actions import Action, advance, wait
from scripts.startup.buying import purchase_wait
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress

TRADE_POOL, TRADE_READY = "trade_pool_started", "trade_ships_ready"
LABELS = ["startup", "startup:TRADE"]


def trade(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    The pool starts with the first cargo ship: one `StartOperation` of kind `trade` whose ship is a buy entry (the
    operation is a record until the ship arrives, never a held ship in between); a cargo ship no actor holds (an older
    run bought it held) starts the pool at once. Each later one is an `AddMembers` buy entry of one, at the cheapest
    known shipyard (the order's default). One at a time, whenever the credits above `contract_reserve` cover the
    price. Ends once `trade_ships` cargo ships exist, the pool runs, and no order is still handing one over. Nothing
    sold that trades: go on without.
    """
    if cfg.trade_ships <= 0:
        return [advance(Phase.FLEET, "trade_ships is 0: no trading ships")]
    haulers, pool = obs.classes().get(HAULERS, []), obs.trade_pool()
    ship_type = cargo.choose(obs.cargo, cfg)
    if pool is None and obs.free(HAULERS):
        return [_start_pool(cfg, obs.free(HAULERS)[0])]
    if pool is None and obs.pending("trade"):
        return [_pending(obs, cfg)]
    if len(haulers) >= cfg.trade_ships and pool is not None and "buy_ships" not in obs.running_kinds():
        return [Action("trade", f"{len(haulers)} cargo ships trade in {pool.actor_id}", advance=Phase.FLEET,
                       milestone=TRADE_READY)]
    if not _sold(obs, ship_type):
        return [advance(Phase.FLEET, f"no known shipyard sells {ship_type}: going on without trading ships")]
    if "buy_ships" in obs.running_kinds():
        return [wait("buy", "a ship purchase is running")]
    return [_buy(obs, progress, cfg, ship_type, pool, len(haulers))]


def _sold(obs: Observation, ship_type: str) -> bool:
    return ship_type in obs.cargo or any(ship_type in types for types in obs.yards.values())


def _start_pool(cfg: StartupConfig, ship: str) -> Action:
    command = StartOperation(kind="trade", ships={"ship": [SlotEntry(ship=ship)]}, labels=LABELS,
                             params={"credit_reserve": cfg.trade_reserve})
    return Action("pool", f"start the trade pool with {ship} (it trades until no route pays; contracts and the gate "
                          f"borrow its ships), reserve {cfg.trade_reserve}", command, milestone=TRADE_POOL)


def _pending(obs: Observation, cfg: StartupConfig) -> Action:
    """The pool exists as a record and waits for its first ship. While an order or a handover runs that is all; one
    that nothing is buying for (a restart cut the start short) is stopped after `buy_retry`, so the next tick starts
    it again."""
    operation = obs.pending("trade")[0]
    age = (obs.now - datetime.fromisoformat(operation["started_at"])).total_seconds()
    if "buy_ships" in obs.running_kinds() or obs.incoming or age < cfg.buy_retry:
        return wait("trade", "the trade pool waits for its first cargo ship")
    return Action("pool:stop", f"stop the trade pool {operation['id']}: nothing is buying its first ship",
                  StopOperation(operation_id=operation["id"]))


def _buy(obs: Observation, progress: Progress, cfg: StartupConfig, ship_type: str, pool, have: int) -> Action:
    key = f"buy:{ship_type}"
    option = obs.cargo.get(ship_type)
    price = option.price if option else cfg.price_estimates.get(ship_type, 0)
    waiting = purchase_wait(obs, progress, cfg, key, ship_type, price)
    if waiting is not None:
        return waiting
    detail = BuyDetail(type=ship_type, count=1, credit_reserve=cfg.contract_reserve)
    if pool is None:
        order = StartOperation(kind="trade", ships={"ship": [BuyEntry(buy=detail)]}, labels=LABELS,
                               params={"credit_reserve": cfg.trade_reserve})
        milestone = TRADE_POOL
    else:
        order, milestone = AddMembers(operation_id=pool.actor_id, buy=[detail]), None
    why = f"{option.per_hour:,.0f} credits/h per ship, {option.score * 100:.2f} % of its price per hour" if option \
        else "no route estimate"
    return Action(key, f"buy cargo ship {have + 1} of {cfg.trade_ships}: {ship_type} for the trade pool "
                       f"({'a new operation, the pool starts with it' if pool is None else pool.actor_id}), price "
                       f"about {price}, credits {obs.credits}, reserve {cfg.contract_reserve}; {why}", order,
                  milestone=milestone)
