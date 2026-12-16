"""A site's per-good modes: the ones available for its ships there, and what each good is handled by this cycle."""
from datetime import datetime
from typing import Any

from actors.extraction.sell_here import NoSaleMarket, resolve_sell_at
from actors.extraction.site import AUTO, BEST, HERE, JETTISON, KEEP, TRANSPORT, SiteSpec
from actors.extraction.state import ExtractionState
from actors.multi_ship import AllocationError
from runtime.control.errors import request

AUTO_MARGIN = 0.25  # AUTO turns to transports once they net at least 25% more per unit than the local market


class ModeUnavailable(AllocationError):
    """A good's mode (or backup) the site's ships cannot use there; `fix` has a request per available mode."""
    code = "mode_unavailable"

    def __init__(self, message: str, fix: list) -> None:
        super().__init__(message)
        self.fix = fix


def available_modes(s: ExtractionState, site: SiteSpec, reader: Any = None, now: datetime | None = None) -> list[str]:
    """The modes a good may have at the site: transport needs transports (or a store), here a market within reach
    (known: `sell_at`, else found in the cache), auto both, best always (discouraged: the extractor leaves the
    site), keep and jettison always."""
    modes = []
    if s.transports or s.transports_wanted > 0 or site.store:
        modes.append(TRANSPORT)
    if site.sell_at or _market_near(s, site, reader, now):
        modes.append(HERE)
    if TRANSPORT in modes and HERE in modes:
        modes.append(AUTO)
    return [*modes, BEST, KEEP, JETTISON]


def backup_modes(available: list[str]) -> list[str]:
    return [m for m in available if m not in (AUTO, KEEP)]


def _market_near(s: ExtractionState, site: SiteSpec, reader: Any, now: datetime | None) -> bool:
    if reader is None or now is None or s.system is None:
        return False
    try:
        resolve_sell_at(reader, s.system, site.waypoint, site.mode, now, s.site_goods.get(site.waypoint, []))
    except NoSaleMarket:
        return False
    return True


def check_available(operation: str, site: SiteSpec, goods: dict[str, str], backup: dict[str, str],
                    available: list[str]) -> None:
    """ModeUnavailable (with the fix: the same request in each available mode) for any given mode not available."""
    path = f"/operations/{operation}/sites/{site.waypoint}"
    for field, given, modes in (("goods", goods, available), ("backup", backup, backup_modes(available))):
        for good, mode in given.items():
            if mode not in modes:
                fix = [request(f"{field} {good}: {m}", "PATCH", path, {field: {good: m}}) for m in modes]
                raise ModeUnavailable(f"{good}: {mode} is not available at {site.waypoint} for its ships (the "
                                      f"{field} modes there: {modes})", fix)


def _auto_good(here: float, hauled: float) -> str:
    """One good's AUTO: TRANSPORT where it nets AUTO_MARGIN more after the haul (or no local price is known)."""
    return TRANSPORT if not here or (hauled > 0 and hauled >= here * (1 + AUTO_MARGIN)) else HERE


def _one(s: ExtractionState, site: SiteSpec, mode: str, good: str, values: dict[str, dict[str, float]]) -> str:
    if mode == AUTO:
        mode = _auto_good(values.get(HERE, {}).get(good, 0.0), values.get(TRANSPORT, {}).get(good, 0.0))
    if mode == TRANSPORT and not s.transports and not site.store and site.sell_at:
        s.transports_wanted = max(1, s.transports_wanted)  # asked for; meanwhile it is sold here
        return HERE
    return mode


def resolve(s: ExtractionState, site: SiteSpec, default: str,
            values: dict[str, dict[str, float]]) -> tuple[dict[str, str], dict[str, str]]:
    """(`sellers`: each good with an own mode -> TRANSPORT / HERE / BEST / KEEP / JETTISON, `backups`: each kept good
    -> TRANSPORT / HERE / BEST / JETTISON, its backup or else the site's `default`) for this cycle. `values` is
    mode -> good -> value per unit (an AUTO good compares here and transport)."""
    sellers = {g: m if m in (KEEP, JETTISON) else _one(s, site, m, g, values) for g, m in site.goods.items()}
    backups = {g: _one(s, site, site.backup.get(g) or default, g, values) for g in site.keep}
    return sellers, backups
