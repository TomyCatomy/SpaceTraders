"""REFILL, every phase from FLEET on: keep the trade pool at `trade_ships` cargo ships, take in idle ones, and buy
more while every ship trades and trading pays."""
from scripts.startup import cargo
from scripts.startup.actions import Action, wait
from scripts.startup.api import AddMembers, BuyDetail
from scripts.startup.buying import fleet_missing, purchase_wait
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.payback import horizon, pays_back
from scripts.startup.phases.common import extracting
from scripts.startup.phases.traders import trades_waiting
from scripts.startup.policy import EXTRACTION_STARTED
from scripts.startup.progress import Phase, Progress

KEY = "refill"


def refill(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    Cargo ships no actor holds (returned, or left held) join the pool at once. The pool counts its running ships and
    the ones lent out of it (contracts and the gate borrow, and give back), so a loan alone never buys anything; a ship
    that left for good is bought again, one `AddMembers` buy entry at a time. While trades wait, more are bought up to
    `trade_ships_max` ships trading, if one pays back by the measured rate. Priority: the phase's own purchases come
    first (FLEET: the extraction fleet). Nothing to do without a pool (it ended: nothing to hand a ship to).
    """
    pool = obs.trade_pool()
    if not cfg.pool_refill or cfg.trade_ships <= 0 or pool is None or phase in (Phase.DONE, Phase.TRADE):
        return []
    if strays := _strays(obs, progress):
        return [_adopt(pool, strays)]
    members, target = obs.pool_members(), pool_target(obs, progress, cfg)
    short = len(members) < target
    if not short and not (trades_waiting(obs) and len(pool.ships) < cfg.trade_ships_max):
        return []
    what = f"trade pool {len(members)} of {target}" if short else f"{len(pool.ships)} ships trade and more would pay"
    if "buy_ships" in obs.running_kinds():
        return [wait(KEY, f"{what}: a ship purchase is running")]
    if phase is Phase.FLEET and (missing := fleet_missing(obs, cfg)):
        return [wait(KEY, f"{what}: the extraction fleet comes first {missing}")]
    return _buy(obs, progress, cfg, pool, what, short)


def _buy(obs: Observation, progress: Progress, cfg: StartupConfig, pool, what: str, short: bool) -> list[Action]:
    ship_type = cargo.choose(obs.cargo, cfg)
    option = obs.cargo.get(ship_type)
    price = option.price if option else obs.prices.get(ship_type) or cfg.price_estimates.get(ship_type, 0)
    if not short and not pays_back(price, ship_type, obs, progress, cfg, measured=True):
        return [wait(KEY, f"{what}: {ship_type} at {price} would not pay back in the "
                          f"{horizon(obs, progress, cfg):.1f} h left (before the gate, then the server reset)")]
    waiting = purchase_wait(obs, progress, cfg, f"{KEY}:{ship_type}", ship_type, price)
    if waiting is not None:
        return [Action(KEY, f"{what}: {waiting.text}", wants=waiting.wants)]
    order = AddMembers(operation_id=pool.actor_id, buy=[BuyDetail(type=ship_type, count=1)])
    return [Action(f"{KEY}:{ship_type}", f"refill the trade pool {pool.actor_id}: {what}; buy {ship_type} for it, "
                   f"price about {price}, credits {obs.credits}", order, wants=price)]


def pool_target(obs: Observation, progress: Progress, cfg: StartupConfig) -> int:
    """The pool's size to keep: `trade_ships` (and `surplus_traders` more while `gate_surplus` credits lie idle) less
    the ships the script took out of it for good or lent to the gate's feeds (they are no loss)."""
    members = set(obs.pool_members())
    idle = cfg.gate_surplus > 0 and (obs.credits or 0) >= cfg.gate_surplus
    wanted = cfg.trade_ships + (cfg.surplus_traders if idle else 0)
    return max(0, wanted - len({*progress.pool_target_cut, *progress.borrowed_feeders} - members))


def _strays(obs: Observation, progress: Progress) -> list[str]:
    """Cargo ships no actor holds and the pool has not lent, once the extraction runs (before, they are its
    transports to be). None while a purchase is handed over: its ship is about to be held by its receiver."""
    handing = obs.incoming or "buy_ships" in obs.running_kinds()
    if EXTRACTION_STARTED not in progress.milestones or handing:
        return []
    pool = obs.trade_pool()
    held = extracting(obs) | set(pool.ships) | set(pool.lent)
    return [s for s in obs.free(HAULERS) if s not in held]


def _adopt(pool, strays: list[str]) -> Action:
    """Cargo ships no actor holds join the pool (that also lifts a hold on them)."""
    return Action("pool:adopt", f"{strays} are held by no actor: add them to the trade pool {pool.actor_id}",
                  AddMembers(operation_id=pool.actor_id, ships=strays))
