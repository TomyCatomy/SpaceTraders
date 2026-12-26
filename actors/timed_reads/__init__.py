"""
Timed market reads: a client asks for market X to be freshly read by time T (HQ `PUT /scouting/wanted/{owner}`).

`Board` holds the requests (in memory: a client re-sends its whole set on every replan, so a restart of HQ only
loses one tick's worth) and the errands: which probe should go to which wanted market (`errands.py`, pure). The HQ
service (`hq/timed_reads.py`) reads a wanted market shortly before T wherever one of our ships is; a probe on an
errand (`actors/scout/errand.py`) only gets itself there and stays until the read is done.
"""
from actors.timed_reads.board import Board, Want
from actors.timed_reads.errands import ErrandRules, ProbeAt, assign, flight_seconds

__all__ = ["Board", "ErrandRules", "ProbeAt", "Want", "assign", "flight_seconds"]
