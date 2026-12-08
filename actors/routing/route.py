"""A planned route: its hops, and the fuel to keep for getting away."""
from typing import Iterable, Mapping

from pydantic import BaseModel

from actors.routing.formulas import distance, fuel_cost, poured


class Hop(BaseModel):
    """
    Fly to `waypoint` in flight mode `mode`, then, on arrival and in this order: if `refuel`, refuel from the market
    (to a full tank); buy `buy_fuel` units of FUEL into the cargo hold; move `cargo_refuel` units of FUEL from the
    hold into the tank (`FUEL_UNIT` ship fuel each, up to the tank's capacity). All three need the ship docked. A
    hop to where the ship is only does the arrival actions (its mode is irrelevant).
    """
    waypoint: str
    refuel: bool = False
    fuel: int = 0  # fuel the flight spends
    seconds: int = 0  # flight time
    mode: str = "CRUISE"
    buy_fuel: int = 0  # FUEL units to buy into cargo (only where fuel is sold)
    cargo_refuel: int = 0  # FUEL units to move from cargo into the tank (only where fuel is not sold)

    @property
    def docks(self) -> bool:
        """Whether the arrival actions need the ship docked."""
        return self.refuel or self.buy_fuel > 0 or self.cargo_refuel > 0


class Route(BaseModel):
    hops: list[Hop]

    @property
    def seconds(self) -> int:
        return sum(h.seconds for h in self.hops)

    @property
    def fuel(self) -> int:
        return sum(h.fuel for h in self.hops)

    @property
    def refuels(self) -> int:
        """Refuels from a market or from cargo."""
        return sum(h.refuel + (h.cargo_refuel > 0) for h in self.hops)

    @property
    def drifts(self) -> int:
        return sum(h.mode == "DRIFT" for h in self.hops)

    @property
    def fuel_bought(self) -> int:
        """FUEL units bought into cargo."""
        return sum(h.buy_fuel for h in self.hops)

    def arrival_fuel(self, fuel: int, fuel_capacity: int) -> int:
        """Fuel in the tank at the end, starting with `fuel` in a tank of `fuel_capacity`."""
        for hop in self.hops:
            fuel = fuel_capacity if hop.refuel else fuel - hop.fuel
            fuel = poured(fuel, hop.cargo_refuel, fuel_capacity)
        return fuel

    def cargo_fuel_left(self, cargo_fuel: int) -> int:
        """FUEL units in the hold at the end, starting with `cargo_fuel`."""
        return cargo_fuel + sum(h.buy_fuel - h.cargo_refuel for h in self.hops)


def escape_fuel(coords: Mapping[str, tuple[int, int]], dest: str, fuel_stations: Iterable[str],
                fuel_capacity: int) -> int:
    """
    The escape reserve at `dest`: the CRUISE fuel of the direct flight from `dest` to its nearest fuel station, so a
    ship that arrives with it can leave in CRUISE. 0 if `dest` sells fuel, if no fuel station is known (there is
    nothing to escape to), or for a ship without a tank. May exceed the tank: then no ship of that tank size can
    leave `dest` in CRUISE.
    """
    stations = [w for w in fuel_stations if w in coords]
    if fuel_capacity <= 0 or dest in stations or not stations:
        return 0
    return min(fuel_cost(distance(coords[dest], coords[w])) for w in stations)
