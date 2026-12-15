"""StartupController: each tick observes the game, sets the policy, takes the phase's decisions and saves Progress."""
import logging
from datetime import datetime
from pathlib import Path

from runtime.control import CancelActor, CommandResult, ErrorKind, RemoveShips, SetPolicy
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation, observe
from scripts.startup.progress import Decision, Phase, Progress, save_progress
from scripts.startup.runtime import StartupRuntime
from scripts.startup.summary import write_summary
from scripts.startup.waker import Waker
from support.old_startup.phases import decide
from support.old_startup.policy import desired_policy, same_policy

log = logging.getLogger("startup")


class StartupController:
    """
    The front end of the runtime, as HQ is: it only reads (cache, dispatcher, supervisor) and sends the dispatcher
    commands (SetPolicy, StartActor, AssignJob, CancelActor). Every action is logged as a `Decision` with its reason
    and outcome; waiting reasons only when they change. `report` (a JSON file, plus a markdown summary next to it)
    is rewritten after every tick, so a restart continues from it.
    """

    def __init__(self, rt: StartupRuntime, progress: Progress, cfg: StartupConfig, report: Path | None = None):
        self.rt, self.progress, self.cfg, self.report = rt, progress, cfg, report
        self._orders: set[str] = set()  # BuyShips actors running at the last tick

    async def run(self, idle_seconds: float | None = None) -> Progress:
        """Tick until DONE; between ticks wait for the Waker."""
        now = self.rt.clock.now()
        self.progress.started_at = self.progress.started_at or now
        self.progress.runs += 1
        self.progress.command_mode_at = self.progress.command_mode_at or now
        self.progress.reach(self.progress.phase, now)
        with Waker(self.rt, self.cfg.tick_seconds, idle_seconds or self.cfg.tick_seconds) as waker:
            while not await self.tick():
                await waker.wait()
        return self.progress

    async def tick(self) -> bool:
        """One look and the decisions it leads to. True once DONE."""
        obs = observe(self.rt, self.cfg, self.progress.phase)
        self._rescan_after_orders(obs)
        self._sample(obs)
        self._note_contract_rate(obs)
        for action in decide(self.progress.phase, obs, self.progress, self.cfg):
            await self.apply(action, obs.now)
        await self._policy(obs)  # after the decisions: a change of phase or of the command ship's mode counts now
        self.progress.fleet = obs.classes()
        if self.progress.phase is Phase.DONE and self.progress.finished_at is None:
            self.progress.finished_at = obs.now
            self._sample(obs, force=True)
        self._save()
        return self.progress.phase is Phase.DONE

    async def apply(self, action: Action, now: datetime) -> None:
        if action.waiting:
            if self.progress.waits.get(action.key) != action.text and not action.quiet:
                self.progress.waits[action.key] = action.text
                self._log(now, action.key, f"wait: {action.text}")
            return
        result = None
        if action.command is not None:
            self.progress.attempts[action.key] = now
            result = await self.rt.dispatcher.execute(action.command)
        ok = None if result is None else (result.ok or _ended_meanwhile(action, result))
        self.progress.waits.pop(action.key, None)
        if ok is False or not action.quiet:
            self._log(now, action.key, action.text, ok, None if result is None else result.error)
        if ok is False:
            return
        if action.milestone:
            self.progress.reach(action.milestone, now)
        if action.mode is not None:
            self.progress.command_mode, self.progress.command_mode_at = action.mode, now
        if isinstance(action.command, RemoveShips):
            self.rt.dispatcher.rescan()  # a ship that left a pool is idle: have the dispatcher see it now
        if action.advance is not None and action.advance is not self.progress.phase:
            self.progress.phase = action.advance
            self.progress.reach(action.advance, now)
            self.progress.waits.clear()  # the last phase's reasons to wait are over

    async def _policy(self, obs: Observation) -> None:
        policy = desired_policy(self.progress.phase, obs, self.progress, self.cfg)
        if not same_policy(policy, obs.policy):
            text = f"policy: {[(r.job, r.roles or r.frames or r.ships) for r in policy.rules]}"
            await self.apply(Action("policy", text, SetPolicy(policy=policy.model_dump(mode="json"))), obs.now)

    def _note_contract_rate(self, obs: Observation) -> None:
        """Keep the latest measured contract rate: it is the one trading is compared with once the window forgets it."""
        income = obs.income
        if income.contract_rate is not None:
            self.progress.contract_rate, self.progress.contract_rate_at = income.contract_rate, income.contract_at

    def _rescan_after_orders(self, obs: Observation) -> None:
        """An order that ended changed the fleet: have the dispatcher list it now (its own nudge may be missed while
        it is busy), so the next purchase decision counts the new ships."""
        orders = {s.actor_id for s in obs.of_kind("buy_ships")}
        if self._orders - orders:
            self.rt.dispatcher.rescan()
        self._orders = orders

    def _sample(self, obs: Observation, force: bool = False) -> None:
        samples = self.progress.credits
        if obs.credits is None or (samples and samples[-1][0] == obs.now):
            return
        if force or not samples or (obs.now - samples[-1][0]).total_seconds() >= self.cfg.sample_every:
            samples.append((obs.now, obs.credits))

    def _log(self, now: datetime, key: str, text: str, ok: bool | None = None, error: str | None = None) -> None:
        self.progress.decisions.append(Decision(at=now, phase=self.progress.phase, key=key, text=text, ok=ok,
                                                error=error))
        log.info("[%s] %s%s", self.progress.phase, text, "" if ok is not False else f" -> FAILED: {error}")

    def _save(self) -> None:
        if self.report is not None:
            save_progress(self.progress, self.report)
            write_summary(self.progress, self.report.with_suffix(".md"))


def _ended_meanwhile(action: Action, result: CommandResult) -> bool:
    """A cancel of an actor that finished between the look and the command did what it was for."""
    return isinstance(action.command, CancelActor) and result.error_kind is ErrorKind.CONFLICT
