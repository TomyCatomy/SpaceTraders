"""
A big leg on old prices is checked before the ship commits: HQ is asked for a fresh read of its buy and sale markets
(`PUT /scouting/wanted/haul-check`: at once where a ship of ours is, else by a probe of that system) and the ship waits,
then plans again with whatever it got, so a leg that no longer pays gives way to another. A market is only asked for
where a ship is at it or a probe can fly there within the wait (`readable.py`); one that cannot be read keeps its old
price, and that is logged. The wait is at most `check_wait` from the first ask, and `UNANSWERED` where nobody is going
to read (no probe sent, and no ship there to have read it at once). Apart from `timed_reads` (wanted.py).
"""
import logging
from datetime import datetime, timedelta

from scripts.common.api import HqUnavailable
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.hq import HaulHq, Vessel
from scripts.common.haul.look import Look
from scripts.common.haul.model import Leg, system_of
from scripts.common.haul.readable import readable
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
        self.fleet: list[Vessel] = []

    async def settle(self, free: list[str], now: datetime, fleet: list[Vessel]) -> None:
        """Take in the reads that came, and give up on those that will not; `free`: the ships about to choose,
        `fleet`: every ship, to tell which markets can be read."""
        self.fleet = fleet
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
            gone = {m for m in check.waiting - done if _hopeless(found.get(m), check, now)}
            if gone:
                log.info("no read of %s came: choosing on the price known", ", ".join(sorted(gone)))
            check.waiting -= done | gone

    async def hold(self, ship: str, leg: Leg, cfg: HaulConfig, now: datetime) -> bool:
        """Whether `ship` must wait for a read before flying `leg`, the best it has; asks for it."""
        check = self.state.checks.get(ship)
        if check and now >= check.until:
            return False
        if check and check.waiting:
            return True
        stale = _stale(leg, self.look, cfg, now)
        stale = {m: age for m, age in stale.items() if check is None or m not in check.asked}
        left = (check.until - now).total_seconds() if check else cfg.check_wait
        ask = {m for m in stale if readable(m, self.fleet, self.look.universe, left)}
        if unread := sorted(set(stale) - ask):
            log.info("%s: no ship can read %s in time: a leg of %s rests on a price %s old", ship, ", ".join(unread),
                     f"{leg.profit:,}", ", ".join(f"{stale[m] / 60:.0f} min" for m in unread))
        if not ask:
            return False
        stale = ask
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


def _stale(leg: Leg, look: Look, cfg: HaulConfig, now: datetime) -> dict[str, float]:
    """The buy and sale markets of a big purchase leg whose price is old -> how old (seconds, the oldest good's)."""
    if not cfg.check_reads or leg.buy is None or leg.profit <= cfg.check_profit:
        return {}
    found: dict[str, float] = {}
    for f in leg.flows:
        age = now.timestamp() - look.universe.quotes[f.market][f.good].at
        if age > cfg.check_age:
            found[f.market] = max(age, found.get(f.market, 0.0))
    return found


def _hopeless(read, check: Check, now: datetime) -> bool:
    if now >= check.until:
        return True
    return now - check.asked_at >= UNANSWERED and (read is None or read.probe is None)
