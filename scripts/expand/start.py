"""Starting the exploration: which probe goes first (pure)."""
from scripts.common.actions import Action, wait
from scripts.common.api import BuyDetail, BuyEntry, StartOperation
from scripts.expand.claims import UNCAPPED
from scripts.expand.config import ExpandConfig
from scripts.expand.look import PROBE, Look
from scripts.expand.money import numbers, room
from scripts.expand.progress import ExpandProgress

LABELS = ["expand"]


def seed(look: Look, progress: ExpandProgress) -> tuple[str | None, bool]:
    """(the probe to start with, whether it is taken from scouting); (None, False): one is bought. An earlier run's
    probe first, then an idle one at home, then a scout where another stays."""
    probes = {s.symbol: s for s in look.ships if s.frame == "FRAME_PROBE"}
    idle = [s for s in sorted(probes) if s not in look.leased and s not in look.held]
    earlier = [s for s in progress.probes if s in probes and s not in look.leased]
    home = [s for s in idle if probes[s].system == look.system]
    if earlier or home:
        return (earlier or home)[0], False
    scouts = sorted(s for s in look.scouts if s in probes and probes[s].system == look.system)
    return (scouts[-1], True) if len(scouts) > 1 else (None, False)


def start(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> Action:
    """Start the exploration (with a probe to buy: once the expansion budget covers it)."""
    ship, take = seed(look, progress)
    price = 0 if ship is not None else look.probe_price or cfg.probe_estimate
    cap = progress.growth.probe_cap
    if price and cap is not None and cap < price:
        return wait("start", "no exploration: this hour's exploring allowance is spent")
    if room(look) < price:
        return wait("start", "no exploration: the expansion budget does not cover a first probe")
    since = progress.since("start", look.now)
    if since is not None and since < cfg.retry_seconds:
        return wait("start", "the last start is too recent to repeat")
    entry = ship if ship is not None else BuyEntry(buy=BuyDetail(type=PROBE))
    command = StartOperation(kind="explore", ships={"probe": [entry]}, params=params(cfg, max_spend=cap),
                             labels=LABELS, take=take)
    who = f"{ship}{' (taken from scouting)' if take else ''}" if ship else f"a new probe (about {price:,})"
    return Action("start", f"start exploring with {who}: {numbers(look, cfg)}", command)


def params(cfg: ExpandConfig, max_systems: int = UNCAPPED, max_spend: int | None = None) -> dict:
    """Set at the start, and kept on a running exploration (`decide.py`)."""
    out = {"max_systems": max_systems, "max_depth": cfg.max_depth, "max_probes": cfg.max_probes,
           "probe_time_value": cfg.probe_time_value, "reread_age": cfg.reread_age}
    if cfg.max_probe_price is not None:
        out["max_probe_price"] = cfg.max_probe_price
    if cfg.claim_order is not None:
        out["claim_order"] = cfg.claim_order
    if max_spend is not None:
        out["max_spend"] = max_spend
    return out
