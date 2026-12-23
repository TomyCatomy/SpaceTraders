"""The feeders' number: while a scarce input waits, idle trade ships are borrowed first, then shuttles bought past
`feed_haulers` as spare cash allows; borrowed ships go back once nothing scarce waits."""
from scripts.startup.actions import Action, wait
from scripts.startup.api import AddMembers, BuyDetail, BuyEntry, RemoveMembers
from scripts.startup.config import SHUTTLE, StartupConfig
from scripts.startup.fleet import FEEDERS, HAULERS
from scripts.startup.observe import Observation
from scripts.startup.plan import Feed
from scripts.startup.progress import Progress


def more(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed, scarce: bool) -> BuyEntry | Action:
    """With no feeder free: the loan or the order for one more, or why the feed waits."""
    if scarce and (loan := _borrow(obs, progress, cfg, target)) is not None:
        return loan
    why = None
    if not scarce and len(obs.classes().get(FEEDERS, [])) >= cfg.feed_haulers:
        why = "the feed shuttles are busy"
    elif obs.of_kind("buy_ships") or obs.pending("supply_market"):
        why = "a ship is being bought"
    else:
        why = _unaffordable(obs, cfg)
    if why is not None:
        return wait(target.key, f"feed {target.good} to {target.market}: {why}")
    return BuyEntry(buy=BuyDetail(type=SHUTTLE))


def give_back(obs: Observation, progress: Progress) -> list[Action]:
    """Every borrowed feeder that is free returns to the trade pool."""
    pool = obs.trade_pool()
    if pool is None:
        return []
    free = set(obs.free(FEEDERS))
    return [Action(f"feeders:return:{ship}", f"{ship} goes back to the trade pool: no scarce input waits for a feeder",
                   AddMembers(operation_id=pool.actor_id, ships=[ship]), returned=ship)
            for ship in progress.borrowed_feeders if ship in free]


def _borrow(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed) -> Action | None:
    """An empty cargo ship of the trade pool that has no work (never the pool's last ship)."""
    pool = obs.trade_pool()
    if pool is None or len(pool.ships) <= 1:
        return None
    haulers = set(obs.classes().get(HAULERS, []))
    for ship in pool.idle:
        key = f"feeders:borrow:{ship}"
        since = progress.since(key, obs.now)
        if ship in haulers and obs.ships[ship].cargo_units == 0 and (since is None or since >= cfg.feed_retry):
            text = f"borrow the idle {ship} from the trade pool to feed {target.good} to {target.market}"
            return Action(key, text, RemoveMembers(operation_id=pool.actor_id, ships=[ship]), borrow=ship)
    return None


def _unaffordable(obs: Observation, cfg: StartupConfig) -> str | None:
    """Why a shuttle cannot be paid for: the cash, or what the budget has free of other claims (the trading budget's
    among them). An order it refused would only fail the feed."""
    price = obs.prices.get(SHUTTLE) or cfg.price_estimates.get(SHUTTLE, 0)
    if (obs.credits or 0) < price:
        return f"no shuttle for it, credits {obs.credits}"
    room = None if obs.ship_room is None else obs.ship_room()
    if room is not None and room < price:
        return f"no shuttle for it, the budget holds it back: {room} credits free of other claims, price {price}"
    return None
