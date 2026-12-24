"""What the trade log reads from the cache: the ledger's trading movements and the ships' holds."""
from typing import Any

from sqlalchemy import select

from runtime.cache import CacheReader
from runtime.cache_tables import LedgerRow, ShipRow
from runtime.trades.held import Holds


def trade_rows(cache: CacheReader) -> list[Any]:
    """PURCHASE, SELL and JUMP movements, oldest first (plain rows)."""
    query = select(LedgerRow.__table__).where(LedgerRow.kind.in_(("PURCHASE", "SELL", "JUMP"))) \
        .order_by(LedgerRow.at, LedgerRow.id)
    with cache.engine.connect() as connection:
        return list(connection.execute(query))


def cached_holds(cache: CacheReader) -> Holds:
    """Per cached ship what its hold had, and when the hold was last seen."""
    with cache.engine.connect() as connection:
        rows = connection.execute(select(ShipRow.symbol, ShipRow.cargo_at))
        seen = {symbol: at for symbol, at in rows}
    return {ship.value.symbol: ({i.symbol: i.units for i in ship.value.cargo.inventory}, seen[ship.value.symbol])
            for ship in cache.ships() if ship.value.symbol in seen}
