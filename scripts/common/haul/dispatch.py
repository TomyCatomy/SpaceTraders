"""The next leg of each free hauler: a sale when it holds goods, else a purchase. Each choice counts the others'."""
import logging
from dataclasses import replace
from datetime import datetime
from functools import partial

from scripts.common.haul.carry import close_sold, split
from scripts.common.haul.check import Checks
from scripts.common.haul.claims import claim, claimed, prune
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.cost import fill_costs
from scripts.common.haul.floor import candidates, final, least
from scripts.common.haul.hq import Detail, HaulHq, Vessel
from scripts.common.haul.look import Look
from scripts.common.haul.model import Flow, Leg, Ship
from scripts.common.haul.orders import buy_order, sell_order
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Haul, Running, State, cargo_of
from scripts.common.haul.trip import Actual, planned

log = logging.getLogger("haul")


class Dispatch:
    def __init__(self, hq: HaulHq, state: State, look: Look, cfg: HaulConfig, now: datetime, checks: Checks,
                 tagged: bool = False):
        self.hq, self.state, self.look, self.cfg, self.now, self.checks = hq, state, look, cfg, now, checks
        self.tagged = tagged  # purchases draw from the haul budget (budget.py)

    async def run(self, free: list[Vessel]) -> None:
        self.state.avoid = {k: at for k, at in self.state.avoid.items() if at > self.now}
        prune(self.state.claims, self.now)
        read = [(vessel, await self.hq.detail(vessel.symbol)) for vessel in free]
        for vessel, detail in sorted(read, key=lambda r: not cargo_of(r[1])):  # sales first: their goods are bought
            await self._ship(vessel, detail)

    async def _ship(self, vessel: Vessel, detail: Detail | None) -> None:
        symbol = vessel.symbol
        if detail is None:
            self.state.notes[symbol] = "HQ has not read the ship"
            return
        ship = Ship(symbol, detail.nav.waypointSymbol, vessel.cargo.capacity, detail.engine.speed)
        cargo = cargo_of(detail)
        close_sold(self.state, symbol, cargo, self.now)
        avoid = {k.split(" ", 1)[1] for k in self.state.avoid if k.startswith(symbol + " ")}
        if cargo:
            haul = await self._haul(symbol, cargo)
            if sales := self._sales(ship, haul, cargo, avoid):
                await self._start(ship, "sell", sales, sell_order)
                return
            self._keep(symbol, cargo)
            ship = replace(ship, capacity=ship.capacity - sum(cargo.values()))
            room = ship.capacity >= self.cfg.min_cargo
            if room or haul.traded and haul.traded.sold:
                split(self.state, symbol, cargo, self.now)  # no next trade is this one's
            if not room:
                return  # no room for another trade: it waits for a price
        await self._purchase(ship, avoid, frozenset(cargo))

    async def _purchase(self, ship: Ship, avoid: set[str], held: frozenset) -> None:
        planner = self._planner(claimed(self.state.claims), held)
        legs = [leg for leg in planner.purchases(ship, await self._funds()) if leg.buy not in avoid]
        if not legs:
            if held:
                return  # the note says why it holds
            log.info("%s idle at %s: %d trade pairs in reach, none worth a leg", ship.symbol, ship.waypoint,
                     planner.reachable)
        elif await self.checks.hold(ship.symbol, legs[0], self.cfg, self.now):
            self.state.notes[ship.symbol] = f"waiting for a price read before buying at {legs[0].buy}"
            return
        await self._start(ship, "buy", legs, partial(buy_order, tagged=self.tagged))

    async def _haul(self, symbol: str, cargo: dict[str, int]) -> Haul:
        """The open haul of the goods aboard (one is opened for goods it has none for), with what they cost."""
        haul = self.state.open.get(symbol) or Haul(
            ship=symbol, buy=None, sell="", goods=sorted(cargo), expected=0, actual=0, requests=0,
            started_at=self.now, finished_at=self.now, traded=Actual())
        self.state.open[symbol] = haul
        await fill_costs(self.hq, haul, cargo)
        return haul

    def _sales(self, ship: Ship, haul: Haul, cargo: dict[str, int], avoid: set[str]) -> list[Leg]:
        """Where the goods aboard may go within the cap: not to a market given up, unless there is no other."""
        planner = self._planner(claimed(self.state.claims, but=ship.symbol))
        cap = least(self.cfg, haul, cargo)
        given_up = set() if final(haul, self.cfg) else set(haul.refused)
        legs = planner.sales_of(ship, cargo, avoid | given_up, cap)
        if not legs and given_up and (legs := planner.sales_of(ship, cargo, avoid, cap)):
            haul.tries = self.cfg.sale_tries
        return candidates(legs, haul, self.cfg)

    def _keep(self, symbol: str, cargo: dict[str, int]) -> None:
        held = ", ".join(f"{units} {good}" for good, units in sorted(cargo.items()))
        why = f"holding {held}: no market in reach pays enough (at most {self.cfg.max_loss:.0%} under cost)"
        if self.state.notes.get(symbol) != why:
            log.info("%s %s", symbol, why)
        self.state.notes[symbol] = why

    def _planner(self, taken: frozenset, without: frozenset = frozenset()) -> Planner:
        planned = [Flow(*f, planned=True) for leg in self.state.legs.values() for f in leg.flows]
        impact = self.look.impact(self.cfg, planned)
        return Planner(self.look.universe, impact, self.cfg, self.now.timestamp(), taken, without,
                       self.state.penalty)

    async def _funds(self) -> float:
        read = await self.hq.agent()
        committed = sum(leg.cost for leg in self.state.legs.values() if leg.side == "buy")
        return (read.agent.credits if read else 0) * self.cfg.cash_share - committed

    async def _start(self, ship: Ship, side: str, legs: list[Leg], order) -> None:
        if not legs:
            self.state.notes[ship.symbol] = f"no {side} leg found"
            return
        leg = legs[0]
        actor_id, refused = await self.hq.start_leg(order(ship.symbol, leg))
        if actor_id is None:
            self.state.notes[ship.symbol] = f"HQ refused the {side} leg: {refused}"
            return
        self.state.notes.pop(ship.symbol, None)
        self.state.legs[ship.symbol] = self._running(ship, side, leg, actor_id)
        self.checks.done(ship.symbol)
        claim(self.state.claims, ship.symbol, leg, self.now, self.cfg.claim_hold)
        aged = f" ({leg.corrected:,} corrected)" if leg.corrected != leg.profit else ""
        log.info("%s %s %s at %s: expects %s%s in %.0f s", ship.symbol, side, [lot.good for lot in leg.lots],
                 ", ".join([leg.buy, *leg.more]) if leg.buy else leg.sell, f"{leg.profit:,}", aged, leg.seconds)

    def _running(self, ship: Ship, side: str, leg: Leg, actor_id: str) -> Running:
        haul = self.state.open.get(ship.symbol)
        return Running(actor_id=actor_id, side=side, buy=leg.buy or (haul and haul.buy), sell=leg.sell,
                       also=list(leg.more) or (haul.also if haul else []),
                       goods=[lot.good for lot in leg.lots],
                       expected=(haul.expected if haul else 0) + (leg.profit if side == "buy" else 0),
                       discounted=_discounted(haul, side, leg),
                       requests=leg.requests if side == "sell" else max(8, leg.requests // 2),
                       stage="look" if side == "sell" else "",
                       cost=sum(lot.cost for lot in leg.lots), started_at=self.now,
                       plan=planned(leg, self.look.universe, self.now.timestamp()),
                       flows=[(f.market, f.good, f.side, f.units, f.at) for f in leg.flows])


def _discounted(haul: Haul | None, side: str, leg: Leg) -> int | None:
    """The haul's expected profit less the discounts: what was aboard already, plus a purchase."""
    before = haul and (haul.expected if haul.discounted is None else haul.discounted)
    return (before or 0) + (leg.corrected if side == "buy" else 0)
