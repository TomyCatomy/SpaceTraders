"""Each tick: the settings file read again; every `compute_seconds`: the tiers, told to the exploration when they
changed. Only HQ's cache is read (no game request)."""
import asyncio
import logging
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from scripts.common.actions import Action
from scripts.common.api import UpdateOperation
from scripts.common.earning.reset import hours_left
from scripts.common.haul import HaulConfig, HaulHq, load_record
from scripts.common.haul import Look as Markets
from scripts.common.haul.impact import Impact
from scripts.expand.config import ExpandConfig
from scripts.expand.haul import NAME as HAUL
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.look import haulers
from scripts.expand.progress import ExpandProgress
from scripts.expand.tier_settings import NAME, Settings, TierSettings
from scripts.expand.tiers.classes import FAST, MIDDLE, SLOW, Hold, Targets, intra_markets, targets
from scripts.expand.tiers.freight import pair_values

log = logging.getLogger("expand")


class Tiers:
    def __init__(self, hq: ExpandHq, cfg: ExpandConfig, report: Path | None):
        self.hq, self.cfg = hq, cfg
        self.settings = Settings(cfg.tiers, None if report is None else report.with_name(NAME))
        self.haul_path = None if report is None else report.with_name(HAUL)
        self.markets = Markets(HaulHq.sharing(hq))
        self.hold = Hold()
        self._computed: datetime | None = None
        self._targets: Targets | None = None
        self._sent: tuple[str, Targets] | None = None  # (exploration, what it was told)
        self._was: TierSettings | None = None

    def configure(self) -> ExpandConfig:
        """Reads the settings file: the run's config with the file's claim rule settings."""
        self.settings.read()
        return replace(self.cfg, **self.settings.claims)

    async def step(self, look: Look, progress: ExpandProgress) -> list[Action]:
        """The patch of the running exploration's tiers, if they changed."""
        settings = self.settings.current
        if look.running is None or look.running.status in ("starting", "paused") or not look.gate_complete:
            return []
        if not settings.enabled:
            progress.tiers = "off"
            return self._tell(look, Targets(0))
        await self.markets.prices({look.system, *progress.systems}, look.now,
                                  HaulConfig(refresh_per_tick=settings.read_per_tick))
        if self.markets.unread():  # a part of the map would call every other market slow
            return []
        if settings != self._was or self._computed is None or \
                (look.now - self._computed).total_seconds() >= settings.compute_seconds:
            await self._compute(look, progress, settings)
        return self._tell(look, self._targets)

    async def _compute(self, look: Look, progress: ExpandProgress, cfg: TierSettings) -> None:
        legs = self._legs()
        shuttles = {s.system for s in haulers(look, self.cfg)}
        spare = self.settings.claims.get("claim_spare", self.cfg.claim_spare)
        best = progress.idle_traders + spare + cfg.candidates_extra
        used = shuttles | set(progress.waiting[:best])  # systems whose intra pairs a shuttle can use
        hours = hours_left(progress.reset_at, look.now)
        wanted = await asyncio.to_thread(self._work, used, legs, hours, cfg)
        self._targets = self.hold.apply(wanted, look.now.timestamp(), cfg)
        self._computed, self._was = look.now, cfg
        self._report(self._targets, look.now, progress, cfg)
        if latest := await self.hq.waterline():
            progress.waterline = f"{latest.waterline:,.0f} (queued {latest.queued} + {latest.added})"

    def _work(self, systems: set[str], legs: set[str], hours: float, cfg: TierSettings) -> Targets:
        universe = self.markets.universe
        values = pair_values(universe, Impact(HaulConfig()), cfg.cargo, cfg.middle_pair)
        return targets(values, intra_markets(universe, systems, cfg.intra_profit) | legs, hours, cfg)

    def _legs(self) -> set[str]:
        """The markets haul's legs under way and unsold hauls use (its record beside the report)."""
        if self.haul_path is None or not self.haul_path.is_file():
            return set()
        try:
            state = load_record(self.haul_path, datetime.min)
        except (OSError, ValueError):
            return set()
        legs = [(leg.buy, leg.sell) for leg in state.legs.values()]
        legs += [(haul.buy, haul.planned or haul.sell) for haul in state.open.values()]
        return {m for pair in legs for m in pair if m}

    def _tell(self, look: Look, wanted: Targets) -> list[Action]:
        op = look.running
        held = op.params.get("market_age_default", 0)
        if self._sent == (op.id, wanted) and held == wanted.default or not held and not wanted.default:
            return []
        command = UpdateOperation(operation_id=op.id, params={"market_ages": wanted.ages,
                                                              "market_age_default": wanted.default})
        text = f"tiers {'off' if not wanted.default else f'for {len(wanted.ages):,} markets'} on {op.id}"
        return [Action("tiers", text, command, quiet=True)]

    def told(self, action: Action) -> None:
        """HQ accepted the patch."""
        params = action.command.params
        self._sent = (action.command.operation_id, Targets(params["market_age_default"], params["market_ages"]))

    def _report(self, found: Targets, now: datetime, progress: ExpandProgress, cfg: TierSettings) -> None:
        ages: dict[str, list[float]] = {FAST: [], MIDDLE: [], SLOW: []}
        for market, goods in self.markets.universe.quotes.items():
            if goods:
                ages[found.tier(market, cfg)].append(now.timestamp() - min(q.at for q in goods.values()))
        progress.tiers = ", ".join(f"{tier} {len(old)} (oldest {max(old, default=0) / 60:.0f} min)"
                                   for tier, old in ages.items())
        log.info("tiers: %s", progress.tiers)
