"""TRADE: buy cargo ships one at a time into one trade pool, up to `trade_ships`; then on to the extraction fleet."""
from actors.trade import TradeState
from runtime.control import AddShips, BuyShipsOrder, StartPool
from runtime.state import HandActor, HandHold
from scripts.startup import cargo
from scripts.startup.actions import Action, advance, wait
from scripts.startup.buying import purchase_wait
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress

TRADE_POOL, TRADE_READY = "trade_pool_started", "trade_ships_ready"


def trade(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    The pool starts with the first cargo ship (bought and held, then `StartPool`); each later one is bought with a
    `BuyShipsOrder` of one, whose `then` hands it to the pool, at the cheapest known shipyard (the order's default).
    One at a time, whenever the credits above `contract_reserve` cover the price. Ends once `trade_ships` cargo ships
    exist, the pool runs, and no order is still handing one over; a cargo ship no actor holds (a handover a restart
    cut short) is added to the pool. Nothing sold that trades: go on without.
    """
    if cfg.trade_ships <= 0:
        return [advance(Phase.FLEET, "trade_ships is 0: no trading ships")]
    haulers, pool = obs.classes().get(HAULERS, []), obs.trade_pool()
    ship_type = cargo.choose(obs.cargo, cfg)
    if pool is None and obs.free(HAULERS):
        return [_start_pool(obs, cfg, obs.free(HAULERS)[0])]
    if pool is not None and obs.free(HAULERS) and "buy_ships" not in obs.running_kinds():
        return [_adopt(pool, obs.free(HAULERS))]
    if len(haulers) >= cfg.trade_ships and pool is not None and "buy_ships" not in obs.running_kinds():
        return [Action("trade", f"{len(haulers)} cargo ships trade in {pool.actor_id}", advance=Phase.FLEET,
                       milestone=TRADE_READY)]
    if not _sold(obs, ship_type):
        return [advance(Phase.FLEET, f"no known shipyard sells {ship_type}: going on without trading ships")]
    if "buy_ships" in obs.running_kinds():
        return [wait("buy", "a ship purchase is running")]
    return [_buy(obs, progress, cfg, ship_type, pool, len(haulers))]


def _adopt(pool, strays: list[str]) -> Action:
    """Cargo ships no actor holds join the pool: a handover cut short by a restart leaves its ship held (the pool was
    not running again yet when the dispatcher served the order)."""
    return Action("pool:adopt", f"{strays} are held by no actor: add them to the trade pool {pool.actor_id}",
                  AddShips(actor_id=pool.actor_id, ships=strays))


def _sold(obs: Observation, ship_type: str) -> bool:
    return ship_type in obs.cargo or any(ship_type in types for types in obs.yards.values())


def _start_pool(obs: Observation, cfg: StartupConfig, ship: str) -> Action:
    template = TradeState(ship=ship, rounds=None, credit_reserve=cfg.trade_reserve)
    pool = StartPool(template=template.model_dump(mode="json"), ships=[ship])
    return Action("pool", f"start the trade pool with {ship} (it trades until no route pays; contracts and the gate "
                          f"borrow its ships), reserve {cfg.trade_reserve}", pool, milestone=TRADE_POOL)


def _buy(obs: Observation, progress: Progress, cfg: StartupConfig, ship_type: str, pool, have: int) -> Action:
    key = f"buy:{ship_type}"
    option = obs.cargo.get(ship_type)
    price = option.price if option else cfg.price_estimates.get(ship_type, 0)
    waiting = purchase_wait(obs, progress, cfg, key, ship_type, price)
    if waiting is not None:
        return waiting
    then = HandHold(hold=True) if pool is None else HandActor(actor=pool.actor_id)
    order = BuyShipsOrder(ship_type=ship_type, count=1, credit_reserve=cfg.contract_reserve, then=then)
    why = f"{option.per_hour:,.0f} credits/h per ship, {option.score * 100:.2f} % of its price per hour" if option \
        else "no route estimate"
    return Action(key, f"buy cargo ship {have + 1} of {cfg.trade_ships}: {ship_type} for the trade pool "
                       f"({'to hold, the pool starts with it' if pool is None else pool.actor_id}), price about "
                       f"{price}, credits {obs.credits}, reserve {cfg.contract_reserve}; {why}", order)
