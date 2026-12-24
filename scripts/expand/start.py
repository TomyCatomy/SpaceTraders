"""Starting the exploration: which probe goes first (pure)."""
from dataclasses import replace

from scripts.common.actions import Action, wait
from scripts.common.api import BuyDetail, BuyEntry, StartOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.look import PROBE, Look
from scripts.expand.money import Money, claim_limit, measure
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
    """Start the exploration, if the money covers one system beyond home (and the probe, if one must be bought)."""
    ship, take = seed(look, progress)
    price = 0 if ship is not None else look.probe_price or cfg.probe_estimate
    money = measure(replace(look, saving=0), cfg, seed_price=price)  # the exploration comes before a trader
    if money.affordable < 1:
        return wait("start", short(money))
    since = progress.since("start", look.now)
    if since is not None and since < cfg.retry_seconds:
        return wait("start", "the last start is too recent to repeat")
    entry = ship if ship is not None else BuyEntry(buy=BuyDetail(type=PROBE))
    command = StartOperation(kind="explore", ships={"probe": [entry]}, params=params(money, cfg), labels=LABELS,
                             take=take)
    who = f"{ship}{' (taken from scouting)' if take else ''}" if ship else f"a new probe (about {price:,})"
    limit = command.params["max_systems"]
    return Action("start", f"start exploring with {who}, up to {limit} systems: {numbers(money, look)}", command)


def params(money: Money, cfg: ExpandConfig) -> dict:
    out = {"max_systems": claim_limit(money, cfg), "max_depth": cfg.max_depth, "max_probes": cfg.max_probes}
    if cfg.max_probe_price is not None:
        out["max_probe_price"] = cfg.max_probe_price
    return out


def numbers(money: Money, look: Look) -> str:
    return (f"credits {look.credits:,}, earning {money.rate:,.0f}/h, reserve {money.reserve:,}, "
            f"a system costs {money.cost:,}")


def short(money: Money) -> str:
    """Why no further system can be claimed (no volatile numbers: the reason is logged when it changes)."""
    if money.affordable:
        return "nothing to change"
    if money.rate <= 0:
        return "no further system: nothing was earned lately (is a trade pool or a contract rule running?)"
    return "no further system: the credits beside the earning reserve do not cover one"
