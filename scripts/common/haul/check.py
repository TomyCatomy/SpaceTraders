"""
A big leg on an old buy price is checked before the ship commits: HQ is asked for a fresh read of the market
(`PUT /scouting/wanted/haul-check`: at once where a ship of ours is, else by a probe of that system) and the ship waits,
then plans again with whatever it got. The wait is at most `check_wait` from the first ask, and `UNANSWERED` where
nobody is going to read (no probe sent, and no ship there to have read it at once). Apart from `timed_reads`
(wanted.py).
"""
import logging
from datetime import datetime, timedelta

from scripts.common.api import HqUnavailable
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.look import Look
from scripts.common.haul.model import Leg, system_of
from scripts.common.haul.record import Check, State

log = logging.getLogger("haul")
OWNER = "haul-check"
UNANSWERED = timedelta(seconds=30)
STALE = timedelta(minutes=5)  # past its deadline a check no leg ended is forgotten: it may ask anew
AHEAD = timedelta(seconds=60)  # HQ reads this long before the moment asked for (`HQ_TIMED_READ_LEAD`): at once


class Checks:
    def __init__(self, hq: HaulHq, state: State, look: Look):
        self.hq, self.state, self.look = hq, state, look
        self._asked = bool(state.checks)

    async def settle(self, free: list[str], now: datetime) -> None:
        """Take in the reads that came, and give up on those that will not; `free`: the ships about to choose."""
        self.state.checks = {s: c for s, c in self.state.checks.items() if s in free and now < c.until + STALE}
        if not any(c.waiting for c in self.state.checks.values()):
            return
        try:
            found = await self.hq.wanted_status()
        except HqUnavailable as error:
            log.warning("price check: %s", error)
            found = {}
        for check in self.state.checks.values():
            done = {m for m in check.waiting if (r := found.get(m)) and r.fresh}
            for system in sorted({system_of(m) for m in done}):
                await self.look.read(system, now.timestamp())
            check.waiting -= done | {m for m in check.waiting if _hopeless(found.get(m), check, now)}

    async def hold(self, ship: str, leg: Leg, cfg: HaulConfig, now: datetime) -> bool:
        """Whether `ship` must wait for a read before flying `leg`, the best it has; asks for it."""
        check = self.state.checks.get(ship)
        if check and now >= check.until:
            return False
        if check and check.waiting:
            return True
        stale = _stale(leg, self.look, cfg, now) - (check.asked if check else set())
        if not stale:
            return False
        check = check or Check(asked_at=now, until=now + timedelta(seconds=cfg.check_wait))
        check.asked_at, check.asked, check.waiting = now, check.asked | stale, stale
        self.state.checks[ship] = check
        if await self.publish():
            log.info("%s waits for a price at %s before a leg of %s", ship, ", ".join(sorted(stale)),
                     f"{leg.profit:,}")
            return True
        del self.state.checks[ship]  # nothing will be read: no reason to wait
        return False

    def done(self, ship: str) -> None:
        self.state.checks.pop(ship, None)

    async def publish(self) -> bool:
        """Ask for every market waited for (the whole set; none: forget them). False: HQ takes no such asks."""
        wants = {m: c for c in self.state.checks.values() for m in c.waiting}
        if not wants and not self._asked:
            return True
        body = [{"market": m, "by": (c.asked_at + AHEAD).isoformat(), "required": True,
                 "expires": (c.until + AHEAD).isoformat()} for m, c in sorted(wants.items())]
        try:
            taken = await self.hq.want_reads(OWNER, body)
        except HqUnavailable as error:
            log.warning("price check: %s", error)
            return False
        self._asked = taken and bool(wants)
        return taken


def _stale(leg: Leg, look: Look, cfg: HaulConfig, now: datetime) -> set[str]:
    """The buy markets of a big leg whose price is old."""
    if not cfg.check_reads or leg.buy is None or leg.profit <= cfg.check_profit:
        return set()
    bought = [(f.market, look.universe.quotes[f.market][f.good]) for f in leg.flows if f.side == "B"]
    return {market for market, q in bought if now.timestamp() - q.at > cfg.check_age}


def _hopeless(read, check: Check, now: datetime) -> bool:
    if now >= check.until:
        return True
    return now - check.asked_at >= UNANSWERED and (read is None or read.probe is None)
