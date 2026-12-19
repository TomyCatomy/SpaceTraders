"""The `budget_claims` table (runtime schema): the claims on the agent's credits, and what each has reserved."""
from datetime import datetime

from sqlalchemy import DateTime, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.db import RuntimeBase


class ClaimRow(RuntimeBase):
    __tablename__ = "budget_claims"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str | None] = mapped_column(String, index=True, nullable=True)  # the top-level actor asking
    kind: Mapped[str] = mapped_column(String)
    need: Mapped[int] = mapped_column(Integer)  # credits it still wants in all (ranks and blocks the claims below)
    reserved: Mapped[int] = mapped_column(Integer, default=0)  # held for it until spent or released
    keep: Mapped[int] = mapped_column(Integer, default=0)  # credits its spender wants left after spending
    score: Mapped[float | None] = mapped_column(Float, nullable=True)  # expected net per hour per credit (SHIP)
    reason: Mapped[str] = mapped_column(String, default="")
    waiting: Mapped[str | None] = mapped_column(String, nullable=True)  # why the last ask got less than it needed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
