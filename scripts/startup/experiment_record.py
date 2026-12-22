"""The record of the one feeding pause (experiment.py), kept in Progress."""
from datetime import datetime

from pydantic import BaseModel


class FeedTest(BaseModel):
    good: str  # the gate material
    market: str  # its maker: no feed is started for it until `ended`
    inputs: list[str]
    resting: int  # the material's resting price when the pause began
    fed_since: datetime  # the first delivery of a feed to the maker
    started: datetime  # no new feeds from here
    quiet: datetime | None = None  # the running feeds had ended: the unfed stretch begins
    ended: datetime | None = None
