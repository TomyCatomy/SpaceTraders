"""CacheReader's supply chain."""
from sqlalchemy.orm import Session

from models.systems.supply_chain import SupplyChain
from runtime.cache.reader_jumps import _JumpReader
from runtime.cache.views import Cached
from runtime.cache_tables import SupplyChainRow


class _SupplyReader(_JumpReader):
    def supply_chain(self) -> Cached[SupplyChain] | None:
        """The game's supply chain as last read, or None if never read."""
        with Session(self.engine) as session:
            row = session.get(SupplyChainRow, 1)
            return None if row is None else Cached(SupplyChain.model_validate_json(row.data), row.fetched_at)
