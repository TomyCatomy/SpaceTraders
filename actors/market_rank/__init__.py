"""
Ranking of the probes' market reads (pure, over what `inputs.py` reads from the cache). The HQ service
(`hq/ranking.py`) runs it once a minute; a probe only reads the markets of its queue (`actors/scout/ranked.py`).

    base   = what one transaction of each good could earn with the best other side within `base_reach` jumps
             (`base.py`; worked out every `base_hours`, stored; no age in it;
             every 10 minutes while a marketplace had not been priced then: `hq/ranking/bases.py`)
    weight = (best_interval / median_interval) ^ (2 x (1 - rank)), `rank` that of the base score among the markets
             something is earned at (`base_curve.py`): 1 the best, 1/4.5 the median, 1/20 the worst and the others
    target = best_interval / weight x (1 + jumps / jump_half) / (the same at the median jumps) / frequented,
             at least `best_interval`: minutes between reads (40 the best, 180 the median at the typical distance)
    score  = age / target; only a read that is due (1 or more) is queued

- `frequented`: 1 .. 1 + `frequent_boost` by how often our trading ships traded there lately (`frequent.py`); it never
  lowers a score and leaves base scores and stations alone.
- `age`: minutes since the market's prices were last read; never read (or, at a shipyard, no ship prices): `never_age`
  against a target of `best_interval`, so those come first.
- `jumps`: from the nearest trading ship (cargo hold of `trading_cargo` or more) over built gates; none: `unreachable`.
- A market read once that trades nothing but FUEL is never scored; nor any read one once the refresh tiers stop
  reading (scripts/expand/tiers/, near the reset).

So a score says how late a read is, and starvation needs no rule of its own: age grows until any market comes first.
With `smart_reads` on (temporary toggle) none of weight, target or due time applies to a read market: its score is
the hours unread x sqrt(p x r) (`use.py`, inputs `use_inputs.py`; worked out hourly, kept in memory), `p` the chance
we trade there in 24 h, `r` its price changes an hour. The queue is then always full, so the probes read with all the
requests left over, in that order.

Short of probes or requests, every interval stretches by about the waterline; with spare ones, nothing is read early.

The top `station_fraction` markets by base score each get a probe of their own (`stations.py`): it stands there and
reads only that market, when the ranking queues it. The exploration is told how many probes a system needs for this
(`store.py` `floor`) and moves spare ones there or buys them, `stations_pending` at a time. Freighters' timed reads
(actors/timed_reads/) are outside all of this: their own quota, AHEAD / MOVEMENT priority, over these BACKGROUND reads.

Every lasting probe has a queue of "get there and read" entries (`queues.py`, `assign.py`). Once a minute the highest
scoring reads not queued go on the queues, up to `queue_factor x rate_per_minute` entries in all (each entry counts as
one read, the one being flown to too), each on the probe of its system that would be there soonest; a probe takes its
own by score against the flight. An entry is dropped once its market was read by anyone, or the probe may no longer
read it. The **waterline** is the highest score among the reads a probe could serve that are not queued.
"""
from actors.market_rank.assign import Addition, Pick, choose
from actors.market_rank.base import base_scores, weights_of
from actors.market_rank.frequent import boost, visits
from actors.market_rank.inputs import CacheSource, Snapshot
from actors.market_rank.queues import Probe
from actors.market_rank.score import Market, jumps_from, scores
from actors.market_rank.stations import floors, released, select
from actors.market_rank.store import RankStore
from actors.market_rank.use import chances, priorities
from actors.market_rank.use_inputs import history
from actors.market_rank.weights import RankWeights

__all__ = [
    "Addition", "CacheSource", "Market", "Pick", "Probe", "RankStore", "RankWeights", "Snapshot",
    "base_scores", "boost", "chances", "choose", "floors", "history", "jumps_from", "priorities", "released", "scores",
    "select", "visits", "weights_of",
]
