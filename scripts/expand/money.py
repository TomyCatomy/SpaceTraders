"""How many systems the exploration may claim, from measured values (pure)."""
from dataclasses import asdict, dataclass

from scripts.expand.config import ExpandConfig
from scripts.expand.look import Look

EARNED = ("SELL", "CONTRACT", "PURCHASE")  # earning's ledger kinds: ship purchases and jumps are the expansion's
_GOING = ("ARRIVED", "SCOUTING", "READY")  # an onward probe in one of these still takes a system


@dataclass(frozen=True)
class Money:
    rate: float  # net credits per hour earned lately
    reserve: int  # held for earning
    committed: int  # still to pay for claims and probes already decided
    cost: int  # one more system: a probe and the jumps to get it there
    affordable: int  # further systems the rest covers (0 while nothing is earned)
    held: int  # systems the exploration has, or has probes for

    @property
    def cap(self) -> int:
        """The `max_systems` to set: never below what is under way."""
        return max(1, self.held + self.affordable)

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


def claim_limit(money: Money, cfg: ExpandConfig) -> int:
    """The money's `cap`, under the configured `max_systems`."""
    return money.cap if cfg.max_systems is None else min(money.cap, cfg.max_systems)


def _rate(look: Look, cfg: ExpandConfig) -> float:
    """Net credits per hour, over the short window or the long one, whichever is better: a contract's goods are
    bought long before it pays, so one hour alone can look like a loss while earning goes on."""
    windows = [(look.window, cfg.rate_window), (look.long, cfg.long_window)]
    return max(sum(w.get(k, (0, 0))[0] for k in EARNED) * 3600 / span for w, span in windows if w or not look.long)


def measure(look: Look, cfg: ExpandConfig, seed_price: int = 0) -> Money:
    """`seed_price`: what starting still costs (a first probe to buy). The home system is the seed's."""
    rate = _rate(look, cfg)
    reserve = max(look.reserved, -look.recent.get("PURCHASE", (0, 0))[0])
    probe = look.probe_price or cfg.probe_estimate
    jump = _jump_price(look, cfg)
    claims = [] if look.view is None else look.view.systems
    probes = [] if look.view is None else look.view.probes
    reached = sum(1 for s in claims if s.reached and s.depth > 0)
    jumps = max(1.0, look.jumps[1] / reached) if reached else 1.0
    way = int(jumps * jump)
    onward = sum(1 for p in probes if p.role == "onward" and p.step in _GOING)
    supply = sum(p.supply for p in probes)
    committed = (sum(1 for s in claims if not s.reached) + onward) * way + supply * (probe + way)
    spare = look.credits - reserve - committed - seed_price - look.saving
    earning = rate > 0 or not cfg.require_earning
    affordable = max(0, spare // (probe + way)) if earning else 0
    held = len(claims) + onward + supply if look.view is not None else 1
    return Money(rate, reserve, committed, probe + way, affordable, held)


def _jump_price(look: Look, cfg: ExpandConfig) -> int:
    net, units = look.jumps
    return -net // units if units else cfg.antimatter_estimate
