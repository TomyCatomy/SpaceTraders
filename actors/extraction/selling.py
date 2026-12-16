"""What an extractor's cycle does after extracting, from the site's sale choice (sale.py): sell at the site's markets,
stand by for a transport, sell on a route, each for the goods it covers (kept goods: their backup)."""
from typing import Any

from actors.extract import ExtractCargoState
from actors.extraction.sale import SaleChoice
from actors.extraction.site import BEST, HERE, JETTISON, TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import ExtractionState
from actors.sell import SellCargoState


def reserve_room(s: ExtractionState, ship: str) -> int:
    """The room an extractor keeps free for one more extraction: its largest yield seen, else its guessed yield."""
    return s.max_yield.get(ship) or s.guess.get(ship) or 1


def _with(choice: SaleChoice, mode: str) -> list[str]:
    return [g for g, m in choice.sellers.items() if m == mode]


def _backing(choice: SaleChoice, mode: str) -> list[str]:
    return [g for g, m in choice.backups.items() if m == mode]


def extract_state(s: ExtractionState, ship: str, site: SiteSpec, choice: SaleChoice, kept: list[str]) -> Any:
    """Extract until one more yield could overflow the hold. Goods with mode jettison are dumped at once (but not
    those a diversion wants, `kept`), kept goods are never jettisoned (but, with backup jettison, what the hold has
    no room to keep), and goods with an own mode stay whatever they are worth."""
    return ExtractCargoState(ship=ship, at=site.waypoint, mode=site.mode, values=choice.values,
                             min_value=choice.keep_above, min_room=s.max_yield.get(ship) or None, burn=s.burn,
                             keep=["FUEL", *kept, *site.keep], time_value=s.time_value, drift_escape=site.drift,
                             dump=[g for g in _with(choice, JETTISON) if g not in kept], hold=list(site.keep),
                             overflow=_backing(choice, JETTISON))


def after_extracting(s: ExtractionState, ship: str, site: SiteSpec, choice: SaleChoice) -> list[Any]:
    """The cycle's steps after extraction (and delivery): selling at the site's markets, standing by for a
    transport, selling on a route; each only if the site's default or a good's mode or backup calls for it."""
    steps = []
    for mode in (HERE, TRANSPORT, BEST):
        if choice.sale == mode or _with(choice, mode) or _backing(choice, mode):
            steps.append(_stand(s, ship, site, choice) if mode == TRANSPORT else _sell(s, ship, site, choice, mode))
    return steps


def _sell(s: ExtractionState, ship: str, site: SiteSpec, choice: SaleChoice, mode: str) -> SellCargoState:
    """Sell by `mode`: the site's default goods (all but those with another mode) or just the goods with this mode;
    kept goods only their excess (the hold keeps what it has room for)."""
    mine = [*_with(choice, mode), *_backing(choice, mode)]
    others = [g for g in choice.sellers if g not in mine]
    here = mode == HERE
    return SellCargoState(ship=ship, markets=list(site.sell_at) if here else [], route=not here,
                          burn=s.burn and not here, time_value=None if here else choice.time_value,
                          jettison_unsold=True,
                          keep=["FUEL", *(others if choice.sale == mode else [])],
                          only=None if choice.sale == mode else mine, hold=list(site.keep),
                          reserve=reserve_room(s, ship))


def _stand(s: ExtractionState, ship: str, site: SiteSpec, choice: SaleChoice) -> SiteStandState:
    """Stand by (GIVE) for the goods transports take; the rest of the hold stays (`keep`). Kept goods: with a
    store they go there (`hold_kept` makes the extractor hold them once it is full), without one the extractor holds
    them; the units it has no room for are offered only where the good's backup is transport."""
    own = [g for g, m in choice.sellers.items() if m != TRANSPORT and g not in site.keep]
    only = None if choice.sale == TRANSPORT else [*_with(choice, TRANSPORT), *_backing(choice, TRANSPORT)]
    return SiteStandState(ship=ship, at=site.waypoint, role=SiteRole.GIVE, supplier=s.actor_id, burn=s.burn,
                          time_value=s.time_value, keep=["FUEL", *own], only=only,
                          keeping=list(site.keep) if site.store is None else [],
                          give_excess=_backing(choice, TRANSPORT), reserve=reserve_room(s, ship))
