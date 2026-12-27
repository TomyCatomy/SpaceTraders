"""
The market-read ranking's service (`actors/market_rank/` has the formula): once a minute it scores every market read,
queues the best on the idle lasting probes (`actors/scout/ranked.py`) and records the waterline. The queued reads are
the probe states' own (`ScoutProbeState.queued`): they survive restarts and go with a cancelled probe.
`probes.py`: the probes as the ranking sees them and giving one a read; `stationing.py`: the stations;
`history.py`: the stored waterlines; `service.py`: the loop.
"""
from hq.ranking.history import History
from hq.ranking.service import Ranker, ranking_service

__all__ = ["History", "Ranker", "ranking_service"]
