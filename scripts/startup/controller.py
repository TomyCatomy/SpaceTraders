"""StartupController: each tick observes the game, sets the policy, takes the phase's decisions and saves Progress."""
import logging
from datetime import datetime
from pathlib import Path

from scripts.startup.actions import Action
from scripts.startup.api import ErrorKind, RemoveMembers, Result, StopOperation
from scripts.startup.config import StartupConfig
from scripts.startup.datalog import data_rows, keep_rows
from scripts.startup.experiment import feed_test
from scripts.startup.feeders import note_feeders, note_loan
from scripts.startup.freeze_note import note_freeze
from scripts.startup.look import observe
from scripts.startup.observe import Observation
from scripts.startup.phases import decide
from scripts.startup.policy import desired_policy
from scripts.startup.progress import Decision, Phase, Progress, save_progress
from scripts.startup.rules import rule_actions
from scripts.startup.runtime import StartupRuntime
from scripts.startup.samples import sample_credits
from scripts.startup.shadow import shadow
from scripts.startup.ship_fund import keep_ship_fund
from scripts.startup.stop_threshold import threshold_actions
from scripts.startup.summary import write_summary
from scripts.startup.waker import NextEvent, Waker, next_event_within

log = logging.getLogger("startup")


class StartupController:
    """A front end of HQ over its HTTP API only: it sends rules, StartOperation, AddMembers / RemoveMembers,
    StopOperation and StartActor (reads, ship purchases, the borrowing gate). Every action is logged as a `Decision`
    (waiting reasons only when they change). `report` (JSON, plus markdown) is rewritten each tick and resumes a run.
    """

    def __init__(self, rt: StartupRuntime, progress: Progress, cfg: StartupConfig, report: Path | None = None):
        self.rt, self.progress, self.cfg, self.report = rt, progress, cfg, report
        self._orders: set[str] = set()  # BuyShips actors running at the last tick

    async def run(self, next_event: NextEvent = next_event_within) -> Progress:
        """Tick until DONE; between ticks wait for the Waker."""
        now = self.rt.clock.now()
        self.progress.started_at = self.progress.started_at or now
        self.progress.runs += 1
        self.progress.command_mode_at = self.progress.command_mode_at or now
        self.progress.reach(self.progress.phase, now)
        self._save()  # this run counts even if killed before its first look ends
        async with Waker(self.rt, self.cfg.tick_seconds, next_event) as waker:
            while not await self.tick():
                await waker.wait()
        return self.progress

    async def tick(self) -> bool:
        """One look and the decisions it leads to (none when HQ did not answer). True once DONE."""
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
            self._log(obs.now, key, text)
        await self._act(obs)
        await self._policy(obs)  # after the decisions: a change of phase or of the command ship's mode counts now
        self.progress.fleet = obs.classes()
        if self.progress.phase is Phase.DONE and self.progress.finished_at is None:
            self.progress.finished_at = obs.now
            sample_credits(self.progress, obs, self.cfg, force=True)
        self._save()
        return self.progress.phase is Phase.DONE

    async def _act(self, obs: Observation) -> None:
        """Decide, save for the ship wanted, then apply."""
        actions = decide(self.progress.phase, obs, self.progress, self.cfg)
        await keep_ship_fund(self.rt.hq, obs, self.progress, actions)
        for action in actions:
            await self.apply(action, obs.now)

    async def apply(self, action: Action, now: datetime) -> None:
        if action.waiting:
            if self.progress.waits.get(action.key) != action.text and not action.quiet:
                self.progress.waits[action.key] = action.text
                self._log(now, action.key, f"wait: {action.text}")
            return
        result = None
        if action.command is not None:
            self.progress.attempts[action.key] = now
            result = await self.rt.hq.execute(action.command)
        ok = None if result is None else (result.ok or _ended_meanwhile(action, result))
        self.progress.waits.pop(action.key, None)
        if ok is False or not action.quiet:
            self._log(now, action.key, action.text, ok, None if result is None else result.error)
        if ok is False:
            return
        note_loan(self.progress, action)
        if action.milestone:
            self.progress.reach(action.milestone, now)
        if action.plan is not None:
            self.progress.plan = action.plan
        if action.mode is not None:
            self.progress.command_mode, self.progress.command_mode_at = action.mode, now
        if isinstance(action.command, RemoveMembers):
            await self.rt.hq.rescan()  # a ship that left a pool is idle: have the dispatcher see it now
        if action.advance is not None and action.advance is not self.progress.phase:
            self.progress.phase = action.advance
            self.progress.reach(action.advance, now)
            self.progress.waits.clear()  # the last phase's reasons to wait are over

    async def _policy(self, obs: Observation) -> None:
        """The commands that change the stored rules into the phase's."""
        rules = rule_actions(desired_policy(self.progress.phase, obs, self.progress, self.cfg), obs.policy)
        for action in rules + await threshold_actions(self.rt.hq, self.progress, obs.now, self.cfg):
            await self.apply(action, obs.now)

    def _note_contract_rate(self, obs: Observation) -> None:
        """Keep the latest measured contract rate: trading is compared with it once the window forgets it."""
        income = obs.income
        if income.contract_rate is not None:
            self.progress.contract_rate, self.progress.contract_rate_at = income.contract_rate, income.contract_at

    def _note_freeze(self, obs: Observation) -> None:
        """Observe only: a Decision when the world enters or leaves the frozen state."""
        text = note_freeze(self.progress, obs.freeze, obs.now)
        if text is not None:
            self._log(obs.now, "frozen", text)

    async def _rescan_after_orders(self, obs: Observation) -> None:
        """An ended order changed the fleet: have the dispatcher list it now (its own nudge may be missed)."""
        orders = {s.actor_id for s in obs.of_kind("buy_ships")}
        if self._orders - orders:
            await self.rt.hq.rescan()
        self._orders = orders

    def _log(self, now: datetime, key: str, text: str, ok: bool | None = None, error: str | None = None) -> None:
        self.progress.decisions.append(Decision(at=now, phase=self.progress.phase, key=key, text=text, ok=ok,
                                                error=error))
        log.info("[%s] %s%s", self.progress.phase, text, "" if ok is not False else f" -> FAILED: {error}")

    def _save(self) -> None:
        if self.report is not None:
            save_progress(self.progress, self.report)
            write_summary(self.progress, self.report.with_suffix(".md"))


def _ended_meanwhile(action: Action, result: Result) -> bool:
    """Stopping an operation that finished meanwhile did what it was for."""
    return isinstance(action.command, StopOperation) and result.error_kind == ErrorKind.CONFLICT
