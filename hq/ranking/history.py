"""The stored waterlines, one row per addition."""
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from actors.market_rank import Addition
from runtime.cache_tables import RankingRow
from runtime.db import create_all

KEEP = timedelta(days=7)


class History:
    def __init__(self, engine: Engine):
        self.engine = engine
        create_all(engine)

    def add(self, at: datetime, found: Addition, milliseconds: int) -> None:
        with Session(self.engine) as session, session.begin():
            session.merge(RankingRow(at=at, waterline=found.waterline, waterline_market=found.waterline_market,
                                     queued=found.queued, added=len(found.picks), eligible=found.eligible,
                                     unserved=found.unserved, unserved_best=found.unserved_best,
                                     milliseconds=milliseconds))
            session.execute(delete(RankingRow).where(RankingRow.at < at - KEEP))

    def since(self, at: datetime) -> list[RankingRow]:
        """Oldest first."""
        query = select(RankingRow).where(RankingRow.at >= at).order_by(RankingRow.at)
        with Session(self.engine) as session:
            return list(session.scalars(query))
