"""Shared helpers of the routing tests."""
from actors.routing import CostModel, distance, fuel_cost, plan_route, travel_seconds


def plan(coords, start="A", dest="D", fuel=100, capacity=100, speed=30, stations=()):
    return plan_route(coords, start, dest, fuel, capacity, speed, stations)


def path(route):
    return [(h.waypoint, h.refuel) for h in route.hops]


def brute_force_modes(coords, start, dest, fuel, capacity, speed, stations, arrival, modes, max_hops=5,
                      pricing=CostModel()):
    """Smallest (drift seconds, seconds or credits per `pricing`, refuels, hops) with hops in `modes` and an arrival
    reserve, by trying every path of at most `max_hops` hops."""
    best = None
    nodes = sorted(coords)

    def walk(here, tank, cost, hops):
        nonlocal best
        if here == dest and tank >= arrival:
            best = cost if best is None or cost < best else best
            return
        if hops == max_hops:
            return
        choices = [(tank, 0)] + ([(capacity, 1)] if here in stations and tank < capacity else [])
        for there in nodes:
            if there == here:
                continue
            d = distance(coords[here], coords[there])
            for mode in modes:
                spend, secs = fuel_cost(d, mode), travel_seconds(d, speed, mode)
                for departing_with, refuel in choices:
                    if spend <= departing_with:
                        walk(there, departing_with - spend, (cost[0] + (secs if mode == "DRIFT" else 0),
                                                             cost[1] + pricing.value(secs, spend), cost[2] + refuel,
                                                             cost[3] + 1), hops + 1)

    walk(start, fuel, (0, 0, 0, 0), 0)
    return best
