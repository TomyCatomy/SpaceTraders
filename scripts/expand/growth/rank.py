"""The systems a freighter could be bought for, ranked from their routes, and the pick among them."""
from scripts.expand.config import ExpandConfig
from scripts.expand.growth_record import Candidate
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.markets.depth import ship_values
from scripts.expand.markets.paths import gate_path
from scripts.expand.progress import ExpandProgress

CANDIDATES = 20  # systems ranked, the best quoted first (each is one read of HQ)


async def candidates(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Candidate]:
    """Ranked again once `retry_seconds` old."""
    g = progress.growth
    if g.ranked_at is None or (look.now - g.ranked_at).total_seconds() >= cfg.retry_seconds or not g.candidates:
        g.candidates, g.ranked_at = await _rank(hq, look, progress, cfg), look.now
    return g.candidates


async def _rank(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Candidate]:
    quoted = sorted((s for s, m in progress.markets.items() if m.quote > 0), key=lambda s: -progress.markets[s].quote)
    known, found = {look.system, *progress.systems}, []
    for system in dict.fromkeys([look.system, *quoted[:CANDIDATES]]):
        routes = await hq.intra_routes(system, cfg.freighter_speed, cfg.freighter_cargo, cfg.freighter_fuel,
                                       cfg.price_age)
        values = ship_values(routes, 1.0, cfg)
        if not values or values[0] <= 0:
            continue
        path = await gate_path(hq, look.system, system, known)
        if path is not None:
            market = max(routes, key=lambda r: r.credits_per_hour).plan.buy_market
            found.append(Candidate(system=system, market=market, values=list(values), jumps=len(path)))
    return found


def value_of(candidate: Candidate, there: list[str]) -> float:
    """What one more ship there would make, the ships there (or on their way) taking the best routes first."""
    count = there.count(candidate.system)
    return candidate.values[count] if count < len(candidate.values) else 0.0


async def apart(hq: ExpandHq, look: Look, progress: ExpandProgress, system: str, others: list[str],
                jumps: int) -> bool:
    """Whether `system` is at least `jumps` jumps from each of `others` (an unknown way: not)."""
    known = {look.system, *progress.systems}
    for other in others:
        path = None if other == system else await gate_path(hq, other, system, known)
        if path is None or len(path) < jumps:
            return False
    return True
