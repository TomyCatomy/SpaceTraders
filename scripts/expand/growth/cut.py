"""Shuttles and contracts end together, for good, once the freighters earned more than the shuttles over the last
`cut_window`: the contract rules go, contract and trade operations stop, and the shuttles are scrapped (never the
command ship or a freighter; held ships are left alone)."""
from datetime import timedelta

from scripts.common.actions import Action, wait
from scripts.common.api import DeleteRule, Policy, ScrapShip, ShipInfo, StopOperation
from scripts.common.earning import trade_budget
from scripts.common.haul import load_record
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.buy import owned
from scripts.expand.growth.metrics import profit
from scripts.expand.hq import ExpandHq
from scripts.expand.look import ENDED, Look
from scripts.expand.progress import ExpandProgress
from scripts.expand.scrap import extractor

LOOKBACK = timedelta(hours=6)  # rounds are listed by their start: one finishing in the window began within this


def shuttle(ship: ShipInfo, cfg: ExpandConfig) -> bool:
    return (ship.role != "COMMAND" and 0 < ship.cargo_capacity < cfg.haul_settings().min_cargo
            and ship.fuel_capacity > 0 and not extractor(ship))


async def cut_shuttles(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, haul) -> list[Action]:
    g = progress.growth
    if g.cut_at is None:
        said = await _outearned(hq, look, progress, cfg, haul)
        if said is None:
            return []
        g.cut_at, progress.ship_fund, progress.idle_traders = look.now, 0, 0
        progress.backlog = None  # no pool waits for ships any more: it must not hold the claims
        idle = [wait("command", f"{s.symbol} (the command ship) has no more work: contracts and pools are over; "
                                "it stays where it is, free to be used by hand") for s in look.ships
                if s.role == "COMMAND"]
        return [Action("cut", f"end shuttles and contracts: {said}", milestone="shuttles:cut"), *idle,
                *await _end(hq, look, progress, cfg)]
    return await _end(hq, look, progress, cfg)


async def _outearned(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, haul) -> str | None:
    """Why the shuttles are to go (None: not yet)."""
    if progress.growth.covered < cfg.cut_window:
        return None
    since = look.now - timedelta(seconds=cfg.cut_window)
    freighters = profit(load_record(haul, look.now).hauls, since)
    skip = {s.symbol for s in owned(look, cfg)} | {s.symbol for s in look.ships if s.role == "COMMAND"}
    rounds = await hq.trade_rounds(None, since - LOOKBACK)
    shuttles = sum(r.actual for r in rounds
                   if r.actual is not None and r.finished_at and r.finished_at > since and r.ship not in skip)
    if freighters <= 0 or freighters <= shuttles:
        return None
    hours = cfg.cut_window / 3600
    return f"freighters made {freighters:,}, shuttles {shuttles:,} over {hours:.0f} h"


async def _end(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Everything still there of them, ended again each tick until gone."""
    rules = Policy.model_validate((await hq.observation()).policy).rules
    actions = [Action(f"rule:{r.id}", f"delete rule {r.id}: contracts are over", DeleteRule(rule_id=r.id))
               for r in rules if r.job == "contract"]
    actions += [_stop(op.id, op.kind) for kind in ("contract", "trade") for op in await hq.operations_of(kind)
                if op.status not in ENDED]
    actions += [_stop(op.id, "jump") for op in await hq.operations_of("station")
                if op.status not in ENDED and any(label.startswith("expand:to:") for label in op.labels)]
    for ship in (s for s in look.ships if shuttle(s, cfg)):
        actions += _scrap(ship.symbol, look, progress, cfg)
    await hq.remove_budget(trade_budget.NAME)
    return actions


def _stop(operation_id: str, what: str) -> Action:
    return Action(f"stop:{operation_id}", f"stop the {what} operation {operation_id}",
                  StopOperation(operation_id=operation_id, release=True))


def _scrap(ship: str, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    key = f"scrap:{ship}"
    if ship in look.held:
        return [wait(key, f"{ship} is held by hand: not scrapped")]
    since = progress.since(key, look.now)
    if ship in look.leased or (since is not None and since < cfg.retry_seconds):
        return []
    look.leased.add(ship)
    return [Action(key, f"scrap {ship}: the freighters earn more", ScrapShip(ship=ship))]
