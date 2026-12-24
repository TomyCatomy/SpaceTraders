"""How many systems the exploration may claim: what the expansion budget holds, over what one more costs (pure)."""
from dataclasses import asdict, dataclass

from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
from scripts.expand.look import Look

EARNED = ("SELL", "CONTRACT", "PURCHASE")  # earning's ledger kinds: ship purchases and jumps are the expansion's
_GOING = ("ARRIVED", "SCOUTING", "READY")  # an onward probe in one of these still takes a system


@dataclass(frozen=True)
class Money:
    rate: float  # net credits per hour earned lately (reported only: the budget decides)
    budget: int  # what the expansion budget lets be spent now
    committed: int  # still to pay for claims and probes already decided
    cost: int  # one more system: a probe and the jumps to get it there
    affordable: int  # further systems the rest covers
    held: int  # systems the exploration has, or has probes for
    pays: bool = True  # a further system would pay back before the reset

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
    budget = look.credits - look.reserved if look.room is None else look.room
    pays = _pays(look, cfg, probe + way)
    affordable = max(0, (budget - committed - seed_price - look.saving) // (probe + way)) if pays else 0
    held = len(claims) + onward + supply if look.view is not None else 1
    return Money(_rate(look, cfg), budget, committed, probe + way, affordable, held, pays)


def _pays(look: Look, cfg: ExpandConfig, system_cost: int) -> bool:
    """Whether a new system, with a trader in it, earns its cost back in the time left before the reset."""
    quoted = look.quote * cfg.trade_quote_factor if look.quote else cfg.trade_quote_cap
    hours = min(cfg.ship_payback_hours, hours_left(look.reset_at, look.now)) - cfg.jump_hours
    cost = system_cost + (look.trader_price or cfg.trader_estimate)
    return min(quoted, cfg.trade_quote_cap) * max(0.0, hours) > cost


def _jump_price(look: Look, cfg: ExpandConfig) -> int:
    net, units = look.jumps
    return -net // units if units else cfg.antimatter_estimate
