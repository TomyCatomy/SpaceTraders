"""Timed market reads (actors/timed_reads/): a client's markets to be read by a time."""
from datetime import datetime, timedelta

from fastapi import APIRouter
from pydantic import AwareDatetime, BaseModel, Field

from actors.timed_reads import Want
from hq.deps import Services
from hq.errors import HQError
from hq.timed_reads import TimedReads

router = APIRouter()
GRACE = timedelta(minutes=5)  # how long past its moment a want lasts, unless said


class WantedRead(BaseModel):
    market: str
    by: AwareDatetime
    required: bool = False  # the market is left out of the decision without it: go even if too late
    expires: AwareDatetime | None = None


class WantedReads(BaseModel):
    reads: list[WantedRead] = Field(max_length=200)


class WantedStatus(WantedRead):
    fresh: bool  # read close enough before `by`
    prices_at: datetime | None = None
    probe: str | None = None  # the probe sent there


class WantedView(BaseModel):
    sent: int  # timed reads made since HQ started
    failed: int
    per_minute: int
    reads: list[WantedStatus]


def _timed(hq: Services) -> TimedReads:
    if hq.timed is None:
        raise HQError(404, "timed reads are not running", "no_timed_reads")
    return hq.timed


def _status(timed: TimedReads, want: Want) -> WantedStatus:
    view = timed.cache.reader.market(want.market)
    probe = next((ship for ship, w in timed.board.errands.items() if w.market == want.market), None)
    return WantedStatus(market=want.market, by=want.by, required=want.required, expires=want.expires,
                        fresh=timed.fresh(want), prices_at=view and view.prices_at, probe=probe)


@router.get("/scouting/wanted", response_model=WantedView, tags=["cache"])
async def wanted(hq: Services) -> WantedView:
    """What is wanted, one per market, soonest first."""
    timed = _timed(hq)
    return WantedView(sent=timed.sent, failed=timed.failed, per_minute=timed.settings.per_minute,
                      reads=[_status(timed, w) for w in timed.board.wants(timed.clock.now())])


@router.put("/scouting/wanted/{owner}", response_model=WantedView, tags=["cache"])
async def want(hq: Services, owner: str, body: WantedReads) -> WantedView:
    """Replace `owner`'s wanted reads (an empty list forgets them). HQ reads each market shortly before `by` where
    one of our ships is, and sends a probe of that system where none is."""
    _timed(hq).want(owner, [Want(r.market, r.by, r.expires or r.by + GRACE, r.required) for r in body.reads])
    return await wanted(hq)
