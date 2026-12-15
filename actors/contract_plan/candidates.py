"""The inputs of the sourcing rule (sourcing.py) from the plan, the running operations and the cache."""
from collections import defaultdict
from typing import Any

from actors.contract_plan.sourcing import BuyOption, ExtractOption
from actors.contract_plan.state import ContractPlanState
from actors.extract import SIPHON
from actors.extraction import SIPHON_GOODS, ExtractionState, Hauler, SiteSpec, good_values
from actors.extraction.departure import active_extractors
from actors.extraction.rates import site_rate
from actors.routing import distance, travel_seconds
from runtime.actor import StepContext

DEFAULT_SPEED = 15  # a hauler's speed when the plan has not read it


def buy_option(s: ContractPlanState, good: str, dest: str) -> BuyOption | None:
    """Buying `good` at its chosen seller: the known price, the round trip, and the holds of the plan's buyers (the
    ship, its buyers and the `borrow` it may ask for). None without a seller or a known price."""
    seller = s.sellers.get(good)
    price = s.prices_seen.get(seller, {}).get(good) if seller else None
    coords = s.coords or {}
    if price is None or seller not in coords or dest not in coords:
        return None
    trip = travel_seconds(distance(coords[seller], coords[dest]), s.speed or DEFAULT_SPEED)
    return BuyOption(price=price, round_trip=2 * trip, hold=max(1, s.cargo_capacity) * (1 + len(s.buyers) + s.borrow))


def extraction_options(s: ContractPlanState, ctx: StepContext, good: str, dest: str) -> list[ExtractOption]:
    """The running extraction operations of the plan's system that yield `good`."""
    reader = getattr(ctx.cache, "reader", None)
    if s.extraction == "never" or reader is None or ctx.supervisor is None or dest not in (s.coords or {}):
        return []
    ops = [op for op in ctx.supervisor.running() if _usable(op, s)]
    found = (_option(op, s, ctx, reader, good, s.coords[dest]) for op in ops)
    return [option for option in found if option is not None]


def _usable(op: Any, s: ContractPlanState) -> bool:
    return (isinstance(op, ExtractionState) and not op.finished and not op.paused and not op.stopping
            and op.system == s.system and any(op.extractors()))


def _option(op: ExtractionState, s: ContractPlanState, ctx: StepContext, reader: Any, good: str,
            dest: tuple[int, int]) -> ExtractOption | None:
    """The operation's yield of `good` and its normal profit, from its measured rates (per site: the kept units per
    second its extractors yield, split by the goods' shares), the net values of its goods at the best known markets
    (the transports' haul netted out, as the operation sells them), and the cached surveys."""
    now, rate, profit, weighted, lead = ctx.clock.now(), 0.0, 0.0, 0.0, None
    for site in op.sites:
        total = site_rate(op.rates, site, active_extractors(op, site))
        shares = _shares(op, site, reader, now)
        values = good_values(reader, op.system, site.waypoint, _hauler(op), op.time_value)
        floor = op.min_value_share * max((values.get(g, 0.0) for g in shares), default=0.0)
        profit += total * sum(share * values.get(g, 0.0) for g, share in shares.items()
                              if values.get(g, 0.0) >= floor)
        if shares.get(good, 0.0) > 0 and total > 0:
            got = total * shares[good]
            rate, weighted = rate + got, weighted + got * max(0.0, values.get(good, 0.0))
            lead = min(lead if lead is not None else float("inf"), _lead(op, s, site, dest, total))
    if rate <= 0 or lead is None:
        return None
    return ExtractOption(op_id=op.actor_id, rate=rate, lead=lead, profit_per_s=profit, unit_value=weighted / rate,
                         hold=_hauler(op).capacity)


def _shares(op: ExtractionState, site: SiteSpec, reader: Any, now) -> dict[str, float]:
    """good -> its share of the site's yield: the valid surveys' deposits (weighted by size), else the goods the
    site has been seen to yield at equal shares, else (a gas giant) the gases at equal shares."""
    weights: dict[str, float] = defaultdict(float)
    views = reader.surveys(waypoint=site.waypoint, valid_at=now) if site.mode != SIPHON else []
    for v in views:
        for deposit in set(v.deposits):
            weights[deposit] += _SIZE.get(v.size, 1) * v.share(deposit)
    if not weights:
        known = list(SIPHON_GOODS) if site.mode == SIPHON else op.site_goods.get(site.waypoint, [])
        return {g: 1 / len(known) for g in known}
    whole = sum(weights.values())
    return {g: w / whole for g, w in weights.items()}


_SIZE = {"SMALL": 1, "MODERATE": 2, "LARGE": 3}


def _hauler(op: ExtractionState) -> Hauler:
    first = op.transports[0] if op.transports else None
    return Hauler(op.speed.get(first, DEFAULT_SPEED), op.capacity.get(first, 40))


def _lead(op: ExtractionState, s: ContractPlanState, site: SiteSpec, dest: tuple[int, int], rate: float) -> float:
    """Seconds until the first units arrive: a transport fills its hold at the site's rate, then flies to the
    contract (a site selling here fills an extractor's hold at its own rate)."""
    hauler = _hauler(op)
    here = (s.coords or {}).get(site.waypoint)
    trip = travel_seconds(distance(here, dest), max(1, hauler.speed)) if here else 0
    return hauler.capacity / max(rate, 1e-6) + trip
