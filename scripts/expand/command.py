"""
The command ship, once the gate is complete: contracts or trading, the startup run's choice
(`scripts/common/command/`), from the measured contract runs. The first look adopts what runs in HQ (a place in a trade
pool: trading; a contract plan or a contract rule: contracts) and changes nothing that is already as chosen.
Contracts: a contract rule for the ship is on and it leaves the pool. Trading: the rule is deleted and it joins its
system's trade pool (starting one if there is none).
"""
from datetime import timedelta

from scripts.common.actions import Action, wait
from scripts.common.api import AddRule, DeleteRule, DispatcherView, Policy, Rule, ShipInfo, StartOperation
from scripts.common.command import (
    CONTRACT,
    TRADE,
    ContractWindow,
    choose_mode,
    contract_rule,
    join_pool,
    leave_pool,
    losing,
    quoted_rate,
    trade_rate,
    window_of,
)
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq, Operation
from scripts.expand.look import ENDED, Look
from scripts.expand.markets.look import POOL, pool_system
from scripts.expand.progress import ExpandProgress

RULE_ID = "expand-contract"


async def command_ship(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    if progress.growth.cut_at:  # contracts are over for good (growth/shed.py)
        return []
    view = await hq.observation()
    ship = next((s for s in view.ships if s.role == "COMMAND"), None)
    if not cfg.command_choice or ship is None:
        return []
    if ship.symbol in view.held:
        return [wait("command", f"{ship.symbol} is held by hand: left alone")]
    pool = await _pool(hq, look, ship)
    rules = _contract_rules(view, ship.symbol)
    window = window_of(await hq.contract_outcomes(), look.now, cfg)
    actions = []
    if progress.command_mode is None:
        actions.append(_adopt(view, ship.symbol, pool, rules, window, progress, look))
    rate = await _trading(hq, ship, pool, look, cfg)
    choice = choose_mode(window, rate, progress.command_mode, progress.command_mode_at, look.now, cfg)
    if choice.mode != progress.command_mode:
        progress.command_mode, progress.command_mode_at = choice.mode, look.now
        actions.append(Action("command", f"the command ship goes to {choice.mode}: {choice.text}",
                              milestone=f"command:{choice.mode}"))
    if progress.command_mode == CONTRACT:
        return actions + _contracts(ship, pool, rules, cfg)
    return actions + await _trades(hq, view, ship, pool, rules, cfg)


def _has(pool: Operation | None, ship: str) -> bool:
    return pool is not None and any(m.ship == ship for m in pool.ships)


async def _pool(hq: ExpandHq, look: Look, ship: ShipInfo) -> Operation | None:
    """The trade pool the ship is in, else its system's."""
    pools = [op for op in await hq.operations_of("trade") if op.status not in ENDED]
    mine = next((op for op in pools if _has(op, ship.symbol)), None)
    return mine or next((op for op in pools if pool_system(op, look) == ship.system), None)


def _contract_rules(view: DispatcherView, ship: str) -> list[Rule]:
    """The stored contract rules meant for the command ship alone."""
    return [r for r in Policy.model_validate(view.policy).rules
            if r.job == "contract" and (r.roles == ["COMMAND"] or r.ships == [ship])]


def _adopt(view: DispatcherView, ship: str, pool: Operation | None, rules: list[Rule], window: ContractWindow,
           progress: ExpandProgress, look: Look) -> Action:
    planned = any(a.kind == "contract_plan" and a.ship == ship for a in view.actors)
    since = look.now
    if _has(pool, ship):
        mode = TRADE
    elif planned or any(r.enabled for r in rules):
        mode = CONTRACT
    else:  # nothing runs: the measured runs decide at once
        mode, since = (TRADE if losing(window) else CONTRACT), None
    progress.command_mode, progress.command_mode_at = mode, since
    return Action("command:adopt", f"the command ship's mode is {mode}"
                                   f"{'' if since is None else ', as it runs now'}", milestone="command:adopted")


async def _trading(hq: ExpandHq, ship: ShipInfo, pool: Operation | None, look: Look, cfg: ExpandConfig) -> str:
    """Trading's rate for the log."""
    since = look.now - timedelta(seconds=cfg.choice_window + 3600)
    measured = None if pool is None else trade_rate(await hq.trade_rounds(pool.id, since), look.now, cfg)
    if measured is not None:
        return f"{measured:,.0f}/h (measured)"
    return f"{quoted_rate(await _quote(hq, ship, cfg), cfg):,.0f}/h (quoted)"


async def _quote(hq: ExpandHq, ship: ShipInfo, cfg: ExpandConfig) -> float:
    speed = await hq.ship_speed(ship.symbol)
    return await hq.trade_rate(ship.system, speed or cfg.trader_speed, ship.cargo_capacity, ship.fuel_capacity,
                               cfg.price_age)


def _contracts(ship: ShipInfo, pool: Operation | None, rules: list[Rule], cfg: ExpandConfig) -> list[Action]:
    actions = []
    if not rules:
        rule = contract_rule(RULE_ID, cfg.contract_borrow, cfg.route_trade)
        actions.append(Action("command:rule", f"add rule {RULE_ID}: contracts for {ship.symbol}",
                              AddRule(rule=rule.model_dump(mode="json"), position=0)))
    elif not any(r.enabled for r in rules):
        actions.append(wait("command:rule", f"the contract rule {rules[0].id} was disabled by hand: left so"))
    if _has(pool, ship.symbol):
        actions.append(leave_pool(ship.symbol, ship.cargo_units, pool.id, "for contracts"))
    return actions


async def _trades(hq: ExpandHq, view: DispatcherView, ship: ShipInfo, pool: Operation | None, rules: list[Rule],
                  cfg: ExpandConfig) -> list[Action]:
    actions = [Action(f"command:rule:{r.id}", f"delete rule {r.id}: {ship.symbol} trades", DeleteRule(rule_id=r.id))
               for r in rules]
    if _has(pool, ship.symbol):
        return actions
    leased = ship.symbol in view.leased
    if pool is not None:
        return actions + [join_pool(ship.symbol, pool.id, leased)]
    if leased or await _quote(hq, ship, cfg) <= 0:
        return actions + [wait("command:join", f"{ship.symbol} trades once it is free and a route pays")]
    command = StartOperation(kind="trade", ships={"ship": [ship.symbol]}, labels=["expand", POOL + ship.system])
    return actions + [Action("command:join", f"{ship.symbol} starts the trade pool of {ship.system}", command)]
