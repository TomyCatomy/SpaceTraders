"""
Choosing the next trade by the sequence it starts, so a good sale does not strand the ship in a poor system.

A beam search over up to `depth` trades, each starting where the one before sold (its flights, jumps, fares and
cooldowns, hold and transaction volumes as priced by `plan_trades`). A market side a trade has used (bought a good
there, or sold it there) is not used again in the sequence: its price has moved against us. Sequences are ranked by
total profit over total time; one that runs out of trades waits DEAD_END_SECONDS for each missing one. Only the first
trade is carried out, and the next round plans again. Partial sequences are pruned twice over, by what they made so far
and by what they would make if the trades still to come paid as the best route of the system they are in; each keeps
BEAM of them, at most PER_SYSTEM ending in any one system. Pricing a system is the slow part, so HQ's other work runs
between systems.
"""
import asyncio
from dataclasses import dataclass

from actors.jump import system_of
from actors.trade.plan import TradePlan
from actors.trade.universe import Universe

LOOKAHEAD = 5  # trades a sequence holds
BEAM = 48
PER_SYSTEM = 4
DEAD_END_SECONDS = 900  # what a trade that cannot be found costs in time (a pool's NO_WORK_RERUN)


@dataclass(frozen=True)
class Sequence:
    location: str
    profit: int = 0
    seconds: int = 0
    used: frozenset = frozenset()  # (market, good, "buy" | "sell")
    first: TradePlan | None = None

    @property
    def rank(self) -> tuple[float, float]:
        """Profit per second; equal sequences: the one that starts better."""
        return self.profit / max(1, self.seconds), self.first.profit_per_hour

    def waiting(self, trades: int) -> "Sequence":
        return Sequence(self.location, self.profit, self.seconds + trades * DEAD_END_SECONDS, self.used, self.first)


async def best_first_trade(universe: Universe, start: str, depth: int = LOOKAHEAD) -> TradePlan | None:
    """The first trade of the best sequence from `start`; None if there is no trade from there."""
    beam, ended = [Sequence(start)], []
    await _priced(universe, beam)
    for left in range(depth, 0, -1):
        grown = []
        for sequence in beam:
            children = _extensions(universe, sequence)
            if not children and sequence.first is not None:
                ended.append(sequence.waiting(left))
            grown += children
        await _priced(universe, grown)
        beam = _pruned(universe, grown, left - 1)
    best = max([*ended, *beam], key=lambda s: s.rank, default=None)
    return None if best is None else best.first


def _sides(route: TradePlan) -> frozenset:
    return frozenset({(route.buy_market, route.good, "buy"), (route.sell_market, route.good, "sell")})


def _extensions(universe: Universe, sequence: Sequence) -> list[Sequence]:
    """`sequence` with each trade that can follow it."""
    found = []
    for route in universe.routes(system_of(sequence.location)):
        sides = _sides(route)
        if sides & sequence.used or (leg := universe.leg(sequence.location, route)) is None:
            continue
        first = sequence.first or universe.plan(route, leg)
        found.append(Sequence(route.sell_market, sequence.profit + leg[0], sequence.seconds + leg[1],
                              sequence.used | sides, first))
    return found


def _promise(universe: Universe, sequence: Sequence, left: int) -> float:
    """Profit per second if the `left` trades to come paid like the best unused route where it ends."""
    if not left:
        return sequence.rank[0]
    routes = universe.routes(system_of(sequence.location))
    best = next((r for r in routes if not _sides(r) & sequence.used), None)
    profit, seconds = (0, DEAD_END_SECONDS) if best is None else (best.profit, best.seconds)
    return (sequence.profit + left * profit) / max(1, sequence.seconds + left * seconds)


async def _priced(universe: Universe, sequences: list[Sequence]) -> None:
    """Price the systems the sequences end in, letting other actors and requests in after each."""
    for system in sorted({system_of(s.location) for s in sequences}):
        universe.routes(system)
        await asyncio.sleep(0)


def _pruned(universe: Universe, sequences: list[Sequence], left: int) -> list[Sequence]:
    by_promise = _best(sorted(sequences, key=lambda s: (-_promise(universe, s, left), -s.rank[1])))
    so_far = _best(sorted(sequences, key=lambda s: (-s.rank[0], -s.rank[1])))
    return list({id(s): s for s in [*by_promise, *so_far]}.values())


def _best(ranked: list[Sequence]) -> list[Sequence]:
    """The first BEAM of them, at most PER_SYSTEM ending in any one system."""
    ends: dict[str, int] = {}
    kept = []
    for sequence in ranked:
        system = system_of(sequence.location)
        if len(kept) < BEAM and ends.get(system, 0) < PER_SYSTEM:
            ends[system] = ends.get(system, 0) + 1
            kept.append(sequence)
    return kept
