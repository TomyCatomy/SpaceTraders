"""
The persistent game-data cache: `SqlFetchCache` (the fetch actors' `FetchCache`, runtime/fetch_cache.py) and
`CacheReader` (queries over what it holds). Tables: runtime/cache_tables.py, in the `cache` schema.

    store = StateStore.sqlite("state.db")              # the cache lives in state.cache.db next to it
    cache = SqlFetchCache(store.engine)
    ctx = StepContext(api, clock, cache=cache)          # every fetch actor now reads and fills it
    cache.reader.cheapest("IRON_ORE", system="X1-AB12")  # "where do I buy X cheapest", from known prices

Writes happen inside fetch steps but outside the actor state transaction (another database file). That is fine: the
cache is only ever a copy of the API, `store` is an idempotent upsert, and a step retried after a crash writes the
same rows again.

What `lookup` returns for a single item is one past API answer and when it was read. Markets are the case where
that matters: prices (`tradeGoods`) are only included while one of our ships is at the market, so a price-less read
is cached as such, but the prices from the last priced read are kept and stay queryable through
`CacheReader.market()` and the price queries, each with its own `prices_at`. Shipyards work the same way: `shipTypes`
are always returned, `ships` (prices and specs) only with one of our ships there (`CacheReader.shipyard()`,
`shipyards_selling()`, `ship_prices()`, `ship_specs()`).

List fetches (`FetchListState`: waypoints of a system, our ships) are answered only from a complete, fresh list
snapshot of that exact query (`list_snapshots`: key, total, member keys, fetched_at), never from item rows alone,
which single-item fetches also write: the cache cannot know whether other items exist. A partial read (cut short by
`max_count`) records no snapshot. An unfiltered snapshot also answers a filtered query when the filter can be
evaluated on the cached items (waypoint `traits`). The answer's `fetched_at` is the snapshot's; its items are the
newest cached copies (at least that new). `invalidate_list(key)` drops a snapshot. Our own purchases and scraps
do not: `note_bought` adds the ship to the fleet's snapshot and `forget_ship` takes it out (the snapshot keeps its
`fetched_at`); a fleet read in flight then adds the bought one, or drops its snapshot after a scrap.

Ships are served as of now (`present.py`), from every ship query: a flight whose arrival has passed reads IN_ORBIT
and an expired cooldown 0 seconds left; the stored row and `fetched_at` are unchanged. `StepContext` binds its clock
(`bind_clock`; `wait_margin` late, as the server's clock may lag ours); an unbound reader (offline) serves rows as
stored. What the cache cannot see is a change made outside HQ (manual API calls, another process): it shows at the
next full read, up to the dispatcher's `fleet_max_age_seconds` later (POST /automation/rescan reads at once).

Write-back: actors also hand the cache what their action responses show (`note_*` below; called through
runtime/writeback.py, which skips a cache without them), so a later `max_age` fetch is answered without a request:
- Ships: `note_ship_parts(symbol, at, nav=, fuel=, cargo=, cooldown=)` replaces those parts of the cached ship, each
  only if `at` is not older than that part's own timestamp. A ship never read in full is skipped (an action response
  is not a whole ship): the write returns False and nothing is stored. A ship's `fetched_at` (what `lookup` and
  `CacheReader.ship` give) is the OLDEST of its nav / fuel / cargo / cooldown timestamps, so patching one part never
  makes the whole ship look fresher than its stalest part; the rest (crew, frame, engine, mounts, ...) is as of the
  last full read (`ShipRow.read_at`), as nothing we do changes it except wear.
- Agent: `note_agent(agent, at)` from purchase / sell / refuel / accept / fulfill responses (the whole agent).
- Prices: `note_transaction(transaction, at)` records the price per unit of one of our purchases (refuels included)
  or sales as that good's purchase or sell price at that market (`market_goods`), only that side and only if not
  older than what is known. A good the cache never saw listed there, and a free transaction (refuel from cargo), are
  skipped. `prices_at` is the older side's time, so the price queries' `since` filters stay honest; `market()` keeps
  showing the last full read.
- Contracts: `note_contract(contract, at)` from accept / deliver / fulfill / negotiate (each returns the whole
  contract); contract reads are stored too, and `FetchContractState` with a `max_age` is answered from them.
- `note_ship(ship, at)` and `note_market(system, market, at)` store full reads made outside a fetch actor (reconcile
  GETs, NavigateTo's FUEL market read), exactly as a fetch would.
Timestamps are clock times of the response (like fetches), not the API's own `timestamp` fields. Every write is an
idempotent upsert that ignores data older than what is stored, so a replayed step is harmless; it runs in its own
transaction after the request, so a crash may lose it (the next read refreshes it). Actors keep what they decide on
in their own state: the cache is never the only record.

Surveys are not fetches: `SurveyWaypoint` (actors/survey.py) writes them with `store_surveys`; the reader's
`surveys` / `best_survey` / `waypoint_yield` skip expired ones, and a mining actor drops an exhausted one with
`drop_survey`. The raw survey JSON is kept, since extracting with a survey must send it back verbatim.

The ledger (`ledger` table, runtime/ledger.py): write-back records every credit movement an action response shows
(market purchases and sales, refuels, ship purchases, contract payments) with its ship and the top-level actor that
held the ship; `CacheReader.ledger(since)` lists them and `earnings(since)` sums them per ship, actor and kind;
`ledger_groups(group, since, until)` sums them per any combination of GROUP_KEYS, in SQL (ledger_groups.py). It is
history, not a copy of game data: deleting `state.cache.db` loses it.

Price history (`price_history` table): every priced market read also adds one point per good (a replayed read
writes the same points); `CacheReader.price_history(market, good, system, since)` lists them, to see how a market
recovers after we trade it. History too: deleting `state.cache.db` loses it.

Trade records (`trade_records` table): the transactions market and shipyard reads list, every agent's, appended
by the same stores (one INSERT-or-ignore per read; seeded once from the cached reads);
`CacheReader.trade_records(agent, ship, system, since)`. History too.
"""
from runtime.cache.keys import SHIPS_LIST_KEY, waypoints_list_key
from runtime.cache.ledger_groups import GROUP_KEYS, LedgerGroup, LedgerGroups
from runtime.cache.reader import CacheReader
from runtime.cache.reader_history import PricePoint
from runtime.cache.reader_ledger import Bucket, Earnings, LedgerEntry
from runtime.cache.reader_trade_records import TradeRecord
from runtime.cache.sql_cache import SqlFetchCache
from runtime.cache.views import FirstRead, GoodPrice, system_of

__all__ = [
    "Bucket", "CacheReader", "Earnings", "FirstRead", "GROUP_KEYS", "GoodPrice", "LedgerEntry",
    "LedgerGroup", "LedgerGroups", "PricePoint", "SHIPS_LIST_KEY", "SqlFetchCache", "system_of", "TradeRecord",
    "waypoints_list_key",
]
