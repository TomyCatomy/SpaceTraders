"""
The sourcing rule (pure): where a contract's good comes from, buying or running extraction operations.

A contract may take (`ContractPlanState.extraction`, default `auto`) part of the output of an extraction operation
that already runs and yields the good, instead of or besides buying: the operation's transports (or its extractors)
carry the good to the contract instead of selling it (actors/extraction/diversion.py), and the plan gives it back
when the contract ends. The rule, per good (`decide`):

1. The buy-only plan: `buy_cost(units)` = units x the cheapest known price + the antimatter of a round trip through
   the jump gates (both ways) per round when the seller is in another system; `buy_seconds` = rounds (units over the
   hold of all the plan's buying ships) x the round trip seller -> destination -> seller, jump cooldowns included.
2. An operation is used only if its opportunity cost for the units it would carry is LESS than what buying the same
   units would cost: `opportunity` = its normal profit over the time it would be diverted (profit per second x
   units / the good's yield rate; at least units x the good's normal net value per unit), plus the antimatter of
   its deliveries' jumps (both ways) when its site is in another system (candidates.py / xsys.py: the cached gate
   links, up to 3 jumps; the jump cooldowns count as time in its lead).
3. Extraction supplies only what it delivers BEFORE buying would (a claim that arrives later only holds the units
   back): at most what it can yield within the window, `WINDOW_FACTOR` (0.8, a margin) x the buy-only time:
   rate x (window - lead), lead being the first unit's haul to the contract. The operations with
   the lowest opportunity cost per unit come first. If they cover every unit within the window nothing is bought;
   otherwise the rest is bought at once (supplement), as the plan always did.
4. No known seller, or no known price (or mode `only`): extraction (every operation yielding the good, whatever
   it costs) is the only source; with `never`, or no operation yields the good, the plan buys only.
Every claim lapses at the end of the window (the contract then buys what is still missing). The result is recorded
on the plan (`Sourcing`: per good the choices, the units to buy, the numbers compared and why).
"""
import math
from dataclasses import dataclass
from datetime import timedelta

from actors.contract_plan.sourcing_models import Choice, GoodSourcing

EXTRACTION_MODES = ("auto", "never", "only")  # `only`: no buying at all, running extraction operations supply it
WINDOW_FACTOR = 0.8  # extraction must deliver within this share of the buy-only time (it must beat buying)
MIN_WINDOW = timedelta(minutes=10)  # the claim of a plan with no buy time to compare (divert.py) lasts this long


@dataclass(frozen=True)
class BuyOption:
    """Buying the good at its cheapest known seller: `hold` units per round (all the plan's buyers together), one
    round trip of `round_trip` seconds, and the antimatter of a round trip's jumps (`jump_cost`, both ways)."""
    price: float
    round_trip: float
    hold: int
    jump_cost: float = 0.0


@dataclass(frozen=True)
class ExtractOption:
    """One running extraction operation that yields the good: `rate` units per second of it, `lead` seconds from now
    to the first unit's arrival at the contract, its normal `profit_per_s` and the net `unit_value` of the good as it
    sells it, `hold` units per delivery trip and `jump_cost` per round trip when it is in another system."""
    op_id: str
    rate: float
    lead: float
    profit_per_s: float
    unit_value: float
    hold: int = 40
    jump_cost: float = 0.0
    via: tuple[str, ...] = ()  # in another system: the gates its transports jump to in turn, there ...
    back: tuple[str, ...] = ()  # ... and back (carried into the Choice for the delivery)


def rounds(units: int, hold: int) -> int:
    return math.ceil(units / max(1, hold))


def buy_cost(buy: BuyOption, units: int) -> float:
    return units * buy.price + rounds(units, buy.hold) * buy.jump_cost


def buy_seconds(buy: BuyOption, units: int) -> float:
    return rounds(units, buy.hold) * buy.round_trip


def opportunity(option: ExtractOption, units: int) -> float:
    """Profit the operation gives up while it yields `units` of the good (it keeps working, but its transports
    carry them to the contract), the antimatter of its trips' jumps included."""
    profit = option.profit_per_s * units / option.rate if option.rate > 0 else math.inf
    return max(profit, units * option.unit_value) + rounds(units, option.hold) * option.jump_cost


def extraction_seconds(option: ExtractOption, units: int) -> float:
    return option.lead + units / option.rate if option.rate > 0 else math.inf


def window_of(buy: BuyOption | None, units: int) -> float:
    """The seconds extraction has: WINDOW_FACTOR x the buy-only time (no buy option: no limit)."""
    return math.inf if buy is None else WINDOW_FACTOR * buy_seconds(buy, units)


def _capacity(option: ExtractOption, window: float) -> int:
    return 0 if option.rate <= 0 or window <= option.lead else math.floor(option.rate * (window - option.lead))


def _eligible(option: ExtractOption, buy: BuyOption | None, units: int, window: float) -> int:
    """Units the operation takes: its capacity in the window, if its opportunity cost for them is below buying."""
    n = min(units, _capacity(option, window)) if buy is not None else units
    if buy is None or n <= 0:
        return max(0, n)
    return n if opportunity(option, n) < buy_cost(buy, n) else 0


def _per_unit(option: ExtractOption, buy: BuyOption | None, units: int, window: float) -> float:
    n = max(1, min(units, _capacity(option, window)) if buy is not None else units)
    return opportunity(option, n) / n


def decide(good: str, units: int, buy: BuyOption | None, options: list[ExtractOption],
           mode: str = "auto") -> GoodSourcing:
    """Where `units` of `good` come from (see the module docstring)."""
    window = window_of(buy, units)
    cost = None if buy is None else round(buy_cost(buy, units))
    seconds = None if buy is None else round(buy_seconds(buy, units))
    base = dict(good=good, units=units, window_seconds=0 if math.isinf(window) else round(window), buy_cost=cost,
                buy_seconds=seconds)
    if mode == "never" or not options or units <= 0:
        why = "extraction is off" if mode == "never" else "no running extraction yields it"
        return GoodSourcing(**base, buy_units=units, reason=f"buy only: {why}")
    ranked = sorted(options, key=lambda o: (_per_unit(o, buy, units, window), o.op_id))
    choices, left = [], units
    for option in ranked:
        n = min(left, _eligible(option, buy, left, window)) if left > 0 else 0
        if n > 0:
            choices.append(Choice(op_id=option.op_id, units=n, seconds=round(extraction_seconds(option, n)),
                                  opportunity_cost=round(opportunity(option, n)), cross=bool(option.via),
                                  via=list(option.via), back=list(option.back)))
            left -= n
    return GoodSourcing(**base, buy_units=left, choices=choices, reason=_why(buy, choices, left))


def _why(buy: BuyOption | None, choices: list[Choice], left: int) -> str:
    if not choices:
        return "buy only: extraction would cost more than buying (or cannot yield enough in time)"
    if buy is None:
        return "extraction only: no known price to buy at" + ("" if left == 0 else f"; {left} units unsourced")
    if left == 0:
        return "extraction covers every unit within the window, nothing is bought"
    return f"extraction covers part within the window; {left} units are bought as well"
