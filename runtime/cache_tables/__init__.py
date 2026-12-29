"""
Tables of the `cache` schema (runtime/db.py): copies of game data, rebuildable from the API at any time.

Filled by `SqlFetchCache` and read by `CacheReader` (runtime/cache.py); nothing else should write them. Every row
keeps the API payload as JSON (`data`, for fidelity: it is what `lookup` returns) plus the columns queries need,
indexed. Timestamps are clock times of the API read, stored as UTC.

No migrations: after changing a column here, delete `state.cache.db` (it is rebuilt from the API).

`runtime.leases` joins `ships` by symbol (`StateStore.lease_holders_with_ships()`): keep `ShipRow.symbol`.
"""
from runtime.cache_tables.columns import UTCDateTime
from runtime.cache_tables.fleet import AgentRow, ContractRow, ListSnapshotRow, ShipRow
from runtime.cache_tables.history import PriceHistoryRow
from runtime.cache_tables.jumps import JumpCooldownRow
from runtime.cache_tables.ledger import LedgerRow
from runtime.cache_tables.markets import MarketGoodRow, MarketRow, ShipyardRow, ShipyardShipRow
from runtime.cache_tables.outcomes import OutcomeRow
from runtime.cache_tables.ranking import MarketBasePricedRow, MarketBaseRow, ProbeFloorRow, RankingRow
from runtime.cache_tables.supply_chain import SupplyChainRow
from runtime.cache_tables.systems import (
    ConstructionRow,
    JumpGateRow,
    SurveyDepositRow,
    SurveyRow,
    WaypointRow,
    WaypointTraitRow,
)
from runtime.cache_tables.trade_records import TradeRecordRow

__all__ = [
    "AgentRow", "ConstructionRow", "ContractRow", "JumpCooldownRow", "JumpGateRow", "LedgerRow",
    "ListSnapshotRow", "MarketBasePricedRow", "MarketBaseRow", "MarketGoodRow", "MarketRow", "OutcomeRow",
    "PriceHistoryRow",
    "ProbeFloorRow", "RankingRow", "ShipRow", "ShipyardRow", "ShipyardShipRow", "SupplyChainRow",
    "SurveyDepositRow", "SurveyRow", "TradeRecordRow", "UTCDateTime", "WaypointRow", "WaypointTraitRow",
]
