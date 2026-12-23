"""Where probes park and when a ship purchase starts: pure decisions over an Observation."""
import math

from actors.buy_ships import BuyShipsState
from scripts.startup.actions import Action, start, wait
from scripts.startup.config import PROBE, SHUTTLE, StartupConfig
from scripts.startup.fleet import FEEDERS, TYPE_CLASS
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress
from scripts.startup.scouting import scout_count


def park_yards(obs: Observation, cfg: StartupConfig) -> list[str]:
    """
    The shipyards that get a parked probe, in the order probes are sent there: yards selling probes first (the first
    probe parked there buys the others), then those selling more of what we buy, then the nearest to headquarters;
    only yards selling something we buy, at most `parked_probes_max`.
    """
    wanted = cfg.wanted_types()
    hq = obs.coords().get(obs.hq or "", (0, 0))

    def rank(yard: str):
        types = set(obs.yards.get(yard, []))
        x, y = obs.coords().get(yard, hq)
        return PROBE not in types, -len(types & wanted), math.hypot(x - hq[0], y - hq[1]), yard
    useful = [y for y in obs.yards if set(obs.yards[y]) & wanted]
    return sorted(useful, key=rank)[:cfg.parked_probes_max]


def watch_markets(obs: Observation, cfg: StartupConfig) -> list[str]:
    """The gate makers' markets that get a parked probe (prices show only while a ship is there, and the supply
    pacing reads them): at most `watch_max`, those not already a shipyard with a parked probe."""
    yards = set(park_yards(obs, cfg))
    return [m for m in obs.watch if m not in yards][:cfg.watch_max]


def probes_wanted(obs: Observation, cfg: StartupConfig) -> int:
    return len(park_yards(obs, cfg)) + len(watch_markets(obs, cfg)) + scout_count(obs, cfg)


def probes_base(obs: Observation, cfg: StartupConfig) -> int:
    """The probes PROBES cannot go on without: one parked per yard and the floor of scouting probes."""
    return len(park_yards(obs, cfg)) + cfg.scout_probes


def owned(obs: Observation, ship_type: str) -> int:
    return len(obs.classes().get(TYPE_CLASS[ship_type], []))


def owned_outside_pool(obs: Observation, ship_type: str) -> int:
    """Ships of the type's class that the trade pool (its ships on loan included) does not hold."""
    pool = obs.trade_pool()
    held = set(pool.ships) | set(pool.lent) if pool is not None else set()
    return len([s for s in obs.classes().get(TYPE_CLASS[ship_type], []) if s not in held])


def fleet_missing(obs: Observation, cfg: StartupConfig) -> list[tuple[str, int]]:
    """The extraction fleet's types sold here that are still short, with how many are missing (outside the pool)."""
    sold = {t for types in obs.yards.values() for t in types}
    return [(t, count - owned_outside_pool(obs, t)) for t, count in cfg.extraction_fleet(obs.trade_pool() is not None)
            if count > 0 and t in sold and count > owned_outside_pool(obs, t)]


def purchase_wait(obs: Observation, progress: Progress, cfg: StartupConfig, key: str, ship_type: str,
                  price: int, reserve: int | None = None) -> Action | None:
    """Why a purchase of `ship_type` at about `price` cannot start now (a wait), or None: the credits cover the price
    above the reserve (`contract_reserve`, unless given), the dispatcher scanned the fleet after the last order of
    this type, and `buy_retry` passed."""
    reserve = cfg.contract_reserve if reserve is None else reserve
    if obs.credits is None or obs.credits - reserve < price:
        return wait(key, f"{ship_type}: credits {obs.credits} - reserve {reserve} < price {price}")
    room = obs.ship_room  # the budget keeps `trade_reserve` itself; a higher reserve comes off on top
    if room is not None and room - max(0, reserve - cfg.trade_reserve) < price:
        return wait(key, f"{ship_type}: the budget holds it back: {room} of {obs.credits} credits are free of other "
                         f"claims, price {price}")
    last = progress.attempts.get(key)
    if last is not None and (obs.scanned_at is None or obs.scanned_at <= last):
        return wait(key, f"{ship_type}: waiting for the dispatcher's fleet scan after the last order")
    since = progress.since(key, obs.now)
    if since is not None and since < cfg.buy_retry:
        return wait(key, f"{ship_type}: the last order started {since:.0f} s ago (retry after {cfg.buy_retry:.0f} s)")
    return None


def purchase(obs: Observation, progress: Progress, cfg: StartupConfig, ship_type: str, target: int,
             reserve: int | None = None) -> Action:
    """
    Grow the fleet to `target` ships of `ship_type` with a BuyShips order (fleet_target) at a shipyard where a probe
    is parked, never below `contract_reserve`. Waits while another order runs, while no probe is parked at a yard
    selling the type, while the credits do not cover the known (else estimated) price above the reserve, until the
    fleet was scanned after the last order of this type (the controller asks for a scan when an order ends), and
    for `buy_retry` after it. `reserve` replaces `contract_reserve`.
    """
    reserve = cfg.contract_reserve if reserve is None else reserve
    key = f"buy:{ship_type}"
    if "buy_ships" in obs.running_kinds():
        return wait("buy", "a ship purchase is running")
    parked = obs.parked()
    yards = [y for y in sorted(obs.yards) if ship_type in obs.yards[y] and y in parked]
    if not yards:
        selling = [y for y in sorted(obs.yards) if ship_type in obs.yards[y]]
        return wait(key, f"no probe parked yet at a shipyard selling {ship_type} ({selling or 'none known'})")
    price = obs.prices.get(ship_type) or cfg.price_estimates.get(ship_type, 0)
    waiting = purchase_wait(obs, progress, cfg, key, ship_type, price, reserve)
    if waiting is not None:
        return waiting
    kept = sum(1 for s in obs.classes().get(FEEDERS, []) if obs.ships[s].cargo_capacity > 0) \
        if ship_type == SHUTTLE else 0  # the order counts the whole fleet, feeders included
    state = BuyShipsState(order={ship_type: target + kept}, fleet_target=True, system=obs.system, shipyard=yards[0],
                          credit_reserve=reserve)
    return start(key, f"buy {ship_type} up to {target} (have {owned(obs, ship_type)}) at {yards[0]}, price about "
                      f"{price}, credits {obs.credits}, reserve {reserve}", state)
