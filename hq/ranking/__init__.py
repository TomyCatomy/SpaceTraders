"""
The market-read ranking's service (`actors/market_rank/` has the formula): once a minute it scores every market read,
adds the best to the lasting probes' queues (`actors/scout/ranked.py`) and records the waterline. The queues are
the probe states' own (`ScoutProbeState.queue`): they survive restarts and go with a cancelled probe.
`probes.py`: the probes as the ranking sees them and setting a queue on one; `stationing.py`: the stations;
`history.py`: the stored waterlines; `service.py`: the loop.
"""
from hq.ranking.history import History
from hq.ranking.service import Ranker, ranking_service

__all__ = ["History", "Ranker", "ranking_service"]
