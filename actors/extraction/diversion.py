"""
Diversions: units of a good the extraction carries to a contract instead of selling them.

A contract plan (actors/contract_plan/) that decided to use this operation asks the dispatcher, which makes a
`claim_diversion` change on the extraction state (`Diversion`: the holder, the contract, the good, `units`, and
`until` when it lapses). The extraction does the rest itself, as with every transfer:
- a leg that is built while a diversion has units not yet reserved (`reserve`) puts a `DeliverContract` for the good
  before its sale: a transport (after loading) or, at a site sold here / best, an extractor (after extracting) flies
  to the contract's drop-off and delivers what it holds of the good, at most the units reserved for the leg; the rest
  is sold as usual. A reserved good is never jettisoned (`keep`);
- units delivered are learned from the finished leg's DeliverContract (`learn_delivery`), the leg's reservation is
  freed (`free`); `diverted_outstanding` is what the contract counts on (units less delivered, 0 once lapsed);
- a diversion lapses (`lapse`, every RUN step) when its window is over (and no leg holds a reservation), or when its
  holder ended; `release_diversion` (the plan, when its haul ends) removes it at once. Legs already on the way
  deliver what they hold and then sell as usual;
- an extractor that holds a diverted good itself (kept goods stay aboard its hold: `site.keep`, actors/extraction/
  holding.py) delivers it in its next cycle, whatever its site's sale mode (`reserve_held`): the extraction actor never
  hands cargo from one ship to another but through the transports it fills (store -> transport), so the extractor's
  own delivery is how the diversion collects what extractors hold;
- a supply plan's diversion (`Diversion.market`, actors/supply_market) sells the units at that market instead
  (`SellAtMarketState`, never across systems);
- a contract in another system (`Diversion.cross`, with the gates to jump to, `via`, and back, `back`: the plan's
  route, actors/contract_plan/xsys.py): the DeliverContract flies with TravelTo `allow_jump` to the drop-off, delivers
  and, still in the contract's system, returns to where it started (the site) before the leg goes on to sell;
Everything is on the state, so a diversion survives a restart.
"""
import asyncio
from datetime import datetime

from actors.cyclical import CyclicalState
from actors.deliver import DeliverContractState
from actors.extraction.diversion_model import Diversion
from actors.extraction.state import ExtractionState
from actors.market_drop import SellAtMarketState
from actors.sell import SellCargoState
from actors.sequence import SequenceState
from runtime.actor import StepContext
from runtime.state import BaseState


def reserve(s: ExtractionState, ship: str, now: datetime) -> Diversion | None:
    """The first diversion with units open for `ship`'s next leg, reserving up to its hold for it."""
    for d in s.diversions:
        n = min(d.open_units(now), s.capacity.get(ship, 0))
        if n > 0:
            d.reserved[ship] = n
            return d
    return None


def reserve_held(s: ExtractionState, ship: str, now: datetime) -> Diversion | None:
    """The first diversion with units open of a good the extractor `ship` holds (kept goods stay aboard between its
    cycles): reserving what it holds, up to the open units, for its next leg to deliver."""
    for d in s.diversions:
        n = min(d.open_units(now), s.carried.get(ship, {}).get(d.good, 0), s.capacity.get(ship, 0))
        if n > 0:
            d.reserved[ship] = n
            return d
    return None


def deliver_for(s: ExtractionState, ship: str, d: Diversion | None) -> list[DeliverContractState | SellAtMarketState]:
    """The DeliverContract a leg runs before its sale (none without a diversion); for a supply plan's diversion
    (`market`), a SellAtMarket there."""
    if d is None:
        return []
    if d.market is not None:
        return [SellAtMarketState(ship=ship, claim=d.contract_id, good=d.good, market=d.market,
                                  max_units=d.reserved[ship], burn=s.burn, time_value=s.time_value)]
    return [DeliverContractState(ship=ship, contract_id=d.contract_id, good=d.good, max_units=d.reserved[ship],
                                 burn=s.burn, time_value=s.time_value, allow_jump=d.cross, via=d.via,
                                 back=d.back)]


def kept_goods(s: ExtractionState, now: datetime) -> list[str]:
    """Goods a diversion still wants: their extraction jettisons none of it."""
    return sorted({d.good for d in s.diversions if d.outstanding(now) > 0})


async def attach_to_waiting(ctx: StepContext, s: ExtractionState) -> None:
    """A claim that arrives while a transport already waits for its load (its leg's task is not running yet) is put
    into that leg too (its task becomes deliver, then sell), so the contract need not wait for the next trip. A leg
    that has gone on to sell meanwhile keeps its task and the reservation is freed again."""
    now = ctx.clock.now()
    ships = [t for t in s.transports if t in s.legs and not any(t in d.reserved for d in s.diversions)]
    waiting = [(ship, d) for ship in ships if (d := reserve(s, ship, now)) is not None]
    applied = {ship: [] for ship, _ in waiting}
    await asyncio.gather(*(ctx.supervisor.update(s.legs[ship], _wrap(deliver_for(s, ship, d)[0], applied[ship]))
                           for ship, d in waiting))
    for ship, d in waiting:
        if not applied[ship]:
            d.reserved.pop(ship, None)


def _wrap(deliver: DeliverContractState | SellAtMarketState, applied: list[bool]):
    def change(leg: BaseState) -> None:
        waiting = (isinstance(leg, CyclicalState) and not leg.finished and not leg.in_task() and not leg.ran_task
                   and isinstance(leg.task, SellCargoState))
        if waiting:
            leg.task = SequenceState(ship=leg.ship, steps=[deliver, leg.task])
            applied.append(True)
    return change


def free(s: ExtractionState, ship: str) -> None:
    """A leg ended: its reservations are over."""
    for d in s.diversions:
        d.reserved.pop(ship, None)


def learn_delivery(s: ExtractionState, node: DeliverContractState | SellAtMarketState) -> None:
    key = node.claim if isinstance(node, SellAtMarketState) else node.contract_id
    for d in s.diversions:
        if d.contract_id == key and d.good == node.good:
            d.delivered += node.dropped


def lapse(s: ExtractionState, ctx: StepContext) -> None:
    """Drop diversions whose window is over (none reserved), or whose holder ended."""
    now = ctx.clock.now()

    def alive(d: Diversion) -> bool:
        holder = ctx.supervisor.get(d.holder) if ctx.supervisor is not None else None
        return (holder is not None and not holder.finished) and (now < d.until or bool(d.reserved))
    s.diversions = [d for d in s.diversions if alive(d)]
