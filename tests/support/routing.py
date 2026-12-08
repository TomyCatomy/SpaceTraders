"""Shared helpers of the routing tests."""
from actors.routing import (
    plan_route,
)


def plan(coords, start="A", dest="D", fuel=100, capacity=100, speed=30, stations=()):
    return plan_route(coords, start, dest, fuel, capacity, speed, stations)


def path(route):
    return [(h.waypoint, h.refuel) for h in route.hops]
