"""Settings of the whole fleet's trading that change while it runs, kept in the actor database."""
from sqlalchemy import Integer, String
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from runtime import db

DEFAULT_MIN_STOP_PROFIT = 1
_KEY = "min_stop_profit"


class SettingRow(db.RuntimeBase):
    __tablename__ = "trade_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[int] = mapped_column(Integer)


class TradeSettings:
    def __init__(self, engine: Engine):
        db.create_all(engine)
        self.engine = engine

    def min_stop_profit(self) -> int:
        """Credits a stop must add before a trip trades there (actors/along)."""
        with Session(self.engine) as session:
            row = session.get(SettingRow, _KEY)
            return DEFAULT_MIN_STOP_PROFIT if row is None else row.value

    def set_min_stop_profit(self, value: int) -> None:
        with Session(self.engine) as session, session.begin():
            session.merge(SettingRow(key=_KEY, value=value))
