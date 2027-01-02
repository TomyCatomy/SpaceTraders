"""Refusals of extraction changes that carry ready-made requests (`fix`) for what would make them possible."""
from typing import Any

from actors.extraction.modes import ModeUnavailable
from actors.extraction.reach import cannot_return
from actors.extraction.site import AUTO, BEST, HERE, TRANSPORT
from actors.jobs import ShipInfo
from runtime.control.errors import request


def stuck_selling(operation_id: str | None, waypoint: str, modes: set[str], ships: list[str]) -> ModeUnavailable:
    """Extractors that cannot leave the site and return (a one-way drift) cannot sell themselves (here, auto, best):
    `fix` sells by transport."""
    base = f"/operations/{operation_id}" if operation_id else "/operations"
    fix = [request(f"sell by transport at {waypoint}", "PATCH" if operation_id else "POST",
                   f"{base}/sites/{waypoint}" if operation_id else base, {"sale": TRANSPORT} if operation_id else None),
           request("add a transport (give `ships`)", "POST", f"{base}/ships" if operation_id else base,
                   {"role": "transport"} if operation_id else None)]
    return ModeUnavailable(f"{', '.join(sorted(modes))} is not available at {waypoint}: {', '.join(ships)} can leave "
                           "it but not come back (a one-way drift), so they cannot sell their own cargo; sell by "
                           "transport", fix)


def check_return(operation_id: str | None, reader: Any, system: str, waypoint: str, ships: list[ShipInfo | None],
                 modes: set[str | None]) -> None:
    """ModeUnavailable if any of `modes` that sells the extractors' own cargo goes to a site they cannot leave and
    return to."""
    selling = {m for m in modes if m in (HERE, AUTO, BEST)}
    stuck = cannot_return(reader, system, waypoint, [x for x in ships if x is not None]) if selling else []
    if stuck:
        raise stuck_selling(operation_id, waypoint, selling, stuck)
