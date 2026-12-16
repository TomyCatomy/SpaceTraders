"""SqlFetchCache: the persistent FetchCache, with write-back (`note_*`) and surveys."""
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.agents.agent import Agent
from models.contracts.contract import Contract
from models.fleet.ship import Fuel, Ship, ShipCargo, ShipCooldown, ShipNav
from models.fleet.survey import Survey
from models.systems.market import Market, Transaction
from runtime.cache.sql_base import _SqlCacheBase
from runtime.cache.store_fleet import _older, _store_agent, _store_contract, _store_ship, _upsert_ship
from runtime.cache.store_markets import _store_market
from runtime.cache.store_systems import _store_construction, _store_survey
from runtime.cache_tables import (
    JumpCooldownRow,
    LedgerRow,
    MarketGoodRow,
    SurveyDepositRow,
    SurveyRow,
)
from runtime.outcomes.store import close, upsert


class SqlFetchCache(_SqlCacheBase):
    """
    The `FetchCache` the fetch actors use (runtime/fetch_cache.py), on the `cache` schema of a runtime/db.py engine:
    `SqlFetchCache(store.engine)`. Requests of kinds it does not know are never answered and never stored.
    """

    def note_ledger(self, entries: list[dict[str, Any]], at: datetime) -> int:
        """Record credit movements (runtime/ledger.py); an entry whose `key` is already there is skipped, and one
        without a time gets `at`. Returns how many were new."""
        with Session(self.engine) as session, session.begin():
            known = set(session.scalars(select(LedgerRow.key).where(LedgerRow.key.in_([e["key"] for e in entries]))))
            new = [LedgerRow(**{**e, "at": e["at"] or at}) for e in entries if e["key"] not in known]
            session.add_all(new)
        return len(new)

    def note_outcome(self, key: str, **fields: Any) -> None:
        """Log an opportunity, or refine one still open (runtime/outcomes/; `at` is its start)."""
        upsert(self.engine, key, fields)

    def close_outcome(self, key: str, at: datetime, status: str, actual: int | None) -> None:
        """Finish a logged opportunity: its actual (the ledger's net unless given), duration and status."""
        close(self.engine, key, at, status, actual)

    def note_jump_cooldown(self, origin: str, dest: str, seconds: int, at: datetime) -> None:
        """The cooldown a jump between two systems reported; a report older than the stored one changes nothing."""
        with Session(self.engine) as session, session.begin():
            row = session.get(JumpCooldownRow, (origin, dest))
            if row is None:
                session.add(JumpCooldownRow(origin=origin, dest=dest, seconds=seconds, observed_at=at))
            elif at >= row.observed_at:
                row.seconds, row.observed_at = seconds, at

    def note_ship(self, ship: Ship, at: datetime) -> None:
        """A full ship read made outside a fetch actor (e.g. a reconcile GET)."""
        with Session(self.engine) as session, session.begin():
            _store_ship(session, ship, at)

    def note_ship_parts(self, symbol: str, at: datetime, *, nav: ShipNav | None = None, fuel: Fuel | None = None,
                        cargo: ShipCargo | None = None, cooldown: ShipCooldown | None = None) -> bool:
        """
        Replace the given parts of a cached ship, as an action response at `at` showed them. Each part is replaced
        only if `at` is not older than its own timestamp. False (nothing stored) if the ship was never read in full.
        """
        parts = {"nav": nav, "fuel": fuel, "cargo": cargo, "cooldown": cooldown}
        with Session(self.engine) as session, session.begin():
            return _upsert_ship(session, symbol, at, None, {k: v for k, v in parts.items() if v is not None})

    def note_agent(self, agent: Agent, at: datetime) -> None:
        with Session(self.engine) as session, session.begin():
            _store_agent(session, agent, at)

    def note_contract(self, contract: Contract, at: datetime) -> None:
        with Session(self.engine) as session, session.begin():
            _store_contract(session, contract, at)

    def note_construction(self, construction: Any, at: datetime) -> None:
        """A construction site as a supply response showed it (for views; fetches never take it)."""
        with Session(self.engine) as session, session.begin():
            _store_construction(session, construction, at)

    def note_market(self, system: str, market: Market, at: datetime) -> None:
        """A full market read made outside a fetch actor."""
        with Session(self.engine) as session, session.begin():
            _store_market(session, system, market, at)

    def note_transaction(self, transaction: Transaction, at: datetime) -> bool:
        """
        Record the price of one of our purchases or sales (refuels included) as that good's purchase or sell price
        at the transaction's market. Skipped (False) for a free transaction (refuel from cargo), another type, a good
        the cache has never seen listed there, or when that side's known price is newer than `at`.
        """
        side = {"PURCHASE": "purchase", "SELL": "sell"}.get(transaction.type)
        if side is None or transaction.pricePerUnit <= 0:
            return False
        with Session(self.engine) as session, session.begin():
            row = session.get(MarketGoodRow, (transaction.waypointSymbol, transaction.tradeSymbol))
            return row is not None and _note_price(row, side, transaction.pricePerUnit, at)

    def store_surveys(self, surveys: list[Survey], at: datetime) -> None:
        """
        Remember surveys (as returned by a survey request answered at `at`). An upsert by signature: storing the same
        surveys again (a retried step) leaves the same rows. The raw survey objects are kept for extraction.
        """
        with Session(self.engine) as session, session.begin():
            for survey in surveys:
                _store_survey(session, survey, at)

    def drop_survey(self, signature: str) -> bool:
        """
        Forget a survey, e.g. after an extraction with it failed as exhausted or expired (`client.errors`
        `SURVEY_UNUSABLE_CODES`: 4220, 4221, 4224). True if it was cached.
        """
        with Session(self.engine) as session, session.begin():
            session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.signature == signature))
            return session.execute(delete(SurveyRow).where(SurveyRow.signature == signature)).rowcount > 0

    def prune_surveys(self, now: datetime) -> int:
        """Delete the surveys that expired at or before `now` (queries ignore them anyway). Returns how many."""
        with Session(self.engine) as session, session.begin():
            session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.expiration <= now))
            return session.execute(delete(SurveyRow).where(SurveyRow.expiration <= now)).rowcount


def _note_price(row: MarketGoodRow, side: str, price: int, at: datetime) -> bool:
    """Set `side`'s price seen at `at`, unless the known one is newer."""
    seen = getattr(row, f"{side}_at")
    if seen is not None and seen > at:
        return False
    setattr(row, f"{side}_price", price)
    setattr(row, f"{side}_at", at)
    row.prices_at = _older(row.purchase_at, row.sell_at)
    return True
