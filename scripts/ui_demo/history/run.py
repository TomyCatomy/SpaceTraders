"""Seed everything that happened before the demo started."""
from actors.dispatcher import Dispatcher
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.ui_demo.history.ledger import seed_ledger
from scripts.ui_demo.history.outcomes import seed_outcomes
from scripts.ui_demo.history.prices import seed_prices
from scripts.ui_demo.history.records import records_change
from scripts.ui_demo.history.usage import seed_usage
from scripts.ui_demo.world import DemoServer


async def seed_history(supervisor: Supervisor, dispatcher: Dispatcher, cache: SqlFetchCache, store: StateStore,
                       operations: dict[str, str], server: DemoServer) -> None:
    now = supervisor.ctx.clock.now()
    seed_ledger(cache, now, operations)
    seed_outcomes(cache, now)
    seed_prices(cache, server, now)
    seed_usage(store, now)
    await supervisor.update(dispatcher.actor_id, records_change(now, operations))
