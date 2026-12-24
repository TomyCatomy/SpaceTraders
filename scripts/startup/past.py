"""The snapshot's share of the ledger and price history: HQ's summaries of what happened, by phase."""
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from scripts.startup.config import StartupConfig
from scripts.startup.observe_freeze import lookback_minutes
from scripts.startup.progress import Phase

if TYPE_CHECKING:
    from scripts.startup.api import HqClient
    from scripts.startup.snapshot import Snapshot

FEED_SALES_WINDOW = timedelta(hours=6)
TRADED = ("PURCHASE", "SELL")


async def take_past(hq: "HqClient", snap: "Snapshot", system: str, cfg: StartupConfig, phase: Phase,
                    now: datetime) -> None:
    since = now - timedelta(minutes=lookback_minutes(cfg))
    snap.market_reads = await hq.market_reads(system, since, cfg.freeze_reads)
    snap.traded = {g.keys["waypoint"] for g in await hq.ledger_groups("waypoint", "kind", since=since)
                   if g.keys["kind"] in TRADED}
    await take_checked(hq, snap, now)
    if phase.at_least(Phase.TRADE):
        window = now - timedelta(seconds=cfg.choice_window)
        snap.contract_entries = await hq.ledger(actor_kind="contract_plan", since=window)
        recent = now - timedelta(seconds=cfg.size_window)
        snap.extraction_entries = await hq.ledger(actor_kind="extraction", since=recent)
    if phase.at_least(Phase.PLAN):
        snap.resting = await hq.price_lows(system, now - timedelta(seconds=cfg.gate_resting_window))


async def take_checked(hq: "HqClient", snap: "Snapshot", now: datetime) -> None:
    """What the effect checks look at: the feeds' sales and when each good was last bought."""
    sales = await hq.ledger_groups("operation_id", "good", "kind", since=now - FEED_SALES_WINDOW)
    snap.feed_sales = {(g.keys["operation_id"], g.keys["good"]): g.units for g in sales if g.keys["kind"] == "SELL"}
    snap.bought_at = {g.keys["good"]: g.last_at for g in await hq.ledger_groups("good", "kind")
                      if g.keys["kind"] == "PURCHASE"}
