"""Ship purchases in the opportunity log: expected earnings over the payback window less the price, closed after it."""
import json
from datetime import datetime, timedelta

from actors.buy_ships import BuyShipsState
from runtime.budget import ship_score
from runtime.outcomes import close_outcome, note_outcome
from runtime.outcomes.store import ledger_net
from runtime.state import BaseState
from runtime.state.handover import HandJob
from runtime.supervisor import Supervisor

WINDOW = timedelta(hours=6)  # how long a bought ship earns before its purchase is judged (the score's RATE_WINDOW)


class PurchaseLog:
    """One row per ship bought, `purchase:<ship>`: expected = rate x WINDOW - price, the rate being the score's
    (measured for the job it was bought for, else fleet-wide, else the assumed one); actual = what the ship made
    under any operation in the window, less the price."""

    def __init__(self, supervisor: Supervisor) -> None:
        self._supervisor = supervisor
        self._logged: set[str] = set()
        self._due: dict[str, tuple[str, datetime, int]] = {}  # key -> (ship, bought at, price)

    def observe(self, state: BaseState, now: datetime) -> None:
        if not isinstance(state, BuyShipsState):
            return
        for bought in state.bought:
            if bought.symbol not in self._logged and bought.price is not None:
                self._log(state, bought, now)

    def _log(self, state: BuyShipsState, bought, now: datetime) -> None:
        cache = self._supervisor.ctx.cache
        job = bought.then.job if isinstance(bought.then, HandJob) else None
        score, why = ship_score(getattr(cache, "reader", None), now, bought.price, job)
        rate = score * max(bought.price, 1)
        key, hours = f"purchase:{bought.symbol}", WINDOW.total_seconds() / 3600
        note_outcome(cache, key, kind="purchase", operation_id=state.actor_id, at=now, ship=bought.symbol,
                     expected=round(rate * hours - bought.price), expected_per_hour=round(rate, 1),
                     source="measured" if why.startswith(f"{rate:.0f} credits/h measured") else "model",
                     inputs={"price": bought.price, "ship_type": bought.ship_type, "for": job, "rate": why,
                             "payback_hours": round(bought.price / rate, 1) if rate > 0 else None,
                             "window_hours": hours})
        self._logged.add(bought.symbol)
        self._due[key] = (bought.symbol, now, bought.price)

    def sweep(self) -> None:
        """Close the purchases whose window has passed."""
        cache = self._supervisor.ctx.cache
        now = self._supervisor.ctx.clock.now()
        for key, (ship, started, price) in list(self._due.items()):
            if now >= started + WINDOW and getattr(cache, "engine", None) is not None:
                until = started + WINDOW
                close_outcome(cache, key, until, "done", ledger_net(cache.engine, None, ship, started, until) - price)
                del self._due[key]

    def restore(self, reader, now: datetime) -> None:
        """After a restart: the purchases still open, with their closing times."""
        for row in reader.outcomes(now, kind="purchase", limit=None) if reader is not None else []:
            if row.status == "open" and row.ship is not None:
                self._logged.add(row.ship)
                self._due[row.key] = (row.ship, row.started_at, json.loads(row.inputs or "{}").get("price") or 0)
