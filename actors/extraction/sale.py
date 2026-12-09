"""
Who sells a site's yield in an extractor's next cycle, and the goods' values it keeps by (`site.sale`, site.py).

Chosen when the cycle's leg is built, so a changed `sale` applies from each extractor's next cycle (never mid-sale);
the site's choice (`using`) is kept in `sale_view`, read by departure and sizing:
- TRANSPORT: dedicated transports (and a store, if the site has one); values net of a transport's haul to the best
  market (rank.good_values). A site with `sell_at` (a market nearby) but no transport in the actor keeps selling
  HERE meanwhile (`no_transport` in the view) and the actor asks for one (`transports_wanted` at least 1): its
  extractors never carry their cargo away for want of a transport.
- HERE: the extractor sells at `sell_at` (the markets next to the site); values = their prices (`sale_values`).
- AUTO: TRANSPORT where `transport >= here x (1 + AUTO_MARGIN)`, else HERE; `here` and `transport` are the mean
  values above over the goods the site is known to yield (equal shares), `transport` already net of the haul (the
  transport's round trip at the actor's `time_value` plus fuel, per hold unit). E.g. when our own sales have pushed
  the local price down. Never BEST.
- BEST (an explicit manual choice only; discouraged: the extractor leaves its site and stops extracting): the
  extractor sells on a sale route (SellCargo `route`); values = each good's best price less the extractor's own
  round trip there per hold unit, its time worth its measured rate (rates.py) x the mean `here` value (else the
  actor's `time_value`).
"""
from dataclasses import dataclass, field
from statistics import mean
from typing import Any

from actors.extraction.rank import Hauler, good_values, keep_values
from actors.extraction.rates import rate_of
from actors.extraction.sell_here import sale_values, site_goods
from actors.extraction.site import AUTO, BEST, HERE, TRANSPORT, SiteSpec
from actors.extraction.state import ExtractionState
from runtime.actor import StepContext

# AUTO turns to transports once they net at least 25% more per unit than the local market, after their haul: a
# small gap is not worth the transports' ships (they could run contracts) nor the risk of prices moving meanwhile.
AUTO_MARGIN = 0.25
DEFAULT_SPEED, DEFAULT_HOLD = 10, 40


@dataclass
class SaleChoice:
    sale: str  # TRANSPORT, HERE or BEST: who sells this cycle's yield, where
    values: dict[str, float] = field(default_factory=dict)  # good -> value per unit (empty: keep everything)
    keep_above: float = 0.0  # goods worth less per unit are jettisoned
    time_value: float | None = None  # BEST: the sale route's value of time, credits/s


def using(s: ExtractionState, site: SiteSpec) -> str:
    """Who sells the site's yield as of its latest leg (before any: as set, AUTO counting as HERE)."""
    return s.sale_view.get(site.waypoint, {}).get("using") or (HERE if site.sale == AUTO else site.sale)


def sale_choice(s: ExtractionState, ctx: StepContext, site: SiteSpec, ship: str) -> SaleChoice:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "system_prices") or s.system is None:
        return SaleChoice(_settle(s, site, using(s, site)))
    found = site_goods(reader, site.waypoint, site.mode, ctx.clock.now(), s.site_goods.get(site.waypoint, []))
    first = s.transports[0] if s.transports else None
    hauled = _values(reader, s, site, found, Hauler(s.speed.get(first, 15), s.capacity.get(first, 40)), s.time_value)
    here = sale_values(reader, s.system, site.sell_at, found) if site.sell_at else {}
    sale = _settle(s, site, _auto(here, hauled, found) if site.sale == AUTO else site.sale)
    if sale == BEST:
        known = [here[g] for g in found if g in here]
        time_value = rate_of(s.rates, ship) * mean(known) if known else s.time_value
        hauler = Hauler(s.speed.get(ship, DEFAULT_SPEED), s.capacity.get(ship, DEFAULT_HOLD))
        return _choice(s, site, BEST, _values(reader, s, site, found, hauler, time_value), found, time_value)
    if site.sell_at:
        s.sale_view[site.waypoint]["prices"] = {g: {"here": round(here.get(g, 0.0), 2),
                                                    "transport": round(hauled.get(g, 0.0), 2)} for g in found}
    return _choice(s, site, sale, here if sale == HERE else hauled, found, s.time_value)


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
    """The site's sale mode for HQ: as set, as used by the latest leg, and here vs transport net per good."""
    return {"sale": site.sale, "using": using(s, site), **s.sale_view.get(site.waypoint, {})}
