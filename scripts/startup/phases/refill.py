"""REFILL, every phase from FLEET on: keep the trade pool at `trade_ships` cargo ships, buying what left it for good."""
from runtime.control import AddMembers, BuyDetail
from scripts.startup import cargo
from scripts.startup.actions import Action, wait
from scripts.startup.buying import fleet_missing, purchase_wait
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS, MINERS
from scripts.startup.observe import Observation
from scripts.startup.phases.common import extracting
from scripts.startup.policy import EXTRACTION_STARTED, MINING_STARTED
from scripts.startup.progress import Phase, Progress

KEY = "refill"


def refill(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    The pool counts its running ships and the ones lent out of it (contracts and the gate borrow, and give back), so a
    loan never buys anything; a ship that left for good (taken into the extraction, lost) is bought again: one
    `AddMembers` buy entry of one at a time (handed to the pool when bought), at the cheapest known shipyard, as in
    TRADE. Priority: the phase's own purchases come first. FLEET: waits while the extraction fleet is short (the pool
    is untouched until EXTRACTION anyway). GATE (incomplete): the order keeps `gate_reserve` untouched, so BuildGate's
    floor stays; otherwise the reserve is `contract_reserve`. Nothing to do without a pool (it ended: nothing to hand
    a ship to).
    """
    pool = obs.trade_pool()
    if not cfg.pool_refill or cfg.trade_ships <= 0 or pool is None or phase in (Phase.DONE, Phase.TRADE):
        return []
    members = obs.pool_members()
    target = pool_target(obs, progress, cfg)
    if len(members) >= target:
        return []
    if "buy_ships" in obs.running_kinds():
        return [wait(KEY, f"trade pool {len(members)} of {target}: a ship purchase is running")]
    if strays := _strays(obs, progress):  # a handover a restart cut short: bought for the pool, held by no actor
        return [_adopt(pool, strays[:target - len(members)])]
    if phase is Phase.FLEET and (short := fleet_missing(obs, cfg)):
        return [wait(KEY, f"trade pool {len(members)} of {target}: the extraction fleet comes first {short}")]
    ship_type = cargo.choose(obs.cargo, cfg)
    option = obs.cargo.get(ship_type)
    price = option.price if option else obs.prices.get(ship_type) or cfg.price_estimates.get(ship_type, 0)
    reserve = max(cfg.contract_reserve, cfg.gate_reserve) if _gate_open(obs, phase) else cfg.contract_reserve
    waiting = purchase_wait(obs, progress, cfg, f"{KEY}:{ship_type}", ship_type, price, reserve)
    if waiting is not None:
        return [wait(KEY, f"trade pool {len(members)} of {target}: {waiting.text}")]
    order = AddMembers(operation_id=pool.actor_id, buy=[BuyDetail(type=ship_type, count=1, credit_reserve=reserve)])
    return [Action(f"{KEY}:{ship_type}", f"refill the trade pool {pool.actor_id}: {len(members)} of {target} "
                   f"cargo ships (the others left it for good); buy {ship_type} for it, price about {price}, credits "
                   f"{obs.credits}, reserve {reserve}" + (" (the gate's reserve)" if reserve != cfg.contract_reserve
                                                          else ""), order)]


def pool_target(obs: Observation, progress: Progress, cfg: StartupConfig) -> int:
    """The pool's size to keep: `trade_ships` (and `surplus_traders` more while `gate_surplus` credits lie idle) less
    the ships the script took out of it for good (they are no loss)."""
    members = set(obs.pool_members())
    idle = cfg.gate_surplus > 0 and (obs.credits or 0) >= cfg.gate_surplus
    wanted = cfg.trade_ships + (cfg.surplus_traders if idle else 0)
    return max(0, wanted - len([s for s in progress.pool_target_cut if s not in members]))


def _gate_open(obs: Observation, phase: Phase) -> bool:
    return phase is Phase.GATE and obs.gate is not None and not obs.gate_complete


def _strays(obs: Observation, progress: Progress) -> list[str]:
    """Cargo ships no actor holds, once the extraction runs (before, they are its stores and transports to be)."""
    if EXTRACTION_STARTED not in progress.milestones:
        return []
    held = extracting(obs)
    free = [s for s in obs.free(HAULERS) if s not in held]
    if MINING_STARTED not in progress.milestones and obs.classes().get(MINERS):
        return free[1:]  # one stays free: the mining site's store
    return free


def _adopt(pool, strays: list[str]) -> Action:
    """Cargo ships no actor holds join the pool (a fallback: a handover cut short by a restart)."""
    return Action("pool:adopt", f"{strays} are held by no actor: add them to the trade pool {pool.actor_id}",
                  AddMembers(operation_id=pool.actor_id, ships=strays))
