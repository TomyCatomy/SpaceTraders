"""The smart read order (actors/market_rank/use.py) as the ranking asks for it, kept for `PRIORITY_FOR`."""
from datetime import datetime, timedelta

from sqlalchemy.engine import Engine

from actors.market_rank import RankStore, RankWeights, Snapshot, chances, history, priorities

PRIORITY_FOR = timedelta(hours=1)


class Learned:
    def __init__(self, engine: Engine, store: RankStore):
        self.engine, self.store = engine, store
        self.found: dict[str, float] = {}
        self.at: datetime | None = None

    def priorities(self, snapshot: Snapshot, now: datetime, w: RankWeights) -> dict[str, float] | None:
        """Market -> its smart priority; None while `smart_reads` is off. Blocking."""
        if not w.smart_reads:
            self.at = None
            return None
        if self.at is None or now - self.at >= PRIORITY_FOR:
            systems = {m.symbol: m.system for m in snapshot.markets}
            past = history(self.engine, now, w)
            p = chances(snapshot.goods, systems, snapshot.links, snapshot.unbuilt, self.store.bases()[0], past)
            self.found, self.at = priorities(p, past.rates), now
        return self.found
