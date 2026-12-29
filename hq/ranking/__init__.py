"""
The market-read ranking's service (`actors/market_rank/` has the formula): once a minute it scores every market read,
adds the best to the lasting probes' queues (`actors/scout/ranked.py`) and records the waterline. The queues are
the probe states' own (`ScoutProbeState.queue`): they survive restarts and go with a cancelled probe.
A pass never waits for a probe: what it gives one is posted (`outbox.py`) and taken after the probe's step in flight.
`probes.py`: the probes as the ranking sees them and posting a queue to one; `stationing.py`: the stations;
`bases.py`: when the base scores are worked out anew; `history.py`: the stored waterlines;
`service.py`: the loop.
"""
from hq.ranking.history import History
from hq.ranking.service import Ranker, ranking_service

__all__ = ["History", "Ranker", "ranking_service"]
