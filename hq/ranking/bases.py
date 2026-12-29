"""The base scores and stations: the stored ones, worked out anew when due."""
from datetime import datetime, timedelta

from actors.market_rank import RankStore, RankWeights, Snapshot, base_scores, select, weights_of

# How soon to work them out again while some marketplace had not been priced at the last time (or is new since).
UNPRICED_EVERY = timedelta(minutes=10)


def _due(snapshot: Snapshot, store: RankStore, at: datetime, now: datetime, w: RankWeights) -> bool:
    every = timedelta(hours=w.base_hours)
    if not {m.symbol for m in snapshot.markets} <= store.priced_then():
        every = min(every, UNPRICED_EVERY)
    return now - at >= every


def bases(snapshot: Snapshot, store: RankStore, now: datetime, w: RankWeights) -> tuple[dict[str, float], list[str]]:
    """(the markets' queueing weights, the stations best first). Blocking."""
    base, stations, at = store.bases()
    if at is None or _due(snapshot, store, at, now, w):
        systems = {m.symbol: m.system for m in snapshot.markets if m.symbol in snapshot.goods}  # read ones
        base = base_scores(snapshot.goods, systems, snapshot.links, snapshot.unbuilt, w.base_reach)
        stations = set(select(base, stations, w))
        store.save_bases(base, stations, now, snapshot.priced)
    return weights_of(base, w), sorted(stations, key=lambda m: (-base[m], m))
