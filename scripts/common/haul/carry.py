"""Leftover cargo: goods a trip could not sell are carried as lots of their own, so the trip's haul can end.

A haul's `actual` is what its orders paid and earned. Splitting moves the cost of the unsold units from the trip to a
lot (`State.carried`, `actual` = less that cost), and the sales of a carried good are the lot's: every ledger row is
in exactly one record. A lot is finished (a `leftover` haul) once none of its good is aboard; until then it is no
completed performance. While goods are aboard, `State.open` keeps what choosing their sale needs (cost, markets given
up); with only carried goods aboard it is a blank record that is never finished."""
from datetime import datetime

from scripts.common.api import LedgerEntry
from scripts.common.haul.record import Haul, State
from scripts.common.haul.trip import Actual, Deal


def blank(trip: Haul) -> bool:
    """Nothing was bought or earned for it: only what a sale of the goods aboard needs."""
    return trip.traded is not None and not (trip.actual or trip.traded.bought or trip.traded.sold)


def lots_of(state: State, ship: str) -> dict[str, Haul]:
    """good -> the lot of it that `ship` carries."""
    return {lot.goods[0]: lot for lot in state.carried.values() if lot.ship == ship}


def split(state: State, ship: str, cargo: dict[str, int], now: datetime) -> None:
    """End the trip with what it realised; what is aboard goes on as carried lots."""
    trip, held = state.open.get(ship), lots_of(state, ship)
    new = [good for good in sorted(cargo) if good not in held]
    if trip is None or not new:
        return
    lots = [_lot(trip, good, cargo[good], now) for good in new]
    state.carried |= {f"{ship} {lot.goods[0]}": lot for lot in lots}
    if trip.traded is not None and not trip.traded.sold:  # nothing sold: the trip is its lots
        _move_costs(trip, lots[0])
    elif trip.traded is not None or trip.actual:
        _end(state, trip, now)
    state.open[ship] = _context(trip, cargo, now)


def split_remainder(state: State, ship: str, cargo: dict[str, int], now: datetime) -> None:
    """After a market is given up: split once all aboard is the rest of goods partly sold, and another good of the
    trip is sold out (a good not yet sold anywhere may be for a further stop)."""
    trip, held = state.open.get(ship), lots_of(state, ship)
    if trip is None or trip.traded is None:
        return
    sold = set(trip.traded.sold)
    if sold - set(cargo) and set(cargo) - set(held) <= sold:
        split(state, ship, cargo, now)


def close_sold(state: State, ship: str, cargo: dict[str, int], now: datetime) -> None:
    """Finish the lots, and the trip, whose goods are no longer aboard."""
    for good, lot in lots_of(state, ship).items():
        if good not in cargo:
            del state.carried[f"{ship} {good}"]
            lot.finished_at = now
            state.finish(lot)
    if (trip := state.open.get(ship)) is None:
        return
    if not cargo:
        state.open.pop(ship)
        if not blank(trip):
            state.finish(trip)
    elif set(cargo) <= set(lots_of(state, ship)) and not blank(trip):
        _end(state, trip, now)
        state.open[ship] = _context(trip, cargo, now)


def lot_rows(state: State, ship: str, selling: list[str] | None, rows: list[LedgerEntry],
             requests: int) -> tuple[list[LedgerEntry], int]:
    """Give the lots their sales of an order's `rows`; returns the trip's rows and requests. A sale order (`selling`:
    its goods) of carried goods only, with no trip under way, is the lots' altogether: jumps and fuel too."""
    held, trip = lots_of(state, ship), state.open.get(ship)
    rest = [e for e in rows if not (e.kind == "SELL" and e.good in held)]
    for good, lot in held.items():
        _book(lot, [e for e in rows if e.kind == "SELL" and e.good == good])
    if selling and set(selling) <= set(held) and (trip is None or blank(trip)):
        lot = held[selling[0]]
        _book(lot, rest)
        lot.requests += requests
        return [], 0
    return rest, requests


def _book(lot: Haul, rows: list[LedgerEntry]) -> None:
    lot.actual += sum(e.amount for e in rows)
    lot.traded.add(rows)


def _lot(trip: Haul, good: str, units: int, now: datetime) -> Haul:
    """`units` of `good` taken out of `trip`, at what the trip paid for them."""
    paid = {good: trip.paid[good]} if good in trip.paid else {}
    bought = None if trip.traded is None else trip.traded.bought.get(good)
    moved, cost = 0, 0
    if bought is not None:
        moved = min(units, bought.units)
        cost = round(bought.money * moved / bought.units)
        bought.units, bought.money = bought.units - moved, bought.money - cost
        if not bought.units:
            del trip.traded.bought[good]
    elif trip.traded is None and trip.actual:  # a record older than the orders' own: what a unit cost is all there is
        moved, cost = units, paid.get(good, 0) * units
    trip.actual += cost
    traded = Actual(bought={good: Deal(units=moved, money=cost)} if moved else {})
    return Haul(ship=trip.ship, buy=trip.buy, sell="", goods=[good], expected=0, actual=-cost, requests=0,
                started_at=now, finished_at=now, paid=paid, traded=traded, leftover=True)


def _move_costs(trip: Haul, lot: Haul) -> None:
    lot.actual, lot.requests = lot.actual + trip.actual, lot.requests + trip.requests
    lot.traded.jumps += trip.traded.jumps
    lot.traded.jump_spend += trip.traded.jump_spend
    lot.traded.fuel_spend += trip.traded.fuel_spend


def _end(state: State, trip: Haul, now: datetime) -> None:
    if trip.traded is not None:
        trip.goods = sorted({*trip.traded.sold, *trip.traded.bought}) or trip.goods
    trip.finished_at = now
    state.finish(trip)


def _context(trip: Haul, cargo: dict[str, int], now: datetime) -> Haul:
    """What a sale of the carried goods needs: their cost and the markets given up; no planned market."""
    return Haul(ship=trip.ship, buy=None, sell="", goods=sorted(cargo), expected=0, actual=0, requests=0,
                started_at=now, finished_at=now, traded=Actual(), refused=trip.refused, tries=trip.tries,
                paid={good: trip.paid[good] for good in cargo if good in trip.paid})
