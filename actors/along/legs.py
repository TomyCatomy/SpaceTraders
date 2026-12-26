"""The stops ahead and the hold's room on each leg between them."""
from actors.routing import Hop
from actors.travel.lots import Lot


def route(here: str, ahead: list[Hop], fuel: int, capacity: int, others: int) -> tuple[list[str], list[int]]:
    """(stops, room): the waypoints from `here` on (no immediate repeats) and the free units on each leg between them.
    A leg's room allows for the FUEL aboard after leaving its start and for what is bought on arriving at its end."""
    stops, peaks = [here], []
    for hop in ahead:
        peak = fuel + hop.buy_fuel
        fuel = peak - hop.cargo_refuel
        if hop.waypoint != stops[-1]:
            stops.append(hop.waypoint)
            peaks.append(peak)
        elif peaks:
            peaks[-1] = max(peaks[-1], peak)
    return stops, [max(0, capacity - others - peak) for peak in peaks]


def riding(room: list[int], stops: list[str], lots: list[Lot]) -> list[int]:
    """`room` less the lots already aboard, each up to the stop it is sold at (the end if that is not ahead)."""
    left = list(room)
    for lot in lots:
        end = stops.index(lot.sell_at, 1) if lot.sell_at in stops[1:] else len(left)
        if lot.sell_at == stops[0]:
            end = 0
        for i in range(end):
            left[i] -= lot.units
    return left
