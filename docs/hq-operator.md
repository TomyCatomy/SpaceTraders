# HQ operator cheat sheet

Short recipes for driving a live agent through HQ (`python -m hq`, `localhost:8000`, docs at `/docs`). Prefer these
routes over reading the cache database by hand.

## Every check-in
- `GET /actors/stalled` (`?minutes=20` by default; `/health`'s `stalled` has the counts): actors that keep running
  steps without progress (e.g. a contract re-planning with `waiting` set, its reason in `reason`) and ships no actor
  holds (held from automation or not), with where they are. Look at each entry; a long flight is never listed. Actors that wait by design (a `stay` probe,
  a station awaiting its handover, a scout probe between refreshes: `BaseState.parked()`) are not stalled; they are
  under `parked` (count in `/health`'s `stalled.parked`) with where they are, and their ships are held, not idle.
  Idle ships count from HQ's start at most.

## Ships
- Where a ship is and what holds it: `GET /fleet/ships` (`state` idle | working | incoming | held, `operation_id`,
  `role`, `location`, and the requests that fit it in `actions`). No need to search `/actors`.
- Take an idle ship away from automation: `POST /fleet/ships/hold {"ships": [...]}`; give it back:
  `POST /fleet/ships/release`. A working ship is refused (409), the answer names the request that frees it.
- Start an operation on a ship: `POST /operations {"kind": ..., "ships": {role: [ship]}, "params": {...}}`
  (`GET /operations/kinds` lists kinds, roles and params). `title` and `labels` are stored and listed. A ship in a
  pool is refused `ship_in_operation`; the first `fix` is the same request with `"take": true`, which first takes
  the ships out of their operations' live roles (the members protocol), then starts.
- Move a busy ship to another operation in one call: add `"replace": true`. The operation holding it (a station,
  stay, scout probe, contract or trade of its own) is stopped and the new one started. Ships in a pool or extraction
  are refused (409, `fix` names `/operations/{id}/ships/remove`), as are ships of a ship order, ScoutMarkets or a
  multi-ship actor. Stop one: `DELETE /operations/{id}` (ships held; `?release=true` leaves them idle).
- Trips: kind `station` `{waypoint, dock, jump, then, stay}` (another system needs `jump: true`). Without `then` the
  ship is idle when the trip ends and automation may give it a job at once; `stay: true` keeps it there until
  stopped. With `then` (as for `/ships/buy`: `{"job": ..., "params": {...}}` or `{"hold": true}`) it is handed to
  that job, or held, on arrival.

## Buying ships
- `POST /ships/buy {ship_type, count, shipyard, system, credit_reserve, max_price, then, delivery, deliver_to,
  time_value}`; `then` = `{job, params}`,
  `{hold: true}`, or a running pool / extraction role. The bought ships never sit idle in between.
- Leave `ship` (the presence ship) out when one of our ships is already docked at the shipyard (e.g. a `stay` probe):
  naming a ship another actor holds fails with a lease conflict.
- Where: without `shipyard` and `system` the order buys at the **cheapest known yard in any system** (cached prices
  under a day old; unpriced yards only if nothing is priced, then in the presence ship's / HQ system), jumping there
  as needed (up to 3 jumps). `shipyard` buys exactly there; `system` keeps the choice within that system. Check
  prices first: `GET /prospects/ships?ship_type=SHIP_PROBE`.
- `delivery: true` ranks yards by price plus the trips: the presence ship's to the yard and the bought ship's to where
  it is first needed (`deliver_to`, else `then`'s station waypoint / extraction site / pool system), with CRUISE fuel,
  ANTIMATTER per jump and ship time at `time_value` credits/s (default 20; 0 counts only fuel and jumps). A ship bought
  in another system than its target is sent there by a `station` job first, which then hands it to `then`.
- Examples:
  - Cheapest probe anywhere, kept for the operator: `POST /ships/buy {"ship_type": "SHIP_PROBE", "then": {"hold":
    true}}`
  - A drone for a siphon site, counting the trip there: `POST /ships/buy {"ship_type": "SHIP_SIPHON_DRONE",
    "delivery": true, "then": {"actor": "<extraction id>", "role": "extractor", "site": "X1-DH7-B15E"}}`
  - A hauler wanted at X1-AN9-A2, time valued low: `POST /ships/buy {"ship_type": "SHIP_LIGHT_HAULER",
    "delivery": true, "deliver_to": "X1-AN9-A2", "time_value": 5}`
  - Exactly as before (that yard only): `POST /ships/buy {"ship_type": "SHIP_PROBE", "shipyard": "X1-AN9-C3"}`
- Progress: `GET /ships/orders` (`?finished=true` for done ones): phase, spent, each bought ship and where it went;
  `yards` (the yard chosen per type) and `sources` (the best three: `price`, `presence` ship and `presence_trip`,
  `delivery_trip` with `jumps`, `via`, `antimatter`, `fuel`, `seconds`, `time_credits`, and the ranked `total`).

## Market and shipyard data
- A good everywhere: `GET /goods/{good}/prices`. One market: `GET /markets/{waypoint}`; a system's:
  `GET /systems/{s}/markets`. History: `GET /price-history?good=&since=` (`hours` too). Markets of a good in every cached system:
  `GET /markets?good=`. Construction progress: `GET /systems/{s}/waypoints/{w}/construction`.
- Shipyards of a system (ship types even without a ship there): `GET /systems/{s}/shipyards`; one yard with prices
  (only after a ship of ours docked there): `GET /shipyards/{waypoint}`; a type everywhere: `GET /ship-types/{t}/prices`.
- Gates: `GET /systems/{s}/jump-gate` (connections, built or not, jump prices); unknown links: `POST /actors
  {"kind": "fetch_jump_gate", "system", "waypoint", "max_age": null}` or `{"kind": "prospect", "system"}`.
- Scouting progress: `GET /systems/{s}/scouting` (`first_read.complete`, unread markets and shipyards, probe shares).

## Finding opportunities
- `GET /prospects` (`?system=&kind=trade|extraction|ships&limit=20&max_age=<seconds>`): the best of every kind in one
  list, by estimated credits per hour (trade routes, extraction sites per drone), then ship types whose dearest yard
  asks over 3x the cheapest (`credits_per_trip` = the saving at the cheapest yard over the median). Each entry has
  its systems, a description and `data_age_seconds` (its oldest price); `assumptions` names the ship and models.
  Answer "any business opportunities?" from this, not from SQL.
- Trade routes: `GET /prospects/trade?kind=intra|inter&system=` (inter: net of ANTIMATTER at cached jump prices,
  `cooldown` seconds per jump as time, paths of up to `max_jumps` (2) jumps; the trade job's `cross_system` jumps
  once only). The ship is our most common trader; override with `speed`, `cargo`, `fuel_capacity`.
  `credits_per_hour` is for a ship repeating the route: `credits_per_trip` (the leg's `leg_profit` less the way
  back's fuel and ANTIMATTER, `return_cost`) over `cycle_seconds` = `leg_seconds` (buy -> sell, per-stop overhead
  and jump cooldowns included) + `return_seconds` (sell -> buy, a return jump's cooldown included). Routes are
  ranked by that. `trip_seconds` equals `cycle_seconds`. The one-off trip from a ship to the buy market is not in
  it: add `ship=<symbol>` (a ship in the cache; 404 if unknown, 422 if its waypoint's coordinates are not cached) and
  each route gets `reach_seconds` and `reach_cost` (that ship's own speed and tank from its cached position; fuel,
  plus ANTIMATTER and the cooldown when the buy market is in another system) and `first_cycle_per_hour` =
  `credits_per_trip` / (`reach_seconds` + `cycle_seconds`). Ranking stays by the repeating `credits_per_hour`;
  `rank=first_cycle` (needs `ship`) ranks by the first cycle instead, so a far route that pays more once repeated
  can fall below one next to the ship. `GET /prospects` takes the same `ship` and `rank`.
- Extraction: `GET /prospects/extraction?kind=MINE|SIPHON&system=`: per site `markets_here` (distance 0 =
  co-located; their sell prices and trade volumes), `credits_per_hour` (hauled) and `here_credits_per_hour` (sold
  on the spot) per drone, `units_per_hour` (units one drone keeps per hour, not credits), `rate_source` (measured by our running extraction there, else our drone, else defaults),
  `drone` (nearest yard selling a mining / siphon drone, price) and `payback_hours`. `value_known: false`: survey
  the asteroid first.
- Ship prices: `GET /prospects/ships?kind=SHIP_PROBE&factor=3`: every yard's price, the cheapest, the median and
  the outliers (`high` / `low`). Stale prices: scout the yards again (`GET /systems/{s}/scouting`).

## Exploring other systems
- Start it with probes: `POST /actors {"kind": "explore", "probes": ["P1"], "credit_reserve": 500000,
  "max_probe_price": 60000, "max_systems": 30, "max_depth": 6}` (or `POST /operations {"kind": "explore", "ships":
  {"probe": [...]}, "params": {...}}`; `probes_per_system` fixes the number bought on arrival, default one per unclaimed neighbour up
  to `max_probes` (4); `keep_scouting: false` ends it when nothing is left). One runs at a time; needs a cache and the
  running Dispatcher (bought probes are held, then claimed by it).
- What it does: a probe arriving in a system first buys probes there (a yard selling them at a normal price: not
  over `max_probe_price` or 3x the cheapest known), then scouts it with the others until the first full read is complete;
  the bought probes then go on to the nearest unclaimed neighbour (built gates only, one probe per system, never a
  system another probe holds or heads to); the one that claimed a system stays and scouts it. Systems with no probe
  yard get theirs from the nearest system that has one, through the gates. Nothing is bought below `credit_reserve`.
- Progress: `GET /explore` (claimed systems with `first_read_complete`, each probe's `step` and `target`, the
  `frontier`, `spent`, `problems`); the actor itself at `GET /actors/{id}`. Stop it with `DELETE /operations/{id}`;
  the probes it bought stay held (`POST /fleet/ships/release`).

## Money and load
- Credits: `GET /agent`. Ledger: `GET /ledger`; where the money went: `GET /ledger?group=actor_kind&group=kind&since=...&until=...`
  (filters `operation_id`, `ship`, `good`, `kind`; header `X-Cut: true` when more than `limit` rows matched; keys `actor_kind`, `kind`, `good`, `ship`, `actor_id`, `operation_id`, `hour`; rows of `keys`, `count`, `units`, `income`,
  `spending`, `net`, highest net first, plus `total`; an unknown key is 422); per ship or job: `GET /earnings`, `GET /earnings/rates`.
  Every ledger row carries `operation_id`, the operation (top-level actor) it was made for, even when a lent pool ship
  or a buyer sub-actor made it (`actor_id` stays the job or pool that held the ship); rows from before are null, and
  the `operation_id` filter falls back to `actor_id` for them.
- Opportunity log: `GET /opportunities/outcomes` (filters `kind`, `operation_id`, `since` / `hours`, `limit`): one row per
  opportunity taken, with `expected`, `expected_per_hour`, `source` (planner, measured, model, loss_cap), `inputs`
  (JSON), and `actual` (the ledger's net for the operation in its window), `duration_seconds`, `error_pct`, `status`
  (open rows show the actual so far). Kinds: `trade` (one row per round, the plan's profit against this ship's ledger
  net), `contract` (the margin check), `supply_market` (expected is the loss cap, as a loss), `extraction` (sites'
  credits per hour; expected counts for the time it ran), `gate` (budgeted spend as a loss), `purchase` (per ship
  bought: rate x 6 h less price, judged after 6 h). `summary`: per kind count, expected / actual sums, mean error %.
  The log lives in the cache database like the ledger (deleting `state.cache.db` loses it).
- API usage: `GET /requests/summary`; health and scheduler: `GET /health`.

## Extraction
- `GET /operations/{id}/sites`: sites, `units_per_hour` (units, not credits) and `credits_per_hour` (where a value per unit is known), extractors with measured `units_per_hour`, transports, `transports_needed`.
- Add ships by role: `POST /operations/{id}/ships {"role": extractor|store|surveyor|transport, "ships": [...],
  "site"}` (or `"buy": [{...}]` to buy them into it); remove (after their cycle): `.../ships/remove {ships, release}`; a lent ship (`lent_from`) is released here too: it
  always goes back to its lender (`release` ignored) and the operation's `borrow` / `transports_wanted` falls by one;
  move extractors: `.../ships/move {ships, site}`.
- Sale modes per site (`sale`): `transport` (default: store and transports), `here` (a market at, or within 10
  units of, the site buys what it yields: no store, no transport, each drone fills its hold, docks there, sells,
  flies back), `auto` (here, or transports once they net 25% more per unit after their haul, e.g. when our own
  selling has crashed the local price). Find such sites: `GET /systems/{s}/extraction-sites?mode=SIPHON`
  (`market_here`, `sell_here_markets`).
- Start one with N drones: `POST /operations {"kind": "extraction", "ships": {"extractor": [{"ship": "D1", "site":
  "X1-DH7-B15E", "mode": "SIPHON"}, {"ship": "D2", "site": "X1-DH7-B15E", "mode": "SIPHON"}]}, "params": {"sites":
  [{"waypoint": "X1-DH7-B15E", "mode": "SIPHON", "sale": "here"}]}}` (422 if the cache knows no market there: scout
  it first).
- Add a drone: `POST /operations/{id}/ships {"role": "extractor", "ships": ["D3"], "site": "X1-DH7-B15E"}`. Move
  drones there from a normal site (after their cycle): `.../ships/move {"ships": ["D4"], "site":
  "X1-DH7-B15E"}`; for a site the extraction does not have yet add `"mode": "SIPHON", "sale": "here"`.
- Switch a running site (from each drone's next cycle, never mid-sale): `PATCH /operations/{id}/sites/X1-DH7-B15E
  {"sale": "transport"}` (or `"here"`, `"auto"`). Leaving `here`, use transports: add some (`.../ships` role
  `transport`) or the extraction borrows one; until one comes the drones keep selling here (`no_transport` in
  `GET /operations/{id}/sites`, which also shows per good the `here` and `transport` net values).
- Per good (`PATCH /operations/{id}/sites/{waypoint}`, live, from each drone's next cycle; only the fields given change):
  `goods` gives a good its own mode over the site's default `sale`: `{"goods": {"QUARTZ_SAND": "keep",
  "ALUMINUM_ORE": "here", "ICE_WATER": "jettison"}}` (modes `transport`, `here`, `best`, `auto`, `keep`, `jettison`;
  `null` or `"default"` clears one). Only the modes available for the operation's ships at the site are accepted:
  `transport` needs transports (or a store), `here` a market within reach, `auto` both, `best` always (discouraged:
  the extractor leaves the site), `keep` and `jettison` always. Another one is refused with 422 `mode_unavailable`
  and a `fix` with the same request in each available mode. `GET .../sites` shows per site `available` (the modes),
  `goods` (the explicit ones), `effective` (each known good's mode as the latest cycle used it), `keep`, `jettison`,
  `backup` and the store's `held` stock. `keep` / `jettison` are list shortcuts (`{"keep": ["ICE_WATER"]}`: exactly
  these goods have that mode; `[]` clears; the old `sale` and `keep` params keep working).
  - `jettison`: dumped right after extraction; never FUEL, never a good a diversion (contract / supply plan) wants.
  - `keep`: held in the site's store, else (no store, or the store is full) in the extractor's own hold, up to its
    capacity less one extraction's yield, so extraction never stalls. What there is no room for goes by the good's
    `backup` (`{"backup": {"QUARTZ_SAND": "jettison"}}`; `transport`, `here`, `best` or `jettison`; default the site's
    `sale`). Kept goods leave only to a contract / supply diversion: carried out of the store by a transport, or
    delivered by the extractor holding them (no cargo is handed between ships otherwise).
- Far sites (farther from a FUEL seller than the tank holds): add / move take `"drift"` like the job's site: leave it
  out and `access.py` decides per ship and site (FUEL carried in the hold, else DRIFT, set on the site for every
  ship there; also when adding a surveyor or a new site); `false` refuses a site that needs drifting; `true` forces it.
  A ship that cannot get there and away at all is refused (422). No need to cancel and restart the extraction.
- Removing the last extractor of a site (`.../ships/remove` or moving it away) winds the site down: the store gives
  its cargo to the transports, then store and surveyor go back to the dispatcher (held if `hold`) and the site
  leaves `GET /operations/{id}/sites`. `DELETE /operations/{id}/sites/{waypoint}` does the same for
  a whole site (extractors, store, surveyor). An extraction left without sites ends DONE.
- `"sale": "best"` makes the drones carry their own cargo to the best markets, extracting nothing meanwhile:
  discouraged, never chosen automatically; only by explicit request, when there is no transport at all.

## Deploying code (live runs)
- `bash live/deploy_hq.sh` (holds the watchdog off, stops HQ cleanly, restarts it, prints health). Stored actors
  resume.
