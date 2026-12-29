"""The learned read targets (actors/market_rank/use.py) as the ranking asks for them: `p` kept for `CHANCE_FOR`."""
from datetime import datetime, timedelta

from sqlalchemy.engine import Engine

from actors.market_rank import RankStore, RankWeights, Snapshot, chances, history, targets

CHANCE_FOR = timedelta(hours=1)


class Learned:
    def __init__(self, engine: Engine, store: RankStore):
        self.engine, self.store = engine, store
        self.chance: dict[str, float] = {}
        self.at: datetime | None = None

    def targets(self, snapshot: Snapshot, now: datetime, w: RankWeights) -> dict[str, float]:
        """Market -> its learned read target; none while `reads_per_day` or `learned_share` is 0. Blocking."""
        if w.reads_per_day <= 0 or w.learned_share <= 0:
            self.at = None
            return {}
        systems = {m.symbol: m.system for m in snapshot.markets}
        if self.at is None or now - self.at >= CHANCE_FOR:
            base = self.store.bases()[0]
            self.chance = chances(snapshot.goods, systems, snapshot.links, snapshot.unbuilt, base,
                                  history(self.engine, now, w))
            self.at = now
        listed = [m.symbol for m in snapshot.markets if m.read_at is not None and not m.idle]
        return targets(self.chance, systems, listed, w)
