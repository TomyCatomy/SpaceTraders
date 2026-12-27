"""`ExpandController`: each tick looks, records what was found, and takes the decisions."""
import logging
from datetime import datetime
from pathlib import Path

from scripts.common.actions import Action
from scripts.common.api import HqUnavailable
from scripts.common.controller import ScriptController
from scripts.common.runtime import HqRuntime
from scripts.common.stop_threshold import threshold_actions
from scripts.expand.budget import keep_budgets, remove_budgets
from scripts.expand.command import command_ship
from scripts.expand.config import ExpandConfig
from scripts.expand.decide import decide, idle_since
from scripts.expand.growth import buy_freighters, cut_shuttles, keep_yard_prices, note_order, watch
from scripts.expand.haul import NAME as HAUL_RECORD
from scripts.expand.look import Look, observe
from scripts.expand.markets import trade
from scripts.expand.money import measure
from scripts.expand.probes import home_probes
from scripts.expand.progress import ExpandPhase, ExpandProgress
from scripts.expand.report import summary
from scripts.expand.route_trade import trading_off
from scripts.expand.scrap import scrap_extractors
from scripts.expand.survey import note_systems, survey
from scripts.expand.tiers import Tiers


class ExpandController(ScriptController):
    log = logging.getLogger("expand")

    def __init__(self, rt: HqRuntime, progress: ExpandProgress, cfg: ExpandConfig, report: Path | None = None,
                 stay: bool = False):
        super().__init__(rt, progress, cfg.tick_seconds, report)
        self.cfg, self.stay = cfg, stay  # stay: go on after DONE (HQ runs in this process)
        self.tiers = Tiers(rt.hq, cfg, report)

    async def tick(self) -> bool:
        """One look and its decisions (none when HQ did not answer). True once DONE and not staying."""
        self.cfg = self.tiers.configure()  # `tiers.json` may change the claim rule
        look = await observe(self.rt, self.cfg)
        if look is None:
            return False
        self._sample(look)
        for news in note_systems(look, self.progress):
            self.note(look.now, "system", news)
            self.progress.reach(news.split(" ")[0], look.now)
        self.progress.money = measure(look, self.cfg)
        self.progress.idle_since = idle_since(look, self.progress)
        for action in await self._grow(look):  # before decide: it sets the claim limit and the probe allowance
            await self.apply(action, look.now)
        for action in decide(look, self.progress, self.cfg):
            await self.apply(action, look.now)
        if look.gate_complete:  # until then the startup script tunes it
            for action in await threshold_actions(self.rt.hq, self.progress, look.now, self.cfg):
                await self.apply(action, look.now)
        for action in await trading_off(self.rt.hq, self.cfg):
            await self.apply(action, look.now)
        for action in await home_probes(self.rt.hq, look):
            await self.apply(action, look.now)
        await survey(self.rt.hq, look, self.progress, self.cfg)
        for action in await scrap_extractors(self.rt.hq, look, self.progress, self.cfg):
            await self.apply(action, look.now)  # before trading: it must find the extraction ended
        actions = await self._trade(look)
        actions += await self._invest(look)
        for action in await self._tiers(look):  # after trading: it counted the systems waiting for a ship
            await self.apply(action, look.now)
        await keep_budgets(self.rt.hq, look, self.progress, self.cfg)
        for action in actions:
            await self.apply(action, look.now)
        if look.gate_complete:  # after the pools' changes: it sees the ones just made
            for action in await command_ship(self.rt.hq, look, self.progress, self.cfg):
                await self.apply(action, look.now)
        done = self.progress.phase == ExpandPhase.DONE
        if done and not self.stay:
            await remove_budgets(self.rt.hq, self.cfg)  # nobody is left to spend it
        self.progress.finished_at = (self.progress.finished_at or look.now) if done else None
        self.save()
        return done and not self.stay

    async def _tiers(self, look: Look) -> list[Action]:
        """The tiers' patch. A read HQ did not answer, or a fault here, must not stop the rest of the tick."""
        try:
            return await self.tiers.step(look, self.progress)
        except HqUnavailable as error:
            self.log.warning("no tiers this tick: %s", error)
        except Exception:
            self.log.exception("the tiers failed this tick")
        return []

    async def _grow(self, look: Look) -> list[Action]:
        if not look.gate_complete:
            return []
        try:
            return await watch(self.rt.hq, look, self.progress, self.cfg, self._haul_record())
        except HqUnavailable as error:
            self.log.warning("the freighters were not measured this tick: %s", error)
            return []

    async def _invest(self, look: Look) -> list[Action]:
        """The freighters' purchases, their yards' prices, and the shuttles' end."""
        if not look.gate_complete:
            return []
        hq, progress, cfg = self.rt.hq, self.progress, self.cfg
        try:
            actions = await cut_shuttles(hq, look, progress, cfg, self._haul_record())
            actions += await buy_freighters(hq, look, progress, cfg)
            return actions + await keep_yard_prices(hq, look, progress, cfg)
        except HqUnavailable as error:
            self.log.warning("no investment step this tick: %s", error)
            return []

    def _haul_record(self) -> Path:
        return (self.report or Path("expand.json")).with_name(HAUL_RECORD)

    async def applied(self, action: Action, now: datetime) -> None:
        if action.key == "freighter":
            note_order(self.progress, now)
        if action.key == "tiers":
            self.tiers.told(action)
        await super().applied(action, now)

    async def _trade(self, look: Look) -> list[Action]:
        """The trading step's actions. A read HQ did not answer skips the step this tick, undoing what it noted for
        orders that are now not sent; the rest of the tick goes on."""
        if not look.gate_complete or self.progress.growth.cut_at:
            return []
        progress = self.progress
        noted = progress.ship_fund, dict(progress.sent), dict(progress.moved)
        dried = dict(progress.dried)
        try:
            return await trade(self.rt.hq, look, progress, self.cfg)
        except HqUnavailable as error:
            progress.ship_fund, progress.sent, progress.moved = noted
            progress.dried = dried
            self.log.warning("no trading step this tick: %s", error)
            return []

    def _sample(self, look: Look) -> None:
        samples = self.progress.credits
        if not samples or (look.now - samples[-1][0]).total_seconds() >= self.cfg.sample_every:
            samples.append((look.now, look.credits))

    def summary(self) -> str:
        return summary(self.progress)
