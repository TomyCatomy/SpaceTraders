"""The dispatcher state changes of a handover: recording it, and settling it."""
from actors.dispatcher.policy import DispatcherState, Handover
from runtime.state import Handed


def _record(d: DispatcherState, record: Handover) -> None:
    d.handovers[record.ship] = record
    d.ships.setdefault(record.ship, record.info)
    if record.ship not in d.held:
        d.held.append(record.ship)


def _settled(d: DispatcherState, ship: str, handed: Handed) -> None:
    d.handovers.pop(ship, None)
    if handed.to != "held":
        d.held = [s for s in d.held if s != ship]
