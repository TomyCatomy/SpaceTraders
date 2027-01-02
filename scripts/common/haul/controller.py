"""The tick: settle finished legs, then give every free hauler its next one."""
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from scripts.common.haul.budget import HaulBudget
from scripts.common.haul.check import Checks
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.dispatch import Dispatch
from scripts.common.haul.fleet import give_back, haulers, take
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.look import Look
from scripts.common.haul.model import system_of
from scripts.common.haul.record import load, save
from scripts.common.haul.refit import fit
from scripts.common.haul.sale import Sale
from scripts.common.haul.settle import settle
from scripts.common.haul.wanted import Wanted

log = logging.getLogger("haul")


class HaulController:
    def __init__(self, hq: HaulHq, path: Path, settings: Callable[[], HaulConfig],
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.hq, self.path, self.settings, self.now = hq, path, settings, now
        self.state = load(path, now())
        self.look = Look(hq)
        self.wanted = Wanted(hq, self.look)
        self.checks = Checks(hq, self.state, self.look)
        self.budget = HaulBudget(hq)

    async def tick(self) -> bool:
        """One look. False: switched off and every ship given back."""
        cfg = self.settings()
        ships = await self.hq.ships()
        mine = haulers(ships, cfg)
        if mine:
            await self.look.refresh({system_of(s.location.waypoint) for s in mine}, self.now(), cfg)
        await self._finished(cfg)
        self._refit(cfg)
        if not cfg.enabled:
            for symbol in await give_back(self.hq, mine, self.state.taken, set(self.state.legs)):
                log.info("%s released", symbol)
            await self.budget.keep(cfg, len(self.state.legs), self.state)
            save(self.state, self.path, self.now())
            return bool(self.state.legs)
        free = []
        for ship in mine:
            if ship.symbol in self.state.legs:
                continue
            why = await take(self.hq, ship, self.state.taken)
            if why is None:
                free.append(ship)
            else:
                self.state.notes[ship.symbol] = why
        save(self.state, self.path, self.now())  # what was taken survives a stop in the middle of the tick
        ours = {s.symbol for s in mine} & (self.state.taken | set(self.state.legs))
        tagged = await self.budget.keep(cfg, len(ours), self.state)
        if mine:
            await self.wanted.reread([s.symbol for s in free], self.now())
            await self.checks.settle([s.symbol for s in free], self.now(), ships)
            await Dispatch(self.hq, self.state, self.look, cfg, self.now(), self.checks, tagged).run(free)
            await self.checks.publish()  # what is no longer waited for is forgotten
            await self.budget.note_waiting(self.state)
            await self.wanted.publish(self.state, mine, cfg, self.now())
        save(self.state, self.path, self.now())
        return True

    async def _finished(self, cfg: HaulConfig) -> None:
        for ship, leg in list(self.state.legs.items()):
            run = await self.hq.run_of(leg.actor_id)
            if run is not None and run.status == "RUNNING":
                continue
            failed = "its actor is gone" if run is None else None
            if run is not None and run.status != "DONE":
                failed = f"{run.status.lower()}: {run.last_error}"
            _, wrong = await settle(self.hq, self.state, ship, failed, self.now(), cfg)
            log.info("%s finished its %s order%s", ship, leg.side, f" ({failed})" if failed else "")
            if leg.side == "sell":
                await Sale(self.hq, self.state, self.look, cfg, self.now()).follow(ship, leg, wrong)
            save(self.state, self.path, self.now())  # an order just started is not lost by a stop

    def _refit(self, cfg: HaulConfig) -> None:
        """Fit the shortfall penalty on the finished trips, this tick's included."""
        found = fit(self.state.hauls, cfg)
        if (found is None) != (self.state.penalty is None):
            log.info("shortfall penalty %s", "off" if found is None else f"on: {found}")
        self.state.penalty = found

    def pause(self) -> float:
        """Seconds to the next tick: short while a sale waits on each transaction, or a ship on a price read."""
        cfg = self.settings()
        waiting = any(leg.stage for leg in self.state.legs.values())
        waiting = waiting or any(check.waiting for check in self.state.checks.values())
        return cfg.sale_tick_seconds if waiting else cfg.tick_seconds
