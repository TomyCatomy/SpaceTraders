"""The running extraction's transports, mining and siphon sites alike, follow what they are worth (haul.py)."""
from scripts.common.api import AddMembers, RemoveMembers, RunningActor, ShipInfo
from scripts.common.earning.haul import Haul
from scripts.common.earning.settings import EarnSettings

Change = tuple[str, AddMembers | RemoveMembers]  # why, and the command


def follow_worth(haul: Haul, op: RunningActor, ships: dict[str, ShipInfo], spare: list[str], trading: float | None,
                 trades_waiting: bool, cfg: EarnSettings, since: float | None) -> Change | None:
    """
    A spare ship (one trading has no use for) joins while one more transport adds more than that ship would make
    trading (`size_band` over it), one per `size_window`: the last one must first show in the sales measured. While
    trading is short of ships and would make more with one than the extraction loses without it, a transport leaves
    (its cycle ends first). `trading`: what one more trader would make (None: not judged yet); `since`: seconds since
    the last change (`size_interval` apart at least).
    """
    if since is not None and since < cfg.size_interval:
        return None
    settled = since is None or since >= cfg.size_window
    if settled and haul.add() > (trading or 0.0) * (1 + cfg.size_band) and spare:
        order = AddMembers(operation_id=op.actor_id, role="transport", ships=spare[:1])
        return (f"{spare[0]} joins the extraction as a transport: one more adds about {haul.add():,.0f} credits/h "
                f"({haul.dumped:.0f} units/h are dumped at the site, {haul.margin:.0f} a unit better elsewhere)", order)
    if trading is None or not trades_waiting or len(op.transports) < 2:
        return None
    return _leave(haul, op, ships, trading, cfg)


def _leave(haul: Haul, op: RunningActor, ships: dict[str, ShipInfo], trading: float,
           cfg: EarnSettings) -> Change | None:
    if haul.drop() >= trading * (1 - cfg.size_band):
        return None
    ship = max((s for s in op.transports if s in ships), key=lambda s: ships[s].cargo_capacity)
    order = RemoveMembers(operation_id=op.actor_id, ships=[ship], release=True)
    return (f"{ship} leaves the extraction to trade: it would make about {trading:,.0f} credits/h there, "
            f"the extraction loses {haul.drop():,.0f}", order)


def short_unmeasured(haul: Haul | None, op: RunningActor) -> bool:
    """While the transports' worth is not measured yet, the extraction's own sizing asks for more than it has."""
    return haul is None and op.sizing.get("needed_ships", 0) > len(op.transports)
