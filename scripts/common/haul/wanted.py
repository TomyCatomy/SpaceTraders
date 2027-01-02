"""
Timed reads: for each leg under way, ask HQ (`PUT /scouting/wanted/haul`) to have the markets of the likely next legs
freshly read when the next decisions are made: the sale when a purchase ends, the next purchase when the sale does.
The likely legs are what the planner ranks, with old prices still counted (`timed_price_age`, no age haircut) and no
profit minimum. The
whole set is replaced on every tick. An HQ without the route is left alone for `RETRY`.

HQ's fresh prices only help once this process has them, and a look reads a few systems a tick: `reread` reads the
wanted systems of a free ship again just before its next leg is chosen.
"""
import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from scripts.common.api import HqUnavailable
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq, Vessel
from scripts.common.haul.look import Look
from scripts.common.haul.model import Flow, Leg, Ship, system_of
from scripts.common.haul.plan import Planner
from scripts.common.haul.record import Running, State

log = logging.getLogger("haul")
OWNER = "haul"
RETRY = timedelta(minutes=10)
SOON = 30.0  # a decision due already is asked for this far ahead


@dataclass(frozen=True)
class Read:
    market: str
    by: float  # epoch seconds: the decision
    required: bool  # its price is too old for the planner to use as it is


class Wanted:
    def __init__(self, hq: HaulHq, look: Look):
        self.hq, self.look = hq, look
        self._ranked: dict[str, tuple[float, list[Read]]] = {}  # actor -> when ranked, what for
        self._systems: dict[str, set[str]] = {}  # ship -> systems of what was asked for it
        self._off_until: datetime | None = None
        self._asked = False

    async def reread(self, ships: list[str], now: datetime) -> None:
        """Read again what was asked for these ships, about to choose their next leg."""
        for system in sorted(set().union(*(self._systems.pop(ship, set()) for ship in ships))):
            await self.look.read(system, now.timestamp())

    async def publish(self, state: State, ships: list[Vessel], cfg: HaulConfig, now: datetime) -> None:
        """Ask for the reads of every leg under way (none when switched off)."""
        if self._off_until is not None and now < self._off_until:
            return
        try:
            reads = await self._reads(state, ships, cfg, now.timestamp()) if cfg.timed_reads else []
            if not reads and not self._asked:
                return
            body = [{"market": r.market, "by": datetime.fromtimestamp(r.by, UTC).isoformat(),
                     "required": r.required} for r in reads]
            if await self.hq.want_reads(OWNER, body):
                self._asked, self._off_until = bool(reads), None
            else:
                log.info("this HQ has no timed reads; asking again later")
                self._off_until = now + RETRY
        except HqUnavailable as error:  # the legs matter more: the next tick asks again
            log.warning("timed reads not asked for: %s", error)

    async def _reads(self, state: State, ships: list[Vessel], cfg: HaulConfig, now: float) -> list[Read]:
        vessels = {s.symbol: s for s in ships}
        self._ranked = {leg.actor_id: self._ranked[leg.actor_id] for leg in state.legs.values()
                        if leg.actor_id in self._ranked}
        merged: dict[str, Read] = {}
        for symbol, leg in state.legs.items():
            if (vessel := vessels.get(symbol)) is None:
                continue
            for r in await self._of(vessel, leg, state, cfg, now):
                if r.by - now > cfg.timed_horizon:
                    continue
                self._systems.setdefault(symbol, set()).add(system_of(r.market))
                first = merged.get(r.market)
                merged[r.market] = r if first is None else Read(
                    r.market, max(now + SOON, min(first.by, r.by)), first.required or r.required)
        return sorted(merged.values(), key=lambda r: (r.by, r.market))

    async def _of(self, vessel: Vessel, leg: Running, state: State, cfg: HaulConfig, now: float) -> list[Read]:
        ranked = self._ranked.get(leg.actor_id)
        if ranked is None or now - ranked[0] >= cfg.timed_replan:
            detail = await self.hq.detail(vessel.symbol)
            if detail is None:
                return []
            ship = Ship(vessel.symbol, detail.nav.waypointSymbol, vessel.cargo.capacity, detail.engine.speed)
            ranked = self._ranked[leg.actor_id] = now, self._rank(ship, leg, state, cfg, now)
        return [replace(r, by=max(r.by, now + SOON)) for r in ranked[1]]

    def _rank(self, ship: Ship, leg: Running, state: State, cfg: HaulConfig, now: float) -> list[Read]:
        """The markets of the best next legs at each decision this leg leads to."""
        planned = [Flow(*f, planned=True) for running in state.legs.values() for f in running.flows]
        # Near misses too: a fresh price may make one of them worth flying.
        loose = replace(cfg, price_age=cfg.timed_price_age, age_haircut=0.0, buy_age_loss=0.0, min_profit=0)
        impact = self.look.impact(cfg, planned)
        planner = Planner(self.look.universe, impact, loose, now)
        sold = [f for f in leg.flows if f[2] == "S"]
        end = max((f[4] for f in sold), default=now)
        reads = []
        if leg.side == "buy" and (bought := [f for f in leg.flows if f[2] == "B"]):
            arrive = max(f[4] for f in bought)
            cargo = {f[1]: f[3] for f in bought}
            planner.now = arrive
            sales = planner.sales_of(replace(ship, waypoint=leg.buy), cargo)[:cfg.timed_legs]
            reads += self._asks([leg.sell, *(s.sell for s in sales)], arrive, cfg)
        planner.now = end
        legs = planner.purchases(replace(ship, waypoint=leg.sell), cfg.max_cost)[:cfg.timed_legs]
        return reads + self._asks(_markets(legs), end, cfg)

    def _asks(self, markets: list[str], by: float, cfg: HaulConfig) -> list[Read]:
        return [Read(m, by, by - self._read_at(m) > cfg.price_age) for m in dict.fromkeys(markets)]

    def _read_at(self, market: str) -> float:
        return max((q.at for q in self.look.universe.quotes.get(market, {}).values()), default=0.0)


def _markets(legs: list[Leg]) -> list[str]:
    return [market for leg in legs for market in (leg.buy, leg.sell)]
