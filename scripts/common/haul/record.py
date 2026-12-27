"""What the script remembers across restarts (the legs under way) and what it reports (every finished haul)."""
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from scripts.common.haul.hq import Detail
from scripts.common.haul.penalty import Penalty
from scripts.common.haul.trip import Actual, LegPlan
from scripts.common.progress import save_record

KEPT = 2000
SKIP = ("FUEL",)  # ANTIMATTER is cargo like any good (a jump buys its own, as ledger kind JUMP)


def cargo_of(detail: Detail | None) -> dict[str, int]:
    """What is aboard to sell."""
    return {} if detail is None else {i.symbol: i.units for i in detail.cargo.inventory if i.symbol not in SKIP}


class Running(BaseModel):
    """A leg under way."""
    actor_id: str
    side: str  # "buy" or "sell"
    buy: str | None
    sell: str
    goods: list[str]
    expected: int  # the haul's expected profit, as planned when it was bought
    requests: int
    cost: int = 0  # what a purchase leg plans to spend
    discounted: int | None = None  # `expected` less the likely shortfall
    started_at: datetime
    flows: list[tuple[str, str, str, int, float]] = []  # planned trades: market, good, side, units, when
    also: list[str] = []  # further buy stops
    stage: str = ""  # of a sale: "look" (the way and a price read), then "lot" (a transaction); "": a whole order
    plan: LegPlan | None = None  # what choosing it assumed (trip.py)


class Check(BaseModel):
    """A ship waiting for buy prices to be read before it commits (check.py)."""
    asked_at: datetime
    until: datetime
    asked: set[str] = set()  # markets asked for, ever
    waiting: set[str] = set()  # ... and still awaited


class Haul(BaseModel):
    ship: str
    buy: str | None
    sell: str
    goods: list[str]
    expected: int
    discounted: int | None = None  # ... less the likely shortfall (penalty.py, else age.py)
    actual: int  # the ledger of both legs: sales less purchases and jumps
    requests: int
    started_at: datetime
    finished_at: datetime
    paid: dict[str, int] = {}  # good -> what a unit cost
    planned: str | None = None  # the sale market planned when it was bought
    refused: list[str] = []  # markets given up: their price was under the floor
    also: list[str] = []  # further markets the goods were bought at
    tries: int = 0  # ... and failed sales: at `sale_tries` only the `max_loss` cap holds
    plan: LegPlan | None = None  # of the purchase: what `expected` rests on
    sale_plans: list[LegPlan] = []  # of each sale market headed for
    traded: Actual | None = None  # the ledger of all its orders (None: a haul older than this record)
    leftover: bool = False  # a lot a trip could not sell (carry.py): finished once sold, `expected` 0


class State(BaseModel):
    started_at: datetime
    taken: set[str] = set()  # ships this script holds (or is taking out of a pool): the ones it may release
    legs: dict[str, Running] = {}  # ship -> its running leg
    open: dict[str, Haul] = {}  # ship -> bought, not yet sold: the haul so far
    hauls: list[Haul] = []
    carried: dict[str, Haul] = {}  # "ship good" -> a leftover lot not yet sold (carry.py)
    claims: dict[str, tuple[str, datetime]] = {}  # claims.py
    avoid: dict[str, datetime] = {}  # "ship market" -> not tried again before
    notes: dict[str, str] = {}  # ship -> why it waits
    budget: int = 0  # the size of the `haul` budget last set (budget.py)
    checks: dict[str, Check] = {}  # ship -> what it waits to have read (check.py)
    penalty: Penalty | None = None  # last fitted on `hauls` (refit.py)

    def finish(self, haul: Haul) -> None:
        self.hauls = [*self.hauls, haul][-KEPT:]


def unsold(lot: Haul) -> int:
    """The units of a carried lot not sold yet."""
    bought, sold = (sum(d.units for d in side.values()) for side in (lot.traded.bought, lot.traded.sold))
    return max(0, bought - sold)


def load(path: Path, now: datetime) -> State:
    return State.model_validate_json(path.read_text()) if path.is_file() else State(started_at=now)


def save(state: State, path: Path, now: datetime) -> None:
    save_record(state, path)
    path.with_suffix(".md").write_text(summary(state, now))


def summary(state: State, now: datetime) -> str:
    lines = ["# Haul", "", f"As of {now.isoformat(timespec='seconds')}; since {state.started_at.isoformat()}.", "",
             "| window | hauls | losses | net | net / expected | net / corrected | per ship-hour "
             "| per request (est.) |",
             "|---|---|---|---|---|---|---|---|"]
    lines[3:3] = [f"Haul budget: {state.budget:,}.", "", f"Shortfall penalty: {state.penalty or 'none'}.", ""]
    ships = {h.ship for h in state.hauls} | set(state.legs)
    for name, hours in (("1 h", 1.0), ("6 h", 6.0), ("all", None)):
        span = (now - state.started_at).total_seconds() / 3600
        span = max(0.1, span if hours is None else min(hours, span))
        done = [h for h in state.hauls if hours is None or (now - h.finished_at).total_seconds() <= hours * 3600]
        net, expected = sum(h.actual for h in done), sum(h.expected for h in done)
        planned = sum(h.actual for h in done if not h.leftover)  # a leftover lot had no plan
        corrected = sum(h.expected if h.discounted is None else h.discounted for h in done)
        lines.append(f"| {name} | {len(done)} | {sum(h.actual < 0 for h in done)} | {net:,} | "
                     f"{planned / expected if expected else 0:.2f} | {planned / corrected if corrected else 0:.2f} | "
                     f"{net / span / max(1, len(ships)):,.0f} | "
                     f"{net / max(1, sum(h.requests for h in done)):,.0f} |")
    lines += ["", "## Running", ""] + [f"- {ship}: {leg.side} {', '.join(leg.goods)} -> "
                                       f"{leg.buy if leg.side == 'buy' else leg.sell}" for ship, leg in
                                       sorted(state.legs.items())]
    lines += ["", "## Waiting", ""] + [f"- {ship}: {why}" for ship, why in sorted(state.notes.items())]
    lines += ["", "## Unsold leftover (no completed performance until sold)", ""] + [
        f"- {lot.ship} {unsold(lot)} {lot.goods[0]}: cost not recovered {-lot.actual:,}"
        for _, lot in sorted(state.carried.items())]
    lines += ["", "## Last hauls", ""] + [f"- {h.finished_at:%H:%M} {h.ship} {', '.join(h.goods)} {h.buy} -> {h.sell}: "
                                          f"{h.actual:,} " + ("(leftover)" if h.leftover else
                                                              f"(planned {h.expected:,})") for h in state.hauls[-15:]]
    return "\n".join(lines) + "\n"
