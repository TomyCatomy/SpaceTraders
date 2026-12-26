"""What is wanted and by when, per owner, and the probes sent after it."""
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Want:
    market: str
    by: datetime  # the decision moment
    expires: datetime  # given up after this
    required: bool = False  # without the read the market is left out of the decision: go even if too late

    @property
    def system(self) -> str:
        return self.market.rsplit("-", 1)[0]


@dataclass
class Board:
    owners: dict[str, list[Want]] = field(default_factory=dict)
    errands: dict[str, Want] = field(default_factory=dict)  # probe -> what it is sent after

    def replace(self, owner: str, wants: list[Want]) -> None:
        """`owner`'s whole set; an empty one forgets it."""
        if wants:
            self.owners[owner] = wants
        else:
            self.owners.pop(owner, None)

    def wants(self, now: datetime) -> list[Want]:
        """One want a market (the earliest, required if any is), soonest first; expired ones are dropped."""
        self.owners = {o: left for o, ws in self.owners.items() if (left := [w for w in ws if w.expires > now])}
        found: dict[str, Want] = {}
        for w in sorted((w for ws in self.owners.values() for w in ws), key=lambda w: (w.by, w.market)):
            if (first := found.get(w.market)) is None:
                found[w.market] = w
            elif w.required and not first.required:
                found[w.market] = Want(first.market, first.by, first.expires, True)
        return list(found.values())

    def errand(self, ship: str) -> Want | None:
        return self.errands.get(ship)
