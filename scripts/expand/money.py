"""What the agent earns and what exploring may spend, for the log and the report (pure): neither limits anything."""
from scripts.expand.config import ExpandConfig
from scripts.expand.look import Look

EARNED = ("SELL", "CONTRACT", "PURCHASE")  # earning's ledger kinds: ship purchases and jumps are the expansion's


def rate(look: Look, cfg: ExpandConfig) -> float:
    """Net credits per hour, over the short window or the long one, whichever is better: a contract's goods are
    bought long before it pays, so one hour alone can look like a loss while earning goes on."""
    windows = [(look.window, cfg.rate_window), (look.long, cfg.long_window)]
    return max(sum(w.get(k, (0, 0))[0] for k in EARNED) * 3600 / span for w, span in windows if w or not look.long)


def room(look: Look) -> int:
    """What the expansion budget lets be spent now (the credits while HQ does not say)."""
    return look.credits if look.room is None else look.room


def measure(look: Look, cfg: ExpandConfig) -> dict[str, float]:
    return {"rate": rate(look, cfg), "budget": room(look)}


def numbers(look: Look, cfg: ExpandConfig) -> str:
    return f"credits {look.credits:,}, earning {rate(look, cfg):,.0f}/h, expansion budget {room(look):,}"
