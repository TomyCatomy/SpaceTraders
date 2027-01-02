"""Weights of the market-read ranking set while it runs (over HQ_RANKING), kept in the actor database."""
from sqlalchemy import Float, String, delete
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from runtime import db


class RankSettingRow(db.RuntimeBase):
    __tablename__ = "ranking_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[float] = mapped_column(Float)


class RankSettings:
    def __init__(self, engine: Engine):
        db.create_all(engine)
        self.engine = engine

    def get(self) -> dict[str, float]:
        with Session(self.engine) as session:
            return {row.key: row.value for row in session.query(RankSettingRow)}

    def replace(self, values: dict[str, float]) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(delete(RankSettingRow))
            session.add_all(RankSettingRow(key=k, value=v) for k, v in values.items())
