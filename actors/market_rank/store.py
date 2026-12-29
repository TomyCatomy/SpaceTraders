"""The stored base scores, stations and probe floors (`StepContext.ranked`: there when market reads are ranked)."""
from datetime import datetime

from sqlalchemy import delete, insert, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from runtime.cache_tables import MarketBasePricedRow, MarketBaseRow, ProbeFloorRow
from runtime.db import create_all


class RankStore:
    def __init__(self, engine: Engine):
        self.engine = engine
        create_all(engine)

    def bases(self) -> tuple[dict[str, float], set[str], datetime | None]:
        """(market -> base score, the stationed markets, when they were worked out)."""
        row = MarketBaseRow
        with Session(self.engine) as session:
            rows = session.execute(select(row.market, row.base, row.station, row.at)).all()
        at = min((r.at for r in rows), default=None)
        return {r.market: r.base for r in rows}, {r.market for r in rows if r.station}, at

    def priced_then(self) -> set[str]:
        """The marketplaces that had been priced when the base scores were worked out."""
        with Session(self.engine) as session:
            return set(session.scalars(select(MarketBasePricedRow.market)))

    def save_bases(self, base: dict[str, float], stations: set[str], at: datetime, priced: set[str]) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(delete(MarketBasePricedRow))
            session.add_all(MarketBasePricedRow(market=m) for m in priced)
            session.execute(delete(MarketBaseRow))
            if base:
                session.execute(insert(MarketBaseRow), [{"market": m, "base": v, "station": m in stations, "at": at}
                                                        for m, v in base.items()])

    def floor(self) -> dict[str, int]:
        """System -> the fewest probes it needs for its stations."""
        with Session(self.engine) as session:
            return dict(session.execute(select(ProbeFloorRow.system, ProbeFloorRow.probes)).all())

    def save_floor(self, floor: dict[str, int]) -> None:
        if floor == self.floor():
            return
        with Session(self.engine) as session, session.begin():
            session.execute(delete(ProbeFloorRow))
            session.add_all(ProbeFloorRow(system=s, probes=n) for s, n in floor.items())
