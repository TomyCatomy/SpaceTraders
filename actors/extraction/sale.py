"""
Who sells a site's yield in an extractor's next cycle, and the goods' values it keeps by (`site.sale`, site.py).

Chosen when the cycle's leg is built, so a changed `sale` applies from each extractor's next cycle (never mid-sale);
the site's choice (`using`) is kept in `sale_view`, read by departure and sizing:
- TRANSPORT: dedicated transports; values net of a transport's haul to the best
  market (rank.good_values). A site with `sell_at` (a market nearby) but no transport in the actor keeps selling
  HERE meanwhile (`no_transport` in the view) and the actor asks for one (`transports_wanted` at least 1): its
  extractors never carry their cargo away for want of a transport. With transports, an extractor still sells
  HERE (`meanwhile` in the view) whenever none is at the site or due before its hold fills, where the markets
  next to the site take everything it yields.
- HERE: the extractor sells at `sell_at` (the markets next to the site); values = their prices (`sale_values`).
- AUTO: TRANSPORT where `transport >= here x (1 + AUTO_MARGIN)`, else HERE; `here` and `transport` are the mean
  values above over the goods the site is known to yield (equal shares), `transport` already net of the haul (the
  transport's round trip at the actor's `time_value` plus fuel, per hold unit). E.g. when our own sales have pushed
  the local price down. Never BEST.
- BEST (an explicit manual choice only; discouraged: the extractor leaves its site and stops extracting): the
  extractor sells on a sale route (SellCargo `route`); values = each good's best price less the extractor's own
  round trip there per hold unit, its time worth its measured rate (rates.py) x the mean `here` value (else the
  actor's `time_value`).
Per good (`site.goods`, modes.py): a good with its own mode is handled by it instead: sold by TRANSPORT / HERE / BEST,
AUTO per good, kept (KEEP: in its extractor's hold up to its capacity less one extraction's
yield; what there is no room for goes by its `site.backup`, default the site's sale), or JETTISONed right after
extraction (never FUEL, never a good a diversion wants). The choice's `sellers` and `backups` are what the legs
(legs.py) are built from; the site's `hauls` says whether any of it needs transports.
"""
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

from actors.extraction.meanwhile import find_market, sells_meanwhile
from actors.extraction.modes import AUTO_MARGIN, available_modes, resolve
from actors.extraction.rank import Hauler, good_values, keep_values
from actors.extraction.rates import rate_of
from actors.extraction.sell_here import sale_values, site_goods
from actors.extraction.site import AUTO, BEST, HERE, JETTISON, KEEP, TRANSPORT, SiteSpec
from actors.extraction.state import ExtractionState
from runtime.actor import StepContext

__all__ = ["AUTO_MARGIN", "SaleChoice", "hauls", "sale_choice", "using", "view"]
DEFAULT_SPEED, DEFAULT_HOLD = 10, 40


@dataclass
class SaleChoice:
    sale: str  # TRANSPORT, HERE or BEST: who sells this cycle's yield, where
    values: dict[str, float] = field(default_factory=dict)  # good -> value per unit (empty: keep everything)
    keep_above: float = 0.0  # goods worth less per unit are jettisoned
    time_value: float | None = None  # BEST: the sale route's value of time, credits/s
    sellers: dict[str, str] = field(default_factory=dict)  # goods with an own mode -> how this cycle handles them
    backups: dict[str, str] = field(default_factory=dict)  # kept goods -> what happens to them with no room to keep
    meanwhile: bool = False  # sold HERE only because no transport is at hand


def using(s: ExtractionState, site: SiteSpec) -> str:
    """Who sells the site's yield as of its latest leg (before any: as set, AUTO counting as HERE)."""
    return s.sale_view.get(site.waypoint, {}).get("using") or (HERE if site.sale == AUTO else site.sale)


def hauls(s: ExtractionState, site: SiteSpec) -> bool:
    """Whether the site's latest leg needs transports (its default, or a good's own mode or backup, is TRANSPORT)."""
    return bool(s.sale_view.get(site.waypoint, {}).get("hauls")) or using(s, site) == TRANSPORT


def sale_choice(s: ExtractionState, ctx: StepContext, site: SiteSpec, ship: str) -> SaleChoice:
    reader, now = getattr(ctx.cache, "reader", None), ctx.clock.now()
    if reader is None or not hasattr(reader, "system_prices") or s.system is None:
        return _finish(s, site, SaleChoice(_settle(s, site, using(s, site))), {}, [], [])
    found = site_goods(reader, site.waypoint, site.mode, now, s.site_goods.get(site.waypoint, []))
    find_market(reader, s, site, found, now)
    first = s.transports[0] if s.transports else None
    hauled = _values(reader, s, site, found, Hauler(s.speed.get(first, 15), s.capacity.get(first, 40)), s.time_value)
    here = sale_values(reader, s.system, site.sell_at, found) if site.sell_at else {}
    sale = _settle(s, site, _auto(here, hauled, found) if site.sale == AUTO else site.sale)
    meanwhile = sale == TRANSPORT and sells_meanwhile(s, ctx, site, ship, found, here, hauled)
    sale = HERE if meanwhile else sale
    values, time_value = {HERE: here, TRANSPORT: hauled}, s.time_value
    if BEST in {sale, *site.goods.values(), *site.backup.values()}:
        known = [here[g] for g in found if g in here]
        time_value = rate_of(s.rates, ship) * mean(known) if known else s.time_value
        hauler = Hauler(s.speed.get(ship, DEFAULT_SPEED), s.capacity.get(ship, DEFAULT_HOLD))
        values[BEST] = _values(reader, s, site, found, hauler, time_value)
    if site.sell_at:
        s.sale_view[site.waypoint]["prices"] = {g: {"here": round(here.get(g, 0.0), 2),
                                                    "transport": round(hauled.get(g, 0.0), 2)} for g in found}
    choice = _choice(s, site, sale, values[sale], found, time_value if sale == BEST else s.time_value)
    choice.meanwhile = meanwhile
    return _finish(s, site, choice, values, found, available_modes(s, site, reader, now))


def _finish(s: ExtractionState, site: SiteSpec, choice: SaleChoice, values: dict[str, dict[str, float]],
            found: list[str], available: list[str] | None = None) -> SaleChoice:
    """The site's goods with an own mode: how each is handled this cycle (modes.resolve), valued by it (never worth
    less than the jettison threshold, so they stay), and recorded in the site's view with the available modes."""
    choice.sellers, choice.backups = resolve(s, site, choice.sale, values)
    for good, mode in choice.sellers.items():
        by = choice.backups.get(good, mode) if mode == KEEP else mode
        if choice.values and mode != JETTISON:
            choice.values[good] = max(values.get(by, {}).get(good, 0.0), choice.keep_above, 1.0)
        elif mode == JETTISON:
            choice.values.pop(good, None)
    view = s.sale_view[site.waypoint]
    used = {choice.sale, *choice.sellers.values(), *choice.backups.values()}
    view["hauls"], view["meanwhile"] = choice.meanwhile or TRANSPORT in used, choice.meanwhile
    view["effective"] = {g: choice.sellers.get(g, choice.sale) for g in sorted({*found, *choice.sellers})}
    view["backups"] = dict(choice.backups)
    view["available"] = available if available is not None else available_modes(s, site)
    return choice


def _settle(s: ExtractionState, site: SiteSpec, sale: str) -> str:
    """Record the site's choice; TRANSPORT without a transport sells HERE where a market is nearby (and asks)."""
    short = sale == TRANSPORT and bool(site.sell_at) and not s.transports
    if short:
        s.transports_wanted = max(1, s.transports_wanted)
    s.sale_view[site.waypoint] = {"using": HERE if short else sale, "no_transport": short}
    return HERE if short else sale


def _values(reader: Any, s: ExtractionState, site: SiteSpec, found: list[str], hauler: Hauler,
            time_value: float) -> dict[str, float]:
    return keep_values(good_values(reader, s.system, site.waypoint, hauler, time_value), reader, s.system, found)


def _auto(here: dict[str, float], hauled: dict[str, float], found: list[str]) -> str:
    if not here:
        return TRANSPORT  # no local price known: the transports
    local = mean(here.get(g, 0.0) for g in found) if found else 0.0
    far = mean(hauled.get(g, 0.0) for g in found) if found else 0.0
    return TRANSPORT if far > 0 and far >= local * (1 + AUTO_MARGIN) else HERE


def _choice(s: ExtractionState, site: SiteSpec, sale: str, values: dict[str, float], found: list[str],
            time_value: float) -> SaleChoice:
    """`site.keep_above` over the goods the site is known to yield."""
    known = {g: v for g, v in values.items() if g in found}
    return SaleChoice(sale, values, site.keep_above(known, s.min_value_share), time_value)


def view(s: ExtractionState, site: SiteSpec) -> dict[str, Any]:
    """The site's sale mode for HQ: as set, as used by the latest leg, here vs transport net per good, the goods'
    own modes (`goods`, `backup`; `keep` and `jettison` as lists), the modes `available` and each good's `effective`."""
    return {"sale": site.sale, "using": using(s, site), "goods": dict(site.goods), "backup": dict(site.backup),
            "keep": site.keep, "jettison": site.jettison, "available": available_modes(s, site),
            **s.sale_view.get(site.waypoint, {})}
