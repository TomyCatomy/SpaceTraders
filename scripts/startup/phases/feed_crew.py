"""The feeders' number: idle trade ships are borrowed first, then shuttles bought (past `feed_haulers` only while an
input is scarce, never past `feed_haulers_max`). Feeders no feed is waiting for, or that trading misses, go back to
the pool: trading comes first (traders.py)."""
from dataclasses import replace

from scripts.startup.actions import Action, wait
from scripts.startup.api import AddMembers, BuyDetail, BuyEntry, RemoveMembers, SlotEntry, StartOperation
from scripts.startup.config import SHUTTLE, StartupConfig
from scripts.startup.fleet import FEEDERS, HAULERS
from scripts.startup.observe import Observation
from scripts.startup.payback import pays_back
from scripts.startup.phases.traders import short_of_traders, spares, wanted_back
from scripts.startup.plan import Feed
from scripts.startup.progress import Progress


def price_of(obs: Observation, cfg: StartupConfig) -> int:
    return obs.prices.get(SHUTTLE) or cfg.price_estimates.get(SHUTTLE, 0)


def more(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed,
         scarce: bool) -> BuyEntry | SlotEntry | Action:
    """With no feeder free: a spare trade ship, else the loan or the order for one more, or why the feed waits."""
    have = len(obs.classes().get(FEEDERS, []))
    if have < cfg.feed_haulers_max and (idle := spares(obs)):
        return SlotEntry(ship=idle[0])
    may = scarce or have < cfg.feed_haulers
    if may and (loan := _borrow(obs, progress, cfg, target, scarce)) is not None:
        return loan
    why, wants = None, 0
    if not may or have >= cfg.feed_haulers_max:
        why = "the feed shuttles are busy"
    elif obs.of_kind("buy_ships") or obs.pending("supply_market"):
        why = "a ship is being bought"
    elif not pays_back(price_of(obs, cfg), SHUTTLE, obs, progress, cfg, measured=True):
        why = "a shuttle would not pay back before the gate is finished"
    elif (why := _unaffordable(obs, cfg)) is not None:
        wants = price_of(obs, cfg)
    if why is not None:
        return replace(wait(target.key, f"feed {target.good} to {target.market}: {why}"), wants=wants)
    return BuyEntry(buy=BuyDetail(type=SHUTTLE))


def give_back(obs: Observation, progress: Progress, cfg: StartupConfig, scarce: bool, waiting: int) -> list[Action]:
    """
    The free feeders that go back to the trade pool: those borrowed for a scarce input once none waits, the others
    (bought, or borrowed to make up `feed_haulers`) beyond the `waiting` feeds, and as many more as trading is short of
    (their feeds then wait or buy).
    """
    pool = obs.trade_pool()
    if pool is None:
        return []
    free = [s for s in progress.feeders if s in set(obs.free(FEEDERS))]
    lent = [s for s in free if not scarce and s in progress.borrowed_feeders and s not in progress.lasting_loans]
    others = [s for s in free if s not in lent]
    keep = max(0, min(waiting, len(others)) - max(0, short_of_traders(obs, cfg) - len(lent)))
    return [_back(pool.actor_id, ship, progress) for ship in wanted_back(obs, progress, lent + others[keep:])]


def _back(pool: str, ship: str, progress: Progress) -> Action:
    key = "return" if ship in progress.borrowed_feeders else "release"
    return Action(f"feeders:{key}:{ship}", f"{ship} goes back to the trade pool: trading needs it more than a feed",
                  AddMembers(operation_id=pool, ships=[ship]), returned=ship)


def once_per_ship(actions: list[Action]) -> list[Action]:
    """A feeder that a feed takes, or that already goes back, is not sent back a second time."""
    seen: set[str] = set()
    out = []
    for action in actions:
        if action.returned is None or action.returned not in seen:
            seen |= _ships(action)
            out.append(action)
    return out


def _ships(action: Action) -> set[str]:
    if isinstance(action.command, StartOperation):
        return {e.ship for entries in action.command.ships.values() for e in entries if hasattr(e, "ship")}
    return {action.returned} if action.returned else set()


def _borrow(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed, scarce: bool) -> Action | None:
    """An empty cargo ship of the trade pool that has no work (never the pool's last ship, nor one its measured size
    wants: it would be taken straight back). It is released, not held: a feed that never starts must not leave it out
    of work."""
    pool = obs.trade_pool()
    if pool is None or len(pool.ships) <= max(1, obs.pool_size or 0):
        return None
    haulers = set(obs.classes().get(HAULERS, []))
    for ship in pool.idle:
        key = f"feeders:borrow:{ship}"
        since = progress.since(key, obs.now)
        if ship in haulers and obs.ships[ship].cargo_units == 0 and (since is None or since >= cfg.feed_retry):
            text = f"borrow the idle {ship} from the trade pool to feed {target.good} to {target.market}"
            command = RemoveMembers(operation_id=pool.actor_id, ships=[ship], release=True)
            return Action(key, text, command, borrow=ship, lasting=not scarce)
    return None


def _unaffordable(obs: Observation, cfg: StartupConfig) -> str | None:
    """Why a shuttle cannot be paid for: the cash, or what the budget has free of other claims (the trading budget's
    among them). An order it refused would only fail the feed."""
    price = price_of(obs, cfg)
    if (obs.credits or 0) < price:
        return f"no shuttle for it, credits {obs.credits}"
    room = None if obs.ship_room is None else obs.ship_room()
    if room is not None and room < price:
        return f"no shuttle for it, the budget holds it back: {room} credits free of other claims, price {price}"
    return None
