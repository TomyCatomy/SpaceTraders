"""Who gets what with several budgets, pure.

The cash fills each budget's target in `funding` order; the default budget has the rest. A claim draws from the
budgets of its chain (specs.chain): first from the first one, ranked against the claims at home there; what that does
not cover it asks of the next, behind (or, `jumps`, ahead of) the claims at home. The default budget keeps its own
rank (ranking.py): jumps, contracts, ships by score, the gate. Jumps come first of all and may draw from any budget
that has routes (specs.chain).
"""
from dataclasses import dataclass

from runtime.budget.kinds import TIERS, ClaimKind
from runtime.budget.specs import MAIN, BudgetSpec, chain


@dataclass
class _Demand:
    claim: object
    chain: list[str]
    open: int
    got: int = 0


def _main_order(d: _Demand) -> tuple:
    c = d.claim
    return TIERS.get(c.kind, len(TIERS)), -(c.score or 0.0), c.created_at, c.key


class _Pots:
    def __init__(self, specs: list[BudgetSpec], claims: list, me, credits: int):
        self.specs = {s.name: s for s in specs}
        self.cash, left = {}, credits
        for spec in sorted(specs, key=lambda s: (-s.funding, s.name)):
            self.cash[spec.name] = max(0, min(spec.cash_target, left))
            left -= self.cash[spec.name]
        self.cash[MAIN] = left
        for c in claims:
            if c.key != me.key and c.reserved:
                self._spend(chain(specs, c.kind, c.key), c.reserved)

    def _spend(self, order: list[str], amount: int) -> None:
        """What a claim already holds comes out of its budgets in turn, the rest out of the default one."""
        for name in order:
            taken = min(amount, max(0, self.cash[name]))
            self.cash[name] -= taken
            amount -= taken
        self.cash[MAIN] -= amount

    def draw(self, d: _Demand, name: str, amount: int) -> None:
        taken = min(amount, max(0, self.cash[name]))
        self.cash[name] -= taken
        d.open -= taken
        d.got += taken


class _Allocation:
    def __init__(self, specs, claims, me, credits):
        self.pots = _Pots(specs, claims, me, credits)
        self.demands = [_Demand(c, chain(specs, c.kind, c.key), c.need if c.key == me.key else c.open)
                        for c in claims]
        self.me = next(d for d in self.demands if d.claim.key == me.key)

    def run(self) -> int:
        self._jumps()
        self._main_home()
        self._spill(jumping=True)
        self._homes()
        self._spill(jumping=False)
        return self.me.got

    def _rank(self, d: _Demand, name: str) -> tuple:
        route = self.pots.specs[name].route(d.claim.kind, d.claim.key)
        score = d.claim.score
        return (-(score * route.boost) if score is not None else float("inf")), d.claim.created_at, d.claim.key

    def _from_main(self, d: _Demand) -> None:
        self.pots.draw(d, MAIN, d.open)

    def _jumps(self) -> None:
        """Jumps are funded before everything else, along their whole chain (specs.chain)."""
        jumps = [d for d in self.demands if d.claim.kind is ClaimKind.JUMP]
        for d in sorted(jumps, key=lambda d: (d.claim.created_at, d.claim.key)):
            for name in d.chain:
                self.pots.draw(d, name, d.open)

    def _main_home(self) -> None:
        for d in sorted((d for d in self.demands if d.chain[0] == MAIN), key=_main_order):
            self._from_main(d)

    def _payable(self, d: _Demand) -> bool:
        return d.open <= sum(max(0, self.pots.cash[n]) for n in d.chain)

    def _compounds(self, name: str) -> bool:
        route = self.pots.specs[name].route(self.me.claim.kind, self.me.claim.key)
        return route is not None and route.compounds

    def _homes(self) -> None:
        for name in sorted(self.pots.specs, key=lambda n: -self.pots.specs[n].priority):
            for d in sorted((d for d in self.demands if d.chain[0] == name), key=lambda d: self._rank(d, name)):
                if d is not self.me and self._compounds(name) and not self._payable(d):
                    continue
                self.pots.draw(d, name, d.open)

    def _spill(self, jumping: bool) -> None:
        """What a claim's first budget did not cover, asked of the next ones: the jumping claims before the
        budgets' own queues, the others after them."""
        for d in sorted((d for d in self.demands if len(d.chain) > 1), key=self._home_order):
            for name in d.chain[1:]:
                route = None if name == MAIN else self.pots.specs[name].route(d.claim.kind, d.claim.key)
                if bool(route and route.jumps) is not jumping:
                    continue
                if name == MAIN:
                    self._from_main(d)
                else:
                    self.pots.draw(d, name, d.open)

    def _home_order(self, d: _Demand) -> tuple:
        home = d.chain[0]
        if home == MAIN:
            return (0, "", _main_order(d))
        return (-self.pots.specs[home].priority, home, self._rank(d, home))


def available_with(specs: list[BudgetSpec], claims: list, me, credits: int) -> int:
    """The most `me` may hold reserved now, with `specs` beside the default budget."""
    claims = [c for c in claims if c.key != me.key] + [me]
    return max(me.reserved, _Allocation(specs, claims, me, credits).run())
