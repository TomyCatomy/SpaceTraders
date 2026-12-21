"""CacheReader's opportunity log (runtime/outcomes/)."""
from datetime import datetime

from runtime.cache.reader_supply import _SupplyReader
from runtime.outcomes.query import OutcomeView, read_outcomes


class _OutcomeReader(_SupplyReader):
    def outcomes(self, now: datetime, kind: str | None = None, since: datetime | None = None,
                 operation_id: str | None = None, limit: int | None = 200) -> list[OutcomeView]:
        """Logged opportunities, newest first; an open one shows its actual so far (the ledger's net up to `now`)."""
        return read_outcomes(self.engine, now, kind, since, operation_id, limit)
