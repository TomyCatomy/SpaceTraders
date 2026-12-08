"""
MultiStepSupplier: a supply line of several steps of ships. The first step's ships each acquire the good (mining,
buying, ...) and bring it to a meeting point; the supplier moves it there into the next step's ships, which carry it
on; the last step's ships hand it to the drop-off.

`MultiStepSupplierState` (kind `multi_step_supply`, a `SupplierState`, actors/supply.py):
- `steps`: a list of steps, each a list of `CyclicalState` templates (actors/cyclical.py), one per ship. Every actor
  of the line is a cyclical actor. A first-step template's `task` holds its acquisition (an `AcquireState`:
  `MineGoodState`, `BuyGoodState`, ..., alone or in a `SequenceState`); `init`, `reset` and `terminate` are free.
- `meet`: where step i hands over to step i + 1 (one waypoint per gap). Missing ones default to where the step's
  first leg acquires: a mining line meets at the asteroid.

The supplier fills in each template (a leg): its task becomes a `SequenceState` of the template's task and the leg's
end: an `OfferState` (stand by at the meeting point until the supplier has taken the cargo) for all but the last
step, the drop-off (Y) for the last step. A later step's start condition is a `ReceiveState` (stand by at the
meeting point until the supplier has filled the hold, or until every giver has finished); a first step's is the
template's own (None: start at once). It splits its cap `units` over the first step's acquisitions (by their ships'
holds) and spawns one cyclical actor per ship (`Spawn(wait="any")`), with its own `prepare` flag (INIT on a
supplier's first batch).

**The hand-over is the supplier's**, never between the legs: a standing-by leg nudges the supplier once it is at the
meeting point in orbit (`ready`); the supplier, which waits for its children and for nudges, pairs a ready giver
holding the good with the ready receiver with the most room and transfers (one transfer per step), then writes both
holds into the legs' states (`Supervisor.update`) so that each sees whether it is done. The API wants both ships at
the same waypoint, both in orbit (4271) and room in the receiver (4217); a transfer refused for that makes both legs
read their ships again.

A batch with `prepare` TERMINATE (the consumer needs no more) spawns every template as is, so each ship runs only its
`terminate` part.

**Cycles**: a cyclical actor runs one cycle and ends; the supplier restarts a later step's leg (`prepare` RESET) when
it has finished its task while the step before still runs, so a hauler comes back for more. Once every leg of a step
has finished, the next step's waiting receivers are released (they go with what they hold, or end without their task
holding nothing); once every leg of a step has finished for good, the previous step's offers are released (what is
left stays aboard: `left`). It reports `pipeline`: its cap less what was dropped off or left until the first step
has finished, then what the first step had aboard after acquiring less what was dropped off or left. A
`cut_supply` lowers the cap of the first step's acquisitions not done yet (never below what they have). DONE when
every leg has finished; FAILED (SupplyError) if a leg failed and nothing was dropped off.

Crash safety: legs decide from their hold as last read or as the supplier wrote it from a transfer response, never
from counts; a reloaded leg (and one whose transfer failed) reads its ship again. A transfer lost to a crash or a
failure makes the supplier tell both legs to read their ships again. Releases are `Supervisor.update` changes on the
legs' saved states, sent again after a restart (idempotent). Nudges are in memory only: a reloaded leg reads its
ship and nudges again, and a reloaded supplier looks at once.
"""
from actors.multi_step.actor import MultiStepSupplier
from actors.multi_step.stand import Offer, Receive, StandByActor
from actors.multi_step.stand_state import OfferState, ReceiveState, StandByState, StandPhase
from actors.multi_step.state import MultiStepSupplierState
from actors.multi_step.templates import _release as release_stand_by
from actors.multi_step.templates import _reread as reread_stand_by

__all__ = [
    "MultiStepSupplier", "MultiStepSupplierState", "Offer", "OfferState", "Receive", "ReceiveState", "StandByActor",
    "StandByState", "StandPhase", "release_stand_by", "reread_stand_by",
]
