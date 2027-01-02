"""StartupController: each tick observes the game, sets the policy, takes the phase's decisions and saves Progress."""
import logging
from datetime import datetime
from pathlib import Path

from scripts.common.api import ErrorKind, HqUnavailable, RemoveMembers, Result, StopOperation
from scripts.common.controller import ScriptController
from scripts.common.runtime import HqRuntime
from scripts.common.stop_threshold import threshold_actions
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.datalog import data_rows, keep_rows
from scripts.startup.experiment import feed_test
from scripts.startup.feeders import note_feeders, note_loan
from scripts.startup.finish import HomeGate, left_running
from scripts.startup.freeze_note import note_freeze
from scripts.startup.look import observe
from scripts.startup.observe import Observation
from scripts.startup.phases import GATE_COMPLETE, decide
from scripts.startup.policy import desired_policy
from scripts.startup.progress import Phase, Progress
from scripts.startup.rules import rule_actions
from scripts.startup.samples import sample_credits
from scripts.startup.shadow import shadow
from scripts.startup.ship_fund import keep_ship_fund
from scripts.startup.summary import summary


class StartupController(ScriptController):
    """A front end of HQ over its HTTP API only: it sends rules, StartOperation, AddMembers / RemoveMembers,
    StopOperation and StartActor (reads, ship purchases, the borrowing gate). The loop, the decision log and the report
    are the shared `ScriptController`'s.
    """

    log = logging.getLogger("startup")

    def __init__(self, rt: HqRuntime, progress: Progress, cfg: StartupConfig, report: Path | None = None):
        super().__init__(rt, progress, cfg.tick_seconds, report)
        self.cfg = cfg
        self._orders: set[str] = set()  # BuyShips actors running at the last tick
        self._gate = HomeGate(rt.hq)

    def starting(self, now: datetime) -> None:
        super().starting(now)
        self.progress.command_mode_at = self.progress.command_mode_at or now

    def summary(self) -> str:
        return summary(self.progress)

    async def tick(self) -> bool:
        """One look and the decisions it leads to (none when HQ did not answer). True once DONE: at once, with no
        further command, when the home gate is complete."""
        if await self.urgent():
            await self._finish(self.rt.clock.now())
            return True
        if (obs := await observe(self.rt, self.cfg, self.progress.phase, self.progress.feeders)) is None:
            return False
        note_feeders(obs, self.progress)  # also sets obs.pool_size
        await self._rescan_after_orders(obs)
        sample_credits(self.progress, obs, self.cfg)
        self._note_contract_rate(obs)
        self._note_freeze(obs)
        keep_rows(self.progress, data_rows(obs, self.progress, self.cfg))
        lines = await shadow(obs, self.progress, self.cfg, lambda: obs.history, self.rt.hq)
        for key, text in lines + await feed_test(obs, self.progress, self.rt.hq, self.cfg):  # before decide
            self.note(obs.now, key, text)
        await self._act(obs)
        await self._policy(obs)  # after the decisions: a change of phase or of the command ship's mode counts now
        self.progress.fleet = obs.classes()
        if self.progress.phase is Phase.DONE and self.progress.finished_at is None:
            self.progress.finished_at = obs.now
            sample_credits(self.progress, obs, self.cfg, force=True)
        self.save()
        return self.progress.phase is Phase.DONE

    async def urgent(self) -> bool:
        """The home gate is complete: the run ends now, without waiting for the next tick."""
        try:
            return await self._gate.complete()
        except HqUnavailable as error:
            self.log.warning("the gate was not checked: %s", error)
            return False

    async def _finish(self, now: datetime) -> None:
        try:
            left = await left_running(self.rt.hq)
        except HqUnavailable:
            left = "unknown"
        text = f"the gate {self._gate.symbol} is complete: the run ends (HQ's actors left: {left})"
        await self.apply(Action("done", text, advance=Phase.DONE, milestone=GATE_COMPLETE), now)
        self.progress.finished_at = self.progress.finished_at or now
        self.save()

    async def _act(self, obs: Observation) -> None:
        """Decide, save for the ship wanted, then apply."""
        actions = decide(self.progress.phase, obs, self.progress, self.cfg)
        await keep_ship_fund(self.rt.hq, obs, self.progress, actions)
        for action in actions:
            await self.apply(action, obs.now)

    def accepted(self, action: Action, result: Result) -> bool:
        return result.ok or _ended_meanwhile(action, result)

    async def applied(self, action: Action, now: datetime) -> None:
        note_loan(self.progress, action)
        if action.plan is not None:
            self.progress.plan = action.plan
        if action.mode is not None:
            self.progress.command_mode, self.progress.command_mode_at = action.mode, now
        if isinstance(action.command, RemoveMembers):
            await self.rt.hq.rescan()  # a ship that left a pool is idle: have the dispatcher see it now
        await super().applied(action, now)

    async def _policy(self, obs: Observation) -> None:
        """The commands that change the stored rules into the phase's."""
        rules = rule_actions(desired_policy(self.progress.phase, obs, self.progress, self.cfg), obs.policy)
        for action in rules + await self._threshold(obs.now):
            await self.apply(action, obs.now)

    async def _threshold(self, now: datetime) -> list[Action]:
        if not self.cfg.route_trade:
            return []
        return await threshold_actions(self.rt.hq, self.progress, now, self.cfg, Action, start=1)

    def _note_contract_rate(self, obs: Observation) -> None:
        """Keep the latest measured contract rate: trading is compared with it once the window forgets it."""
        income = obs.income
        if income.contract_rate is not None:
            self.progress.contract_rate, self.progress.contract_rate_at = income.contract_rate, income.contract_at

    def _note_freeze(self, obs: Observation) -> None:
        """Observe only: a Decision when the world enters or leaves the frozen state."""
        text = note_freeze(self.progress, obs.freeze, obs.now)
        if text is not None:
            self.note(obs.now, "frozen", text)

    async def _rescan_after_orders(self, obs: Observation) -> None:
        """An ended order changed the fleet: have the dispatcher list it now (its own nudge may be missed)."""
        orders = {s.actor_id for s in obs.of_kind("buy_ships")}
        if self._orders - orders:
            await self.rt.hq.rescan()
        self._orders = orders


def _ended_meanwhile(action: Action, result: Result) -> bool:
    """Stopping an operation that finished meanwhile did what it was for."""
    return isinstance(action.command, StopOperation) and result.error_kind == ErrorKind.CONFLICT
