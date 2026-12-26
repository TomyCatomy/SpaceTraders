"""Each tick: the claim rule's answer for `decide`; every `compute_seconds`: the tiers, told to the exploration when
they changed. Only HQ's cache is read (no game request)."""
import asyncio
import logging
from datetime import datetime, timedelta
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
from scripts.expand.tiers.claims import Harvest, harvest
from scripts.expand.tiers.classes import FAST, MIDDLE, SLOW, Hold, Targets, intra_markets, targets
from scripts.expand.tiers.freight import pair_values

log = logging.getLogger("expand")


class Tiers:
    def __init__(self, hq: ExpandHq, cfg: ExpandConfig, report: Path | None):
        self.hq, self.cfg = hq, cfg
        self.settings = Settings(cfg.tiers, None if report is None else report.with_name(NAME))
        self.haul_path = None if report is None else report.with_name(HAUL)
        self.markets = Markets(HaulHq.sharing(hq))
        self.hold, self.harvest = Hold(), None
        self._computed: datetime | None = None
        self._targets: Targets | None = None
        self._sent: tuple[str, Targets] | None = None  # (exploration, what it was told)
        self._was: TierSettings | None = None

    async def step(self, look: Look, progress: ExpandProgress) -> list[Action]:
        """Sets `progress.claims_open`, and returns the patch of the running exploration's tiers, if it changed."""
        settings = self.settings.read()
        await self._claims(look, progress, settings)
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

    async def _claims(self, look: Look, progress: ExpandProgress, cfg: TierSettings) -> None:
        since = look.now - timedelta(seconds=cfg.idle_seconds)
        sellers = {e.ship for e in await self.hq.ledger(kind="SELL", since=since)}
        hours = hours_left(progress.reset_at, look.now)
        self.harvest = harvest(haulers(look, self.cfg), sellers, look, progress, hours, cfg)
        if progress.claims_open != self.harvest.open:
            log.info("claims %s: %s", "open" if self.harvest.open else "paused", self.harvest.why(cfg))
        progress.claims_open = self.harvest.open

    async def _compute(self, look: Look, progress: ExpandProgress, cfg: TierSettings) -> None:
        legs = self._legs()
        shuttles = {s.system for s in haulers(look, self.cfg)}
        wanted = await asyncio.to_thread(self._work, shuttles, self.harvest, legs, look.now, cfg)
        self._targets = self.hold.apply(wanted, look.now.timestamp(), cfg)
        self._computed, self._was = look.now, cfg
        self._report(self._targets, look.now, progress, cfg)

    def _work(self, shuttles: set[str], found: Harvest, legs: set[str], now: datetime,
              cfg: TierSettings) -> Targets:
        universe = self.markets.universe
        values = pair_values(universe, Impact(HaulConfig()), cfg.cargo, cfg.middle_pair)
        used = intra_markets(universe, shuttles | found.candidates(cfg), cfg.intra_profit) | legs
        return targets(values, used, found.hours, cfg)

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
        log.info("tiers: %s; claims %s", progress.tiers, "open" if progress.claims_open else "paused")
