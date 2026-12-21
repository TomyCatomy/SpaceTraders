"""Storing the supply chain."""
from datetime import datetime

from sqlalchemy.orm import Session

from models.systems.supply_chain import SupplyChain
from runtime.cache_tables import SupplyChainRow


def _store_supply_chain(session: Session, chain: SupplyChain, at: datetime) -> None:
    data = chain.model_dump_json()
    row = session.get(SupplyChainRow, 1)
    if row is None:
        session.add(SupplyChainRow(id=1, data=data, fetched_at=at))
    elif at >= row.fetched_at:
        row.data, row.fetched_at = data, at
