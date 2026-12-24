"""REFILL, every phase from FLEET on: bring the trade pool to its size (pool_size.py; before that is judged,
`trade_ships`): take in spare ships, let surplus ones leave one at a time, buy when a ship pays back."""
from scripts.startup import cargo
from scripts.startup.actions import Action, wait
from scripts.startup.api import AddMembers, BuyDetail, RemoveMembers
from scripts.startup.buying import fleet_missing, purchase_wait
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.payback import horizon, pays_back
from scripts.startup.phases.common import extracting
from scripts.startup.policy import EXTRACTION_STARTED
from scripts.startup.progress import Phase, Progress

KEY = "refill"


def refill(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    Cargo ships no actor holds (never held ones) join the pool while it is short (all of them while its size is not
    judged). Over its size, one ship a tick leaves: it ends its round first, so nothing stays aboard. Under it, counting
    ships lent out of it (contracts and the gate give back), one is bought, an `AddMembers` buy entry at a time, if it
    pays back. The phase's own purchases come first (FLEET: the extraction fleet). Nothing to do without a pool.
    """
    pool = obs.trade_pool()
    if not cfg.pool_refill or cfg.trade_ships <= 0 or pool is None or phase in (Phase.DONE, Phase.TRADE):
        return []
    target = pool_target(obs, progress, cfg)
    if strays := _strays(obs, progress):
        return [_adopt(pool, strays)]
    if progress.pool_size is not None and len(pool.ships) > target:
        return _leave(obs, progress, cfg, pool, target)
    members = obs.pool_members()
    if len(members) >= target:
        return []
    what = f"trade pool {len(members)} of {target}"
    if "buy_ships" in obs.running_kinds():
        return [wait(KEY, f"{what}: a ship purchase is running")]
    if phase is Phase.FLEET and (missing := fleet_missing(obs, cfg)):
        return [wait(KEY, f"{what}: the extraction fleet comes first {missing}")]
    return _buy(obs, progress, cfg, pool, what)


def _buy(obs: Observation, progress: Progress, cfg: StartupConfig, pool, what: str) -> list[Action]:
    ship_type = cargo.choose(obs.cargo, cfg)
    option = obs.cargo.get(ship_type)
    price = option.price if option else obs.prices.get(ship_type) or cfg.price_estimates.get(ship_type, 0)
    if progress.pool_size is not None and not pays_back(price, ship_type, obs, progress, cfg, measured=True):
        return [wait(KEY, f"{what}: {ship_type} at {price} would not pay back in the "
                          f"{horizon(obs, progress, cfg):.1f} h left (before the gate, then the server reset)")]
    waiting = purchase_wait(obs, progress, cfg, f"{KEY}:{ship_type}", ship_type, price)
    if waiting is not None:
        return [Action(KEY, f"{what}: {waiting.text}", wants=waiting.wants)]
    order = AddMembers(operation_id=pool.actor_id, buy=[BuyDetail(type=ship_type, count=1)])
    return [Action(f"{KEY}:{ship_type}", f"refill the trade pool {pool.actor_id}: {what}; buy {ship_type} for it, "
                   f"price about {price}, credits {obs.credits}", order, wants=price)]


def pool_target(obs: Observation, progress: Progress, cfg: StartupConfig) -> int:
    """The pool's measured size; before that, `trade_ships` less the ships the script took out of it for good or lent
    to the gate's feeds (they are no loss)."""
    if progress.pool_size is not None:
        return progress.pool_size
    members = set(obs.pool_members())
    return max(0, cfg.trade_ships - len({*progress.pool_target_cut, *progress.borrowed_feeders} - members))


def _leave(obs: Observation, progress: Progress, cfg: StartupConfig, pool, target: int) -> list[Action]:
    """One surplus ship leaves: an idle empty one, else one whose round then is its last. An idle ship with goods
    aboard stays until they are sold."""
    since = progress.since("pool:leave", obs.now)
    idle = set(pool.idle)
    able = [s for s in reversed(pool.ships) if s in obs.ships and not (s in idle and obs.ships[s].cargo_units)]
    if not able or (since is not None and since < cfg.fetch_retry):
        return []
    ship = min(able, key=lambda s: (s not in idle, obs.ships[s].cargo_units > 0))
    order = RemoveMembers(operation_id=pool.actor_id, ships=[ship], release=True, finish_task=True)
    return [Action("pool:leave", f"{ship} leaves the trade pool ({len(pool.ships)} trade, {target} pay): it ends its "
                                 "round first", order)]


def _strays(obs: Observation, progress: Progress) -> list[str]:
    """Cargo ships no actor holds, not held and not lent by the pool, that it has room for; once the extraction runs
    (before, they are its transports to be). None while a purchase is handed over."""
    handing = obs.incoming or "buy_ships" in obs.running_kinds()
    if EXTRACTION_STARTED not in progress.milestones or handing:
        return []
    pool = obs.trade_pool()
    taken = extracting(obs) | set(pool.ships) | set(pool.lent)
    strays = [s for s in obs.free(HAULERS) if s not in taken]
    return strays if progress.pool_size is None else strays[:max(0, progress.pool_size - len(pool.ships))]


def _adopt(pool, strays: list[str]) -> Action:
    return Action("pool:adopt", f"{strays} are held by no actor: add them to the trade pool {pool.actor_id}",
                  AddMembers(operation_id=pool.actor_id, ships=strays))
