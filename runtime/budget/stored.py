"""The `budget_specs` table (runtime schema): the budgets beside the default one, so money one holds back stays held
after a restart."""
from sqlalchemy import String, delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column

from runtime.budget.specs import BudgetSpec
from runtime.db import RuntimeBase


class SpecRow(RuntimeBase):
    __tablename__ = "budget_specs"

    name: Mapped[str] = mapped_column(String, primary_key=True)
    spec: Mapped[str] = mapped_column(String)  # the BudgetSpec as JSON


def load_specs(engine: Engine) -> dict[str, BudgetSpec]:
    with Session(engine) as session:
        return {r.name: BudgetSpec.model_validate_json(r.spec) for r in session.scalars(select(SpecRow))}


def spec_row(spec: BudgetSpec) -> SpecRow:
    return SpecRow(name=spec.name, spec=spec.model_dump_json())


def save_spec(engine: Engine, spec: BudgetSpec) -> None:
    with Session(engine) as session, session.begin():
        session.merge(spec_row(spec))


def delete_spec(engine: Engine, name: str) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(SpecRow).where(SpecRow.name == name))
